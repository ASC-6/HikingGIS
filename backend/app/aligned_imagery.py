"""Local display derivatives only. No dataset registration or network access."""
from hashlib import sha256, file_digest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import warnings

import numpy as np
import rasterio
from rasterio.enums import Resampling, ColorInterp
from rasterio.errors import NotGeoreferencedWarning
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds
from rasterio.warp import reproject, transform_bounds

from .catalog.files import resolve_relative
from .imagery_layer import inspect_local_imagery


def warp_rgba(rgba, transform, crs, dem):
    """Warp premultiplied colors and a separate nearest-neighbour validity plane."""
    validate_template(dem)
    grid = dict(src_transform=transform, src_crs=crs,
                dst_transform=dem.transform, dst_crs=dem.crs)
    alpha = rgba[3].astype("float32") / 255
    result = np.zeros((4, *dem.shape), dtype="uint8")
    weights = np.zeros(dem.shape, dtype="float32")
    reproject(alpha, weights, **grid, resampling=Resampling.bilinear)
    reproject(rgba[3], result[3], **grid, resampling=Resampling.nearest)
    heights = dem.read(1, masked=True)
    valid = ~np.ma.getmaskarray(heights) & np.isfinite(heights.data)
    result[3, ~valid | (weights <= 0)] = 0
    for i in range(3):
        plane = np.zeros_like(weights)
        reproject(rgba[i] * alpha, plane, **grid, resampling=Resampling.bilinear)
        np.divide(plane, weights, where=weights > 0, out=plane)
        result[i] = np.clip(np.rint(plane), 0, 255).astype("uint8")
    result[:3, result[3] == 0] = 0
    return result, int(valid.sum())


def source_grid(index, product):
    if product == 'legacy':
        meta, png = inspect_local_imagery(index.root)
        with warnings.catch_warnings(), MemoryFile(png) as mem:
            warnings.simplefilter("ignore", NotGeoreferencedWarning)
            with mem.open() as src:
                b = meta['bounds']
                transform = from_bounds(b['west'], b['south'], b['east'], b['north'], src.width, src.height)
                return src.read(), transform, meta['crs'], dict(
                    source=meta['scene_id'], acquired=meta['acquired_on'], license=meta['license'],
                    source_sha256=meta['source_sha256'], display_sha256=meta['sha256'], mask=meta['mask_rule'])
    info = index.display(index.row(product))
    if info['availability'] != 'ready':
        raise ValueError('产品文件未通过校验')
    path = resolve_relative(index.root, info['relative_path'] + '/display.tif')
    digest = info['files']['display.tif']['sha256']
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError('显示层已变更')
    with MemoryFile(raw) as mem, mem.open(driver='GTiff') as src:
        if src.count != 4 or src.dtypes != ('uint8',) * 4 or not src.crs or src.width * src.height > 4_000_000:
            raise ValueError('需要带地理参考的 RGBA 显示层')
        rgba = src.read()
        rgba[3] = np.minimum(rgba[3], src.dataset_mask())
        return rgba, src.transform, str(src.crs), dict(
            source=product, acquired=info['acquired'], attribution=info['attribution'],
            source_sha256=info['files'].get('source.tif', {}).get('sha256') or
            [item['sha256'] for item in info['sources']], display_sha256=digest,
            mask=info.get('parameters', {}).get('mask_scl', False))


def validate_template(dem):
    if dem.width * dem.height > 4_000_000 or max(dem.shape) > 4096:
        raise ValueError("模板超过 400 万像元或边长 4096，请先裁切本地 DEM")
    if not dem.crs or not np.isfinite(tuple(dem.transform)).all() or dem.transform.is_degenerate:
        raise ValueError("DEM 坐标系或仿射变换无效")


def _bounds(extent):
    return dict(zip(('west', 'south', 'east', 'north'), extent))


def _geographic(t, w, h, crs):
    """Pixel edges, including the corners of rotated grids."""
    xs, ys = zip(*(t * (x, y) for x in (0, w) for y in (0, h)))
    b = transform_bounds(crs, 'EPSG:4326', min(xs), min(ys), max(xs), max(ys), densify_pts=21)
    if not (-180 <= b[0] < b[2] <= 180 and b[2] - b[0] < 180 and -90 <= b[1] < b[3] <= 90):
        raise ValueError("无法生成地理显示范围，请分区裁切 DEM")
    return b


