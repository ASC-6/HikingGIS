"""Bounded SAFE archive inspection and route-clipped true colour products."""
from contextlib import ExitStack
from datetime import datetime
from pathlib import PurePosixPath
import re
from xml.etree.ElementTree import ParseError
from zipfile import ZipFile

import numpy as np
import rasterio as rio
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from rasterio.enums import ColorInterp, Resampling
from rasterio.features import geometry_mask
from rasterio.shutil import copy as raster_copy
from rasterio.transform import Affine
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window
from pyproj import Geod

MAX_ARCHIVE = 4 * 1024**3
MAX_EXPANDED = 8 * 1024**3
MAX_MEMBER = 768 * 1024**2
MAX_PIXELS = 8_000_000
MAX_METADATA = 16 * 1024**2
BANDS = ('B04', 'B03', 'B02')
CLOUD_CLASSES = (8, 9, 10)
MASK_CLASSES = (0, 1, 3, 8, 9, 10, 11)


def safe_members(archive):
    entries = archive.infolist()
    if len(entries) > 2500 or sum(e.file_size for e in entries) > MAX_EXPANDED:
        raise ValueError('SAFE 解压大小或文件数量超限')
    found = {}
    metadata = []
    seen = set()
    for entry in entries:
        path = PurePosixPath(entry.filename)
        if (path.is_absolute() or '..' in path.parts or '\\' in entry.filename or ':' in entry.filename
                or entry.flag_bits & 1 or entry.external_attr >> 28 == 10
                or entry.file_size > MAX_MEMBER or entry.file_size > max(1, entry.compress_size) * 1500
                or entry.filename.casefold() in seen):
            raise ValueError('SAFE 内含不安全或异常的压缩条目')
        seen.add(entry.filename.casefold())
        if path.name == 'MTD_MSIL2A.xml':
            metadata.append(entry)
        match = re.search(r'/IMG_DATA/R(10|20)m/[^/]+_(B04|B03|B02|SCL)_(10|20)m\.jp2$', entry.filename)
        if match:
            resolution, band, suffix = match.groups()
            if resolution == suffix == ('20' if band == 'SCL' else '10'):
                if band in found:
                    raise ValueError('SAFE 包含多个同名目标波段，当前仅支持单瓦片产品')
                found[band] = entry
    if len(metadata) != 1 or not all(band in found for band in BANDS):
        raise ValueError('SAFE 缺少 L2A 元数据或 10 m 真彩波段')
    directory = PurePosixPath(metadata[0].filename).parent
    granules = {PurePosixPath(entry.filename).parent.parent.parent for entry in found.values()}
    if (not directory.name.upper().endswith('.SAFE') or len(granules) != 1
            or not all((directory / 'GRANULE') in granule.parents for granule in granules)):
        raise ValueError('SAFE 元数据和影像波段不在同一产品瓦片目录')
    return found


def verify_safe_archive(archive, checkpoint, *, product=None, stage=None):
    members = safe_members(archive)
    entries = [entry for entry in archive.infolist() if not entry.is_dir()]
    metadata = next(entry for entry in entries if PurePosixPath(entry.filename).name == 'MTD_MSIL2A.xml')
    safe_manifest = str(PurePosixPath(metadata.filename).with_name('manifest.safe'))
    try:
        xml_members = [metadata, archive.getinfo(safe_manifest)]
    except KeyError as exc:
        raise ValueError('SAFE 缺少 manifest.safe') from exc
    for entry, expected_root in zip(xml_members, ('Level-2A_User_Product', 'XFDU')):
        checkpoint()
        if not 0 < entry.file_size <= MAX_METADATA:
            raise ValueError('SAFE 元数据大小无效')
        try:
            root = ElementTree.fromstring(archive.read(entry), forbid_dtd=True)
        except (ParseError, DefusedXmlException) as exc:
            raise ValueError('SAFE 关键元数据 XML 不完整或不安全') from exc
        if root.tag.rsplit('}', 1)[-1] != expected_root:
            raise ValueError('SAFE 关键元数据 XML 类型不符')
        if product is not None and entry is metadata:
            identity = inspect_identity(root, metadata, members, product)
    for entry in entries:
        checkpoint()
        if entry in xml_members:
            continue
        # ZipFile compares CRC when each member is read to EOF.
        with archive.open(entry) as source:
            while source.read(1024**2):
                checkpoint()
    result = {'crc_verified_members': len(entries), 'metadata': [entry.filename for entry in xml_members],
              'rgb_bands': list(BANDS), 'scl_available': 'SCL' in members}
    if product is not None:
        result['identity'] = identity
        result['band_readability'] = verify_band_samples(archive, members, stage, checkpoint)
    return result


