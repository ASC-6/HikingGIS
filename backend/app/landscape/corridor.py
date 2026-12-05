"""Approximate route corridor and slope-by-land-cover statistics.

Slope is computed on the DEM's 3x3 valid neighbourhood, then WorldCover is
sampled at DEM pixel centres by nearest neighbour.  Thus this cross-tab is
limited to the DEM footprint and is distinct from full-resolution land-cover
area statistics.  Pixel-centre inclusion approximates corridor boundaries.
"""
from __future__ import annotations

import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.warp import Resampling, reproject, transform_geom
from shapely.geometry import mapping

from app.landcover import CLASSES
from app.landcover_area import corridor_geometry
from .terrain import cell_areas, terrain_factors


def slope_landcover_cross(raster, cover_path, segments, buffer_m=500, *, corridor=None):
    geometry, buffer_method = corridor if corridor is not None else corridor_geometry(segments, buffer_m)
    # Split date-line polygons are handled individually by buffered_chunks; a
    # source DEM that spans the date line is rejected by cell_areas().
    geometry_dem = transform_geom('EPSG:4326', raster.crs, mapping(geometry))
    inside = geometry_mask([geometry_dem], (raster.height, raster.width), raster.transform, invert=True)
    if not inside.any():
        return {'available': False, 'message': '当前 DEM 未覆盖路线走廊的像元中心', 'classes': []}
    slope = terrain_factors(raster)['slope_deg']
    with rasterio.open(cover_path) as cover:
        if cover.crs is None or cover.count != 1:
            raise ValueError('土地覆盖数据缺少坐标系或分类波段')
        categories = np.zeros((raster.height, raster.width), dtype='uint16')
        reproject(source=rasterio.band(cover, 1), destination=categories,
                  src_transform=cover.transform, src_crs=cover.crs, src_nodata=cover.nodata,
                  dst_transform=raster.transform, dst_crs=raster.crs, dst_nodata=0,
                  resampling=Resampling.nearest, init_dest_nodata=True)
    area = cell_areas(raster)
    valid_slope = np.isfinite(slope)
    recognized = np.isin(categories, list(CLASSES))
    groups = [('0–5°', slope < 5), ('5–15°', (slope >= 5) & (slope < 15)),
              ('15–30°', (slope >= 15) & (slope < 30)), ('≥30°', slope >= 30)]
    rows = []
    for label, mask in groups:
        for code in sorted(CLASSES):
            selected = inside & valid_slope & mask & (categories == code)
            amount = float(area[selected].sum())
            if amount:
                rows.append({'slope_class': label, 'cover_code': code, 'cover_name': CLASSES[code][0], 'area_m2': amount})
    return {'available': True, 'classes': rows,
            'joint_valid_area_m2': float(area[inside & valid_slope & recognized].sum()),
            'slope_unknown_area_m2': float(area[inside & ~valid_slope].sum()),
            'cover_unknown_area_m2': float(area[inside & valid_slope & ~recognized].sum()),
            'buffer_m': buffer_m, 'buffer_method': buffer_method,
            'method': 'DEM pixel-centre corridor inclusion; nearest-neighbour cover; EPSG:6933 cell areas',
            'warning': '仅统计 DEM 覆盖范围内的像元中心；边缘、重采样与缓冲均为近似，非安全结论。'}