def _grid(dem, dataset, valid):
    t = dem.transform
    w, h = dem.width, dem.height
    b = _geographic(t, w, h, dem.crs)
    geographic = t if dem.crs.to_epsg() == 4326 and t.a > 0 and t.e < 0 and not t.d and not t.b else from_bounds(*b, w, h)
    fields = dict(dataset_id=dataset['dataset_id'], dem_sha256=dataset['sha256'],
                  crs=str(dem.crs), transform=list(t), width=w, height=h, bounds=_bounds(dem.bounds),
                  edge_origin=list(t * (0, 0)), centre_origin=list(t * (.5, .5)), valid_dem_pixels=valid,
                  display_crs='EPSG:4326', display_transform=list(geographic), display_bounds=_bounds(b),
                  display_resampling='native' if geographic == t and dem.crs.to_epsg() == 4326 else 'nearest')
    return dict(fields, grid_sha256=sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest())


def _save(dem, dataset, output, meta, pixels, valid, codes=None):
    count = int(np.count_nonzero(pixels[3]))
    if not count or not valid:
        raise ValueError(('WorldCover 无分类' if codes is not None else '源影像未覆盖') + '，当前 DEM 没有有效交集，保留原地表')
    meta.update(_grid(dem, dataset, valid), coverage_pct=100 * count / valid, intersection_pixels=count)
    display = pixels
    if meta['display_resampling'] != 'native':
        # Project once, with identical edge transforms and nearest display masks for both layers.
        display = np.zeros_like(pixels)
        reproject(pixels, display, src_transform=dem.transform, src_crs=dem.crs,
                  dst_transform=rasterio.Affine(*meta['display_transform'][:6]), dst_crs='EPSG:4326',
                  resampling=Resampling.nearest)
    meta.update(display_pixels=int(np.count_nonzero(display[3])))
    if not meta['display_pixels']:
        raise ValueError('当前投影下没有可显示的像元，请分区裁切 DEM')
    with Path(dem.name).open('rb') as source:
        if file_digest(source, 'sha256').hexdigest() != dataset['sha256']:
            raise ValueError('DEM 已变更，请重新加载地表')
    output.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=output) as stage:
        folder = Path(stage)
        profile = dict(crs=dem.crs, transform=dem.transform, compress='deflate')
        for name, driver, opts in [('aligned.tif', 'GTiff', profile), ('aligned.png', 'PNG', {})]:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', NotGeoreferencedWarning)
                with rasterio.open(folder / name, 'w', driver=driver, width=dem.width, height=dem.height,
                                   count=1 if name == 'aligned.tif' and codes is not None else 4,
                                   dtype='uint8', **opts) as dest:
                    if driver == 'GTiff' and codes is not None:
                        dest.nodata = 0
                        dest.set_band_description(1, 'WorldCover 2021 v200 class code')
                        dest.write(codes, 1)
                    else:
                        dest.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)
                        dest.write(display if driver == 'PNG' else pixels)
            meta[name] = sha256((folder / name).read_bytes()).hexdigest()
        serialized = json.dumps(meta, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
        key = sha256(serialized).hexdigest()
        (folder / 'manifest.json').write_bytes(serialized)
        target = output / key
        for name in ('aligned.tif', 'aligned.png', 'manifest.json'):
            (folder / name).replace(target.with_suffix('.' + name.split('.')[-1]))
        return dict(meta, key=key, image_url=f'/api/imagery/aligned/{key}.png')


def derive(index, product, dataset, path, output: Path):
    with rasterio.open(path) as dem:
        validate_template(dem)
        rgba, transform, crs, meta = source_grid(index, product)
        pixels, valid = warp_rgba(rgba, transform, crs, dem)
        meta.update(kind='rgb', product=product, source_crs=crs, source_transform=list(transform),
                    source_shape=list(rgba.shape[1:]),
                    recipe='rc11-v1: bilinear premultiplied RGB, nearest alpha, finite DEM mask')
        return _save(dem, dataset, output, meta, pixels, valid)


def warp_codes(source, dem):
    """Only read the in-bounds native window. Zero is reserved for unavailable data."""
    from .landcover import CLASSES
    from .landcover_area import _window, _validate_raster

    validate_template(dem)
    _validate_raster(source)
    win = _window(source, _geographic(dem.transform, dem.width, dem.height, dem.crs))
    if win is None:
        raise ValueError('本地 WorldCover 未覆盖当前 DEM')
    data = source.read(1, window=win, masked=True)
    legal = np.isin(data.data, tuple(CLASSES)) & ~np.ma.getmaskarray(data)
    codes = np.zeros(dem.shape, dtype='uint8')
    reproject(np.where(legal, data.data, 0).astype('uint8'), codes,
              src_transform=source.window_transform(win), src_crs=source.crs,
              dst_transform=dem.transform, dst_crs=dem.crs, resampling=Resampling.nearest)
    heights = dem.read(1, masked=True)
    valid = ~np.ma.getmaskarray(heights) & np.isfinite(heights.data)
    codes[~valid] = 0
    palette = np.zeros((256, 4), dtype='uint8')
    for code, (_, color) in CLASSES.items():
        palette[code] = [*bytes.fromhex(color[1:]), 255]
    return codes, palette[codes].transpose(2, 0, 1), int(valid.sum()), win


def derive_cover(dataset, path, output: Path):
    from .landcover_area import WORLD_COVER, worldcover_metadata
    with rasterio.open(path) as dem:
        validate_template(dem)
        info = worldcover_metadata()
        with rasterio.open(WORLD_COVER) as source:
            codes, pixels, valid, win = warp_codes(source, dem)
            meta = dict(kind='cover', dataset=info, source_sha256=info['sha256'],
                        source_crs=str(source.crs), source_transform=list(source.transform),
                        source_shape=list(source.shape), source_window=[win.col_off, win.row_off, win.width, win.height],
                        recipe='rc11-v1: nearest known class code, 0 nodata, finite DEM mask, palette after sampling')
        if worldcover_metadata()['sha256'] != info['sha256']:
            raise ValueError('分类来源已变化，请重新加载')
        return _save(dem, dataset, output, meta, pixels, valid, codes)


def _verified_mask(output, key, kind):
    if len(key) != 64 or any(ch not in '0123456789abcdef' for ch in key):
        raise ValueError('派生层标识无效')
    raw = (output / (key + '.json')).read_bytes()
    if sha256(raw).hexdigest() != key:
        raise ValueError('派生层清单已变更')
    meta = json.loads(raw)
    data = (output / (key + '.tif')).read_bytes()
    if meta.get('kind') != kind or sha256(data).hexdigest() != meta['aligned.tif']:
        raise ValueError('派生层类型或指纹无效')
    with MemoryFile(data) as mem, mem.open(driver='GTiff') as src:
        validate_template(src)
        if (list(src.transform) != meta['transform'] or str(src.crs) != meta['crs'] or
                src.shape != (meta['height'], meta['width'])):
            raise ValueError('派生层网格与清单不一致')
        return meta, src.read(4 if kind == 'rgb' else 1) > 0


def common_coverage(output, rgb_key, cover_key):
    rgb, imagery = _verified_mask(output, rgb_key, 'rgb')
    cover, codes = _verified_mask(output, cover_key, 'cover')
    if rgb['grid_sha256'] != cover['grid_sha256']:
        raise ValueError('网格或来源不一致，不能计算共同覆盖')
    common = imagery & codes
    cols, rows = np.flatnonzero(common.any(axis=0)), np.flatnonzero(common.any(axis=1))
    count = int(common.sum())
    bounds = None
    if count:
        t = rasterio.Affine(*rgb['transform'][:6]) * rasterio.Affine.translation(int(cols[0]), int(rows[0]))
        bounds = _bounds(_geographic(t, int(cols[-1]-cols[0]+1), int(rows[-1]-rows[0]+1), rgb['crs']))
    return dict(grid_sha256=rgb['grid_sha256'], shared_pixels=count, bounds=bounds,
                coverage_pct=100 * count / rgb['valid_dem_pixels'])
