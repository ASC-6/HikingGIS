"""Offline registration of an already prepared RGB raster and three local COGs."""
from dataclasses import dataclass
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import numpy as np
import rasterio as rio
from rasterio.warp import Resampling, reproject

from .catalog.imagery import COG_FILES, S2_L2A_RGB_V1, SHA, digest, qualified_text
from .local_geotiff import MAX_PIXELS, MAX_UPLOAD, LocalImagerySource, read_grid, register_geotiff


@dataclass(frozen=True)
class CogAsset:
    path: Path
    item_id: str
    band: str
    version: str
    size_bytes: int
    sha256: str


def local_file(path):
    if (not isinstance(path, Path) or not path.is_absolute() or path.anchor.startswith('\\\\')
            or path.resolve(strict=True) != path or not path.is_file()):
        raise ValueError('需要无重定向的本地绝对文件路径')
    return path.stat().st_size


def _warped_planes(stage, shape, transform, dtype, nodata, *, sentinel):
    grid = None
    output = np.zeros((3, *shape), dtype=dtype)
    for plane, name in zip(output, COG_FILES.values(), strict=True):
        with rio.open(stage / name, driver='GTiff') as src:
            if (src.tags(ns='IMAGE_STRUCTURE').get('LAYOUT') != 'COG' or src.count != 1
                    or src.crs is None or src.nodata is None or src.dtypes[0] != str(output.dtype)
                    or src.nodata != nodata):
                raise ValueError('COG dtype, CRS or nodata incompatible with output profile')
            if sentinel and (src.scales != (0.0001,) or src.offsets != (-0.1,)):
                raise ValueError('Invalid Sentinel-2 L2A quantification metadata')
            current = (src.crs, src.transform, src.width, src.height)
            if grid is not None and grid != current:
                raise ValueError('COG bands do not share a native grid')
            grid = current
            reproject(rio.band(src, 1), plane, dst_crs='EPSG:4326', dst_transform=transform,
                      dst_nodata=nodata, resampling=Resampling.nearest)
    return output


def render_sentinel_l2a(stage, shape, transform):
    """Replay v1: nearest DN warp; common mask; reflectance [0,.30] to codes 1..255."""
    if len(shape) != 2 or not all(0 < v <= 4096 for v in shape) or shape[0] * shape[1] > 2_000_000:
        raise ValueError('Sentinel-2 rendering exceeds the pixel budget')
    dn = _warped_planes(stage, shape, transform, 'uint16', 0, sentinel=True)
    valid = (dn != 0).all(axis=0)
    output = np.zeros_like(dn, dtype='uint8')
    # rho = DN * .0001 - .1; integer arithmetic defines round-to-nearest, ties upwards.
    reflectance_units = np.clip(dn[:, valid].astype('int32') - 1000, 0, 3000)
    output[:, valid] = 1 + (254 * reflectance_units + 1500) // 3000
    return output


def verify_pixels(stage, rgb, transform, nodata, *, radiometric_profile=None):
    if radiometric_profile is None:
        expected = _warped_planes(stage, rgb.shape[1:], transform, rgb.dtype, nodata, sentinel=False)
    elif radiometric_profile == S2_L2A_RGB_V1 and rgb.dtype == np.uint8 and nodata == 0:
        expected = render_sentinel_l2a(stage, rgb.shape[1:], transform)
    else:
        raise ValueError('Invalid COG radiometric output profile')
    if not np.array_equal(expected, rgb):
        raise ValueError('RGB is not an exact replay of B04/B03/B02 and its declared profile')


def publish_triplet(store, index, *, item_id: str, assets: dict[str, CogAsset],
                    rgb: Path, source: LocalImagerySource, radiometric_profile: str | None = None):
    """Internal local path only. Reconcile published files via index.register(id, expected_manifest_sha=...)."""
    if radiometric_profile is not None and (radiometric_profile != S2_L2A_RGB_V1
                                            or source.sample_type != 'rendered_rgb'):
        raise ValueError('Invalid COG triplet radiometric profile')
    index.require_catalog()
    qualified_text(item_id)
    if set(assets) != set(COG_FILES):
        raise ValueError('必须恰好提供 B04、B03、B02 三份原件')
    for band, asset in assets.items():
        qualified_text(asset.version)
        if (asset.item_id != item_id or asset.band != band or not SHA.fullmatch(asset.sha256)
                or type(asset.size_bytes) is not int or asset.size_bytes <= 0
                or local_file(asset.path) != asset.size_bytes):
            raise ValueError('原件身份、摘要格式或长度不符')
    if len({a.sha256 for a in assets.values()}) != 3:
        raise ValueError('三份原件不能重复')
    if local_file(rgb) > MAX_UPLOAD or not source.source_sha256:
        raise ValueError('RGB 派生件超过大小限制或缺少摘要')
    store.check_disk(sum(a.size_bytes for a in assets.values()) + MAX_UPLOAD + MAX_PIXELS * 9)
    stages = store.root / '.staging'
    stages.mkdir(parents=True, exist_ok=True)
    with store.local_import_lock, TemporaryDirectory(prefix='cog-', dir=stages) as temp:
        stage = Path(temp)
        (stage / 'originals').mkdir()
        records = {}
        for band, name in COG_FILES.items():
            asset = assets[band]
            target = stage / name
            copyfile(asset.path, target)
            if target.stat().st_size != asset.size_bytes or digest(target) != asset.sha256:
                raise ValueError('原件与预期长度或摘要不符')
            records[band] = dict(item_id=item_id, band=band, version=asset.version, path=name)
        target = stage / 'source.tif'
        copyfile(rgb, target)
        if target.stat().st_size > MAX_UPLOAD or digest(target) != source.source_sha256:
            raise ValueError('RGB 与登记摘要不符')
        with rio.Env(GDAL_PAM_ENABLED='NO', GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', PROJ_NETWORK='OFF'):
            bands, _, transform, nodata, _ = read_grid(target)
            verify_pixels(stage, bands, transform, nodata, radiometric_profile=radiometric_profile)
            return register_geotiff(store, index, stage, source, source.source_sha256,
                                    triplet={'item_id': item_id, 'original_assets': records,
                                             'radiometric_profile': radiometric_profile})