def inspect_identity(root, metadata, members, product):
    fields = {node.tag.rsplit('}', 1)[-1]: (node.text or '').strip() for node in root.iter()}
    uri = fields.get('PRODUCT_URI') or fields.get('PRODUCT_URI_2A')
    name = PurePosixPath(metadata.filename).parent.name
    level = fields.get('PROCESSING_LEVEL', '').casefold().replace('-', '')
    level_type = fields.get('PRODUCT_TYPE', '').upper()
    if name != product['name'] or uri != name or not (level == 'level2a' or level_type == 'S2MSI2A'):
        raise ValueError('SAFE 产品名、XML 标识或处理级别与目录不符')
    tile = product['tile']
    if 'SCL' not in members or any(not PurePosixPath(member.filename).name.startswith(tile + '_')
                                   for member in members.values()):
        raise ValueError('SAFE 缺少同瓦片 SCL 或波段瓦片与目录不符')
    recorded = fields.get('PRODUCT_START_TIME') or fields.get('DATATAKE_SENSING_START')
    if not recorded:
        raise ValueError('SAFE 缺少成像时间')
    xml_time = datetime.fromisoformat(recorded.replace('Z', '+00:00'))
    catalogue_time = datetime.fromisoformat(product['acquired'])
    if xml_time.tzinfo is None or abs((xml_time - catalogue_time).total_seconds()) > 900:
        raise ValueError('SAFE XML 与目录的成像时间不在同一数据采集窗口')
    baseline = fields.get('PROCESSING_BASELINE')
    if baseline and baseline.replace('.', '') != product['baseline']:
        raise ValueError('SAFE XML 处理基线与目录不符')
    return {'name': name, 'level': 'L2A', 'tile': tile, 'xml_acquired_utc': xml_time.isoformat(),
            'catalogue_acquired_utc': catalogue_time.isoformat(),
            'processing_baseline': baseline or product['baseline']}


