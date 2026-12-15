"""Header-only preliminary checks for local landscape operations."""
import math

import rasterio
from rasterio.errors import RasterioError

from app.catalog.files import resolve_relative
from .terrain import validate_dem_header


def _capability(status, reason=''):
    return {'status': status, 'reason': reason}


def inspect_landscape_capabilities(root, item):
    try:
        path = resolve_relative(root, item['relative_path'])
        with rasterio.open(path, driver='GTiff') as raster:
            try:
                if not item['license'] or item['vertical_datum'] != 'WGS84 ellipsoidal height, metres':
                    raise ValueError('DEM 的许可或高程基准未确认')
                validate_dem_header(raster)
                compute = _capability('available')
            except ValueError as exc:
                compute = _capability('unavailable', str(exc))
            west, south, east, north = raster.bounds
            if compute['status'] != 'available':
                preview = compute
            elif (str(raster.crs) != 'EPSG:4326' or not all(map(math.isfinite, raster.bounds))
                  or not (-180 <= west < east <= 180 and -90 <= south < north <= 90)):
                preview = _capability('unavailable', '仅支持原生分析，暂不支持地图栅格预览。')
            else:
                preview = _capability('available')
    except (OSError, RasterioError, ValueError):
        compute = preview = _capability('unverified', '无法读取本地 DEM 栅格头，计算与预览未核验。')
    # Corridor is the existing joint DEM / WorldCover operation. Its boundary
    # is delivered separately in WGS84, independent of raster pixel placement.
    corridor_preview = _capability('available') if compute['status'] == 'available' else compute
    return {'terrain': {'calculation': compute, 'preview': preview},
            'viewshed': {'calculation': compute, 'preview': preview},
            'corridor': {'calculation': compute, 'preview': corridor_preview}}
