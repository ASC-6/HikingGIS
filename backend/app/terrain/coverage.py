"""Estimate valid DEM coverage for route length and an independently defined AOI.

All operations are local and read-only. Area uses a fixed equal-area grid and
cell-centre sampling; it is an estimate, not exact raster-polygon intersection.
"""
from __future__ import annotations

import math

import numpy as np
from pyproj import Transformer
from shapely import transform, unary_union
from shapely.geometry import Point, shape
from shapely.prepared import prep

from .aoi import sample_segments


def _valid_dem_samples(raster, coordinates):
    """Sample WGS84 lon/lat, checking raster bounds, mask and finite values."""
    if raster.crs is None or raster.count != 1:
        raise ValueError('DEM 必须包含坐标系和单个高程波段')
    transformer = Transformer.from_crs('EPSG:4326', raster.crs, always_xy=True)
    transformed = [transformer.transform(lon, lat) for lon, lat in coordinates]
    flags = [False] * len(transformed)
    positions = []
    indexes = []
    inverse = ~raster.transform
    for index, (x, y) in enumerate(transformed):
        if not math.isfinite(x) or not math.isfinite(y):
            continue
        col, row = inverse @ (x, y)
        if 0 <= col < raster.width and 0 <= row < raster.height:
            indexes.append(index)
            positions.append((x, y))
    for index, sample in zip(indexes, raster.sample(positions, indexes=1, masked=True)):
        value = sample[0]
        flags[index] = (not np.ma.is_masked(value) and math.isfinite(float(value))
                        and (raster.nodata is None or float(value) != raster.nodata))
    return flags


def _aoi_geometry(aoi):
    if not isinstance(aoi, dict) or aoi.get('type') != 'FeatureCollection':
        raise ValueError('AOI 必须为已拆分的 GeoJSON FeatureCollection')
    features = aoi.get('features')
    if not isinstance(features, list) or not features:
        raise ValueError('AOI 不包含有效区域')
    polygons = []
    for feature in features:
        try:
            geom = shape(feature['geometry'])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError('AOI 几何无效') from exc
        if geom.geom_type not in ('Polygon', 'MultiPolygon') or geom.is_empty or not geom.is_valid:
            raise ValueError('AOI 须为有效多边形')
        west, south, east, north = geom.bounds
        if not (-180 <= west <= east <= 180 and -85 <= south <= north <= 85):
            raise ValueError('AOI 坐标越界或极区暂不支持')
        # A polygon spanning the dateline needs splitting before projection.
        if east - west > 180 and geom.geom_type == 'Polygon':
            raise ValueError('跨日期变更线的 AOI 须先拆分')
        polygons.extend(geom.geoms if geom.geom_type == 'MultiPolygon' else [geom])
    if any(g.bounds[2] - g.bounds[0] > 180 for g in polygons):
        raise ValueError('跨日期变更线的 AOI 须先拆分')
    return polygons


def evaluate_dem_coverage(raster, segments, aoi, *, route_spacing_m=100,
                          area_sample_m=100, max_area_cells=200000,
                          max_route_samples=200000):
    """Estimate separate route-length and AOI-area valid-data fractions.

    AOI is WGS84 GeoJSON; it must be split at the antimeridian. Area cells are
    sampled in WGS84 / NSIDC EASE-Grid 2.0 Global (EPSG:6933), equal-area metres.
    A sub-cell AOI with no cell centre yields an explicit error, never false 0%.
    Overlapping input AOIs are unioned before counting. Geographic polar areas
    above 85 degrees and requested work exceeding the budget are rejected.
    """
    if not math.isfinite(area_sample_m) or area_sample_m <= 0:
        raise ValueError('面积采样间距必须为正数，单位米')
    if isinstance(max_area_cells, bool) or not isinstance(max_area_cells, int) or max_area_cells < 1:
        raise ValueError('面积采样预算无效')
    if raster.crs is None or raster.count != 1:
        raise ValueError('DEM 必须包含坐标系和单个高程波段')

    route = sample_segments(segments, route_spacing_m, max_samples=max_route_samples)
    route_valid = _valid_dem_samples(raster, [(lon, lat) for lon, lat, _ in route])
    route_length = sum(item[2] for item in route)
    covered_length = sum(item[2] for item, valid in zip(route, route_valid) if valid)

    to_equal = Transformer.from_crs('EPSG:4326', 'EPSG:6933', always_xy=True).transform
    to_geo = Transformer.from_crs('EPSG:6933', 'EPSG:4326', always_xy=True).transform
    projected = unary_union([transform(g, to_equal, interleaved=False) for g in _aoi_geometry(aoi)])
    parts = list(projected.geoms) if projected.geom_type == 'MultiPolygon' else [projected]
    prepared = prep(projected)
    cells = set()
    examined = 0
    for part in parts:
        west, south, east, north = part.bounds
        x0, x1 = math.floor(west / area_sample_m), math.ceil(east / area_sample_m)
        y0, y1 = math.floor(south / area_sample_m), math.ceil(north / area_sample_m)
        examined += (x1 - x0) * (y1 - y0)
        if examined > max_area_cells:
            raise ValueError('面积采样超出预算，请增大采样间距或分块处理')
        for ix in range(x0, x1):
            for iy in range(y0, y1):
                if prepared.covers(Point((ix + .5) * area_sample_m, (iy + .5) * area_sample_m)):
                    cells.add((ix, iy))
    if not cells:
        raise ValueError('AOI 小于采样网格，请减小面积采样间距')
    area_points = [to_geo((ix + .5) * area_sample_m, (iy + .5) * area_sample_m)
                   for ix, iy in sorted(cells)]
    area_valid = _valid_dem_samples(raster, area_points)
    cell_area = area_sample_m ** 2
    return {
        'route_length_m': route_length,
        'covered_route_length_m': covered_length,
        'route_coverage_ratio': covered_length / route_length if route_length else None,
        'route_sample_count': len(route),
        'aoi_area_m2_estimate': len(cells) * cell_area,
        'covered_aoi_area_m2_estimate': sum(area_valid) * cell_area,
        'aoi_coverage_ratio': sum(area_valid) / len(cells),
        'aoi_sample_count': len(cells),
        'route_method': 'WGS84 测地线中点采样及 DEM 有效掩膜',
        'aoi_method': 'EPSG:6933 等面积网格中心采样及 DEM 有效掩膜（近似）',
        'route_spacing_m': route_spacing_m,
        'area_sample_m': area_sample_m,
    }