def verify_band_samples(archive, members, stage, checkpoint):
    read = {}
    for band, entry in members.items():
        target = stage / f'verify-{band}.jp2'
        try:
            copy_member(archive, entry, target, checkpoint)
            with rio.open(target, driver='JP2OpenJPEG') as raster:
                if raster.count != 1 or raster.crs is None or not raster.crs.is_projected:
                    raise ValueError('SAFE 波段缺少有效投影或不是单通道')
                raster.read(1, window=Window(raster.width // 2, raster.height // 2, 1, 1))
                read[band] = {'crs': raster.crs.to_string(), 'pixel_size': list(raster.res),
                              'size': [raster.width, raster.height]}
        finally:
            target.unlink(missing_ok=True)
    return read


def copy_member(archive, entry, target, checkpoint):
    with archive.open(entry) as source, target.open('xb') as output:
        while data := source.read(1024**2):
            checkpoint()
            output.write(data)


def image_grid(bounds):
    w, s, e, n = bounds
    if e - w > 5 or n - s > 5 or not (-85 <= s < n <= 85):
        raise ValueError('真彩处理范围过大或跨日期变更线，请分段处理')
    geod = Geod(ellps='WGS84')
    mid = (s + n) / 2
    dx = 10 / geod.inv(w, mid, w + 1, mid)[2]
    dy = 10 / geod.inv(w, s, w, s + 1)[2]
    width, height = int(np.ceil((e - w) / dx)), int(np.ceil((n - s) / dy))
    if width * height > MAX_PIXELS:
        raise ValueError('AOI 输出像元超过 800 万，请缩小范围或分段处理')
    return width, height, Affine(dx, 0, w, 0, -dy, n)


def read_warped(path, grid, method, *, spectral):
    width, height, transform = grid
    with rio.open(path, driver='JP2OpenJPEG') as src:
        if (src.driver != 'JP2OpenJPEG' or src.crs is None or not src.crs.is_projected or src.count != 1
                or src.width * src.height > 130_000_000 or src.dtypes[0] not in ('uint8', 'uint16')):
            raise ValueError('SAFE 波段 CRS、格式或大小不受支持')
        # L2A native integer DN=0 denotes NoData if no explicit mask exists.
        # Stretch to black happens later and never determines output validity.
        nodata = src.nodata if src.nodata is not None else 0
        with WarpedVRT(src, crs='EPSG:4326', width=width, height=height, transform=transform,
                       resampling=method, src_nodata=nodata, add_alpha=True, init_dest_nodata=False) as warped:
            data = warped.read(1, out_dtype='uint16')
            valid = warped.read(warped.count) > 0
        return data, valid, src.crs.to_string(), nodata if spectral else None


def write_rgb_display(output, mosaic, valid, transform, *, preserve_rgb=False):
    _, height, width = mosaic.shape
    rgba = np.zeros((4, height, width), dtype='uint8')
    if preserve_rgb:
        rgba[:3, valid] = mosaic[:, valid]
        low, high = None, None
    else:
        low, high = np.percentile(mosaic[:, valid], [2, 98])
        rgba[:3, valid] = (255 * np.clip((mosaic[:, valid].astype('float32') - low) / max(high - low, 1), 0, 1) ** .9
                           ).astype('uint8')
    rgba[3, valid] = 255
    with rio.open(output / 'display.tif', 'w', driver='GTiff', count=4, dtype='uint8', compress='deflate',
                  width=width, height=height, crs='EPSG:4326', transform=transform) as ds:
        ds.write(rgba)
        ds.colorinterp = tuple(ColorInterp(i) for i in (3, 4, 5, 6))
        bounds = dict(zip(('west', 'south', 'east', 'north'), ds.bounds))
    raster_copy(output / 'display.tif', output / 'display.png', driver='PNG', WORLDFILE='NO')
    return bounds, float(low) if low is not None else None, float(high) if high is not None else None


def process_rgb(sources, aoi, output, staging, *, mask_clouds, checkpoint, read_band=read_warped):
    grid = image_grid(aoi['bounds'])
    width, height, transform = grid
    inside = geometry_mask([aoi['geometry']], (height, width), transform, invert=True)
    valid = np.zeros((height, width), dtype=bool)
    classified = np.zeros_like(valid)
    cloudy = np.zeros_like(valid)
    mosaic = np.zeros((3, height, width), dtype='uint16')
    source_metadata = []
    for product, archive_path in sources:
        checkpoint()
        with ZipFile(archive_path) as archive, ExitStack() as cleanup:
            members = safe_members(archive)
            arrays = []
            masks = []
            crs = []
            nodata = []
            for band in (*BANDS, 'SCL'):
                if band not in members:
                    break
                path = staging / (product['id'] + '-' + band + '.jp2')
                cleanup.callback(path.unlink, missing_ok=True)
                copy_member(archive, members[band], path, checkpoint)
                spectral = band != 'SCL'
                data, available, coordinate_system, fill = read_band(
                    path, grid, Resampling.bilinear if spectral else Resampling.nearest, spectral=spectral)
                arrays.append(data)
                masks.append(available)
                crs.append(coordinate_system)
                nodata.append(fill)
            covered = inside & np.logical_and.reduce(masks[:3])
            pixels = covered.copy()
            if len(arrays) == 4:
                scl = arrays[3]
                known = covered & masks[3] & (scl >= 2) & (scl <= 11)
                newly_classified = known & ~classified
                cloudy[newly_classified] = np.isin(scl[newly_classified], CLOUD_CLASSES)
                classified |= known
                if mask_clouds:
                    pixels &= masks[3] & ~np.isin(scl, MASK_CLASSES)
            elif mask_clouds:
                raise ValueError('所选影像缺少 SCL，关闭云掩膜后可重新处理')
            take = pixels & ~valid
            for index in range(3):
                mosaic[index, take] = arrays[index][take]
            valid |= pixels
            source_metadata.append({'id': product['id'], 'native_crs': crs[:3], 'native_nodata': nodata[:3],
                                    'source_pixels_in_aoi': int(covered.sum()), 'selected_pixels': int(take.sum()),
                                    'scl_available': len(arrays) == 4})
    if not valid.any():
        raise ValueError('所选影像在 AOI 内没有可用像元，请调整选景或掩膜条件')
    bounds, low, high = write_rgb_display(output, mosaic, valid, transform)
    checkpoint()
    return {
        'bounds': bounds, 'crs': 'EPSG:4326', 'transform': list(transform)[:6],
        'nominal_resolution_m': 10, 'resolution_degrees': [transform.a, -transform.e],
        'bands': list(BANDS), 'width': width, 'height': height,
        'valid_pixels': int(valid.sum()), 'aoi_pixels': int(inside.sum()),
        'valid_pct': 100 * float(valid.sum()) / int(inside.sum()),
        'local_cloud_pct': 100 * float(cloudy.sum()) / int(classified.sum()) if classified.any() else None,
        'scl_classified_pixels': int(classified.sum()),
        'parameters': {'stretch_percentiles': [2, 98], 'stretch_dn': [float(low), float(high)], 'gamma': .9,
                       'spectral_resampling': 'bilinear', 'scl_resampling': 'nearest',
                       'mask_scl': mask_clouds, 'masked_scl_classes': list(MASK_CLASSES) if mask_clouds else [],
                       'cloud_scl_classes': list(CLOUD_CLASSES), 'overlap': 'first valid; ascending cloud, then ID',
                       'nodata': 'RGBA alpha=0; display black may be valid'},
        'source_processing': source_metadata,
        'processing_versions': {'rasterio': rio.__version__, 'gdal': rio.__gdal_version__, 'numpy': np.__version__},
    }
