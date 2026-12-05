"""Register an existing local raster, preserving its bytes and valid-data mask."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import shapes
from rasterio.warp import transform_geom
from shapely.geometry import shape
from shapely.ops import unary_union

from .files import resolve_relative
from .footprints import register_dem


def register_existing_dem(conn, *, root: Path, relative_path: str, dataset_id: str,
                          source_id: str, vertical_datum: str, resolution_m: float,
                          max_pixels: int = 20_000_000, max_regions: int = 50_000) -> dict:
    """Inspect a local GeoTIFF and register its actual valid-pixel footprint.

    Raw bytes remain in place. Input metadata must identify the actual vertical
    datum and native resolution, not a display resolution or inferred GPS height.
    """
    path = resolve_relative(root, relative_path)
    if not path.is_file() or path.suffix.lower() not in {'.tif', '.tiff'}:
        raise ValueError('本地 DEM 不存在或不是 GeoTIFF')
    if not vertical_datum or not vertical_datum.strip() or not math.isfinite(resolution_m) or resolution_m <= 0:
        raise ValueError('必须提供真实垂直基准和原生分辨率（米）')
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    with rasterio.open(path) as src:
        if src.count != 1 or src.crs is None:
            raise ValueError('DEM 必须为具有水平坐标系的单波段栅格')
        if src.width * src.height > max_pixels:
            raise ValueError('DEM 超出登记预算，请先按可追溯来源分块')
        band = src.read(1, masked=True)
        valid = (~np.ma.getmaskarray(band)) & np.isfinite(band.data)
        if not valid.any():
            raise ValueError('DEM 没有有效高程像元')
        polygons = []
        for geometry, value in shapes(valid.astype('uint8'), mask=valid, transform=src.transform):
            if value == 1:
                polygons.append(shape(transform_geom(src.crs, 'EPSG:4326', geometry, antimeridian_cutting=True)))
                if len(polygons) > max_regions:
                    raise ValueError('DEM 有效范围过于碎片化，请先分块登记')
        footprint = unary_union(polygons)
        if footprint.bounds[2] - footprint.bounds[0] > 180:
            raise ValueError('跨日期变更线的 DEM 请先分块登记')
        crs = str(src.crs)
        nodata = float(src.nodata) if src.nodata is not None and math.isfinite(src.nodata) else None
        valid_ratio = float(valid.mean())
    register_dem(conn, dataset_id=dataset_id, source_id=source_id, sha256=digest.hexdigest(),
                 relative_path=relative_path, horizontal_crs=crs, vertical_datum=vertical_datum,
                 resolution_m=resolution_m, nodata=nodata, footprint=footprint, valid_ratio=valid_ratio)
    return {'dataset_id': dataset_id, 'sha256': digest.hexdigest(), 'valid_ratio': valid_ratio,
            'horizontal_crs': crs, 'vertical_datum': vertical_datum}
