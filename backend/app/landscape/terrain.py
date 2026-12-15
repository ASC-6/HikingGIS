"""Area terrain and conservative line-of-sight analysis; no source mutation.

All grids are pixel-centred.  Slope/aspect use central differences in metres;
viewshed uses a discrete centre-to-centre ray.  Refraction, Earth curvature,
vegetation and structures are not modelled.  It is not a safety assessment.
"""
from __future__ import annotations

import math

import numpy as np
from pyproj import CRS, Geod, Transformer

from app.terrain.dem_surface import sample_full_resolution_surface
from app.terrain.drape import _line_cells_valid

_GEOD = Geod(ellps='WGS84')
MAX_PIXELS = 200_000
LOS_MAX_DISTANCE_M = 20_000
LOS_MAX_INTERVALS = 10_000


class LineOfSightError(ValueError):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details


def line_of_sight(raster, start, end, spacing_m=None):
    """Trace a height line above the source mesh's WGS84 geodesic."""
    azimuth, _, distance = _GEOD.inv(*start[:2], *end[:2])
    if not math.isfinite(distance) or distance <= 0:
        raise LineOfSightError('INVALID_LOS_REQUEST', '通视需要两个不同的端点')
    if distance > LOS_MAX_DISTANCE_M:
        raise LineOfSightError('LOS_DISTANCE_LIMIT', '两点水平距离不能超过 20 km', maximum_m=LOS_MAX_DISTANCE_M)
    if raster.count != 1 or not raster.crs or raster.width * raster.height > 2_000_000:
        raise ValueError('DEM 缺少有效坐标系、波段不符或超出地形采样预算')

    to_raster = Transformer.from_crs('EPSG:4326', raster.crs, always_xy=True)
    to_geo = Transformer.from_crs(raster.crs, 'EPSG:4326', always_xy=True)
    transform = raster.transform
    inverse = ~transform
    heights = [sample_full_resolution_surface(raster, *point[:2]) for point in (start, end)]
    for label, height in zip(('A', 'B'), heights):
        if height is None:
            raise LineOfSightError('LOS_ENDPOINT_NO_DATA', f'{label} 点在有效 DEM 网格外或无有效高程', endpoint=label)

    def location(metres):
        if metres <= 0:
            return start[:2]
        if metres >= distance:
            return end[:2]
        return _GEOD.fwd(*start[:2], azimuth, metres)[:2]

    # Take the smaller ground dimension of each sampled pixel, measured in metres.
    probes = max(1, math.ceil(distance / 250))
    resolution = math.inf
    for i in range(probes + 1):
        lon, lat = location(distance * i / probes)
        x, y = to_raster.transform(lon, lat, errcheck=True)
        for dx, dy in ((transform.a, transform.d), (transform.b, transform.e)):
            neighbour = to_geo.transform(x + dx, y + dy, errcheck=True)
            resolution = min(resolution, _GEOD.inv(lon, lat, *neighbour)[2])
    if not math.isfinite(resolution) or resolution <= 0:
        raise ValueError('无法确定 DEM 地面分辨率')
    requested = min(spacing_m, resolution) if spacing_m is not None else resolution
    if requested < distance / LOS_MAX_INTERVALS:
        raise LineOfSightError('LOS_SAMPLE_LIMIT', '采样点超过预算，请缩短端点距离或增大采样间距',
                               maximum_samples=LOS_MAX_INTERVALS + 1)
    intervals = max(2, math.ceil(distance / requested))
    spacing = distance / intervals
    raw = raster.read(1, masked=True)
    mask = ~np.ma.getmaskarray(raw) & np.isfinite(raw.data)
    first_height = heights[0] + start[2]
    height_difference = heights[1] + end[2] - first_height
    samples = []
    previous_pixel = None
    for index in range(intervals + 1):
        metres = distance * index / intervals
        lon, lat = location(metres)
        terrain = (heights[0] if index == 0 else heights[1] if index == intervals
                   else sample_full_resolution_surface(raster, lon, lat))
        col, row = inverse @ to_raster.transform(lon, lat)
        pixel = (col - .5, row - .5)
        sight = first_height + height_difference * index / intervals
        samples.append(dict(lon=lon, lat=lat, distance_m=metres, terrain_m=terrain, sight_m=sight))
        if previous_pixel is not None and not _line_cells_valid(previous_pixel, pixel, mask):
            # Preserve measured endpoint heights even when the last step crosses a hole.
            samples[min(index, intervals - 1)]['terrain_m'] = None
        previous_pixel = pixel

    first = None
    unknown = False
    for i, sample in enumerate(samples):
        if sample['terrain_m'] is None:
            sample['status'] = 'unknown'
            unknown = True
        elif 0 < i < intervals and sample['terrain_m'] - sample['sight_m'] > 1e-7:
            sample['status'] = 'obstruction'
            if first is None:
                first = {key: value for key, value in sample.items() if key != 'status'}
        else:
            sample['status'] = 'clear'
    return dict(visible=None if unknown else first is None, first_obstruction=None if unknown else first,
                samples=samples, horizontal_distance_m=distance, height_difference_m=height_difference,
                spacing_m=spacing, dem_resolution_m=resolution)


def validate_dem_header(raster):
    """Apply the native analysis prerequisites without reading pixels."""
    if raster.count != 1 or not raster.crs or raster.width < 3 or raster.height < 3:
        raise ValueError('分析需要至少 3×3 且包含坐标系的单波段 DEM')
    if raster.width * raster.height > MAX_PIXELS:
        raise ValueError('DEM 超出区域分析预算，请先裁剪或分块')
    a = raster.transform
    if a.b != 0 or a.d != 0 or a.a <= 0 or a.e >= 0:
        raise ValueError('暂仅支持北向上且无旋转的 DEM')
    crs = CRS.from_user_input(raster.crs)
    if crs.is_geographic:
        if crs.to_epsg() != 4326:
            raise ValueError('地理坐标 DEM 暂仅支持 WGS84（EPSG:4326）')
    elif not crs.is_projected or not all(abs(axis.unit_conversion_factor - 1) < 1e-12 for axis in crs.axis_info[:2]):
        raise ValueError('DEM 坐标系必须为 EPSG:4326 或米制投影')
    return crs


def read_dem(raster):
    '''Read an unrotated DEM, returning masked elevations and local distances.'''
    crs = validate_dem_header(raster)
    a = raster.transform
    raw = raster.read(1, masked=True)
    values = np.asarray(raw.data, dtype=np.float64)
    valid = ~np.ma.getmaskarray(raw) & np.isfinite(values)
    if crs.is_geographic:
        rows = np.arange(raster.height)
        lat = a.f + (rows + .5) * a.e
        lon = a.c + .5 * a.a
        _, _, dx = _GEOD.inv(np.full_like(lat, lon), lat, np.full_like(lat, lon + a.a), lat)
        _, _, dy = _GEOD.inv(np.full_like(lat, lon), lat + .5 * a.e,
                             np.full_like(lat, lon), lat - .5 * a.e)
    else:
        # Projected metres can contain substantial scale distortion (e.g.
        # Web Mercator); obtain local ground spacing geodesically instead.
        rows = np.arange(raster.height)
        yy = a.f + (rows + .5) * a.e
        xx = np.full_like(yy, a.c + (raster.width / 2) * a.a)
        to_geo = Transformer.from_crs(crs, 'EPSG:4326', always_xy=True)
        lon, lat = to_geo.transform(xx, yy)
        lon_e, lat_e = to_geo.transform(xx + a.a, yy)
        lon_n, lat_n = to_geo.transform(xx, yy - a.e)
        _, _, dx = _GEOD.inv(lon, lat, lon_e, lat_e)
        _, _, dy = _GEOD.inv(lon, lat, lon_n, lat_n)
    if not np.isfinite(dx).all() or not np.isfinite(dy).all() or min(dx) <= 0 or min(dy) <= 0:
        raise ValueError('像元距离无效')
    return values, valid, dx, dy


def cell_areas(raster):
    """Compute approximate cell polygon areas in the EPSG:6933 equal-area CRS."""
    a = raster.transform
    xx, yy = np.meshgrid(a.c + np.arange(raster.width + 1) * a.a,
                         a.f + np.arange(raster.height + 1) * a.e)
    to_geo = Transformer.from_crs(raster.crs, 'EPSG:4326', always_xy=True)
    lon, lat = to_geo.transform(xx, yy)
    lon, lat = np.asarray(lon), np.asarray(lat)
    if (not np.isfinite(lon).all() or not np.isfinite(lat).all() or np.abs(lat).max() > 85
            or np.ptp(lon) > 180):
        raise ValueError('极区或跨日期变更线的面积暂不支持')
    x, y = Transformer.from_crs('EPSG:4326', 'EPSG:6933', always_xy=True).transform(lon, lat)
    x, y = np.asarray(x), np.asarray(y)
    x0, x1, x2, x3 = x[:-1, :-1], x[:-1, 1:], x[1:, 1:], x[1:, :-1]
    y0, y1, y2, y3 = y[:-1, :-1], y[:-1, 1:], y[1:, 1:], y[1:, :-1]
    # Translate to a local origin before shoelace to reduce cancellation.
    x1, x2, x3 = x1 - x0, x2 - x0, x3 - x0
    y1, y2, y3 = y1 - y0, y2 - y0, y3 - y0
    return np.abs(x1 * y2 - y1 * x2 + x2 * y3 - y2 * x3) / 2


def terrain_factors(raster):
    z, valid, dx, dy = read_dem(raster)
    h, w = z.shape
    valid3 = np.ones((h - 2, w - 2), dtype=bool)
    windows = []
    for y in range(3):
        for x in range(3):
            valid3 &= valid[y:y + h - 2, x:x + w - 2]
            windows.append(z[y:y + h - 2, x:x + w - 2])
    east = (z[1:-1, 2:] - z[1:-1, :-2]) / (2 * dx[1:-1, None])
    north = (z[:-2, 1:-1] - z[2:, 1:-1]) / (2 * dy[1:-1, None])
    slope = np.degrees(np.arctan(np.hypot(east, north)))
    aspect = np.mod(np.degrees(np.arctan2(-east, -north)), 360)
    # Azimuth 315° clockwise from north, altitude 45°.
    az, alt = np.radians(315), np.radians(45)
    nx, ny, nz = -east, -north, np.ones_like(east)
    illum = (nx * np.sin(az) * np.cos(alt) + ny * np.cos(az) * np.cos(alt) + nz * np.sin(alt))
    hill = np.clip(illum / np.sqrt(nx * nx + ny * ny + nz * nz), 0, 1) * 255
    relief = np.maximum.reduce(windows) - np.minimum.reduce(windows)
    result = {}
    for key, val in [('slope_deg', slope), ('aspect_deg', aspect), ('hillshade', hill), ('relief_m', relief)]:
        output = np.full((h, w), np.nan)
        output[1:-1, 1:-1] = np.where(valid3 & ((np.hypot(east, north) > 1e-12) if key == 'aspect_deg' else True), val, np.nan)
        result[key] = output
    return result


def _line(row0, col0, row1, col1):
    """Bresenham interior cells from observer to target, excluding endpoints."""
    x, y = col0, row0
    dx, dy = abs(col1 - x), -abs(row1 - y)
    sx, sy = (1 if x < col1 else -1), (1 if y < row1 else -1)
    err = dx + dy
    while (y, x) != (row1, col1):
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x += sx
        if e2 <= dx:
            err += dx
            y += sy
        if (y, x) != (row1, col1):
            yield y, x


def observer_mask(raster, dem, longitude, latitude, radius_m):
    z, valid, dx, dy = dem
    transform = Transformer.from_crs('EPSG:4326', raster.crs, always_xy=True)
    x, y = transform.transform(longitude, latitude)
    col, row = (~raster.transform) @ (x, y)
    row, col = math.floor(row), math.floor(col)
    h, w = z.shape
    if not (0 <= row < h and 0 <= col < w) or not valid[row, col]:
        raise ValueError('观察点位于 DEM 范围外或无有效高程')
    yy, xx = np.indices((h, w))
    # Local distances are derived from geodesic/projection units, not degrees.
    distance = np.hypot((xx - col) * dx[row], (yy - row) * dy[row])
    inside = distance <= radius_m
    if int(inside.sum()) > 60_000:
        raise ValueError('视域超出计算预算，请缩小半径')
    return row, col, distance, inside


def viewshed(raster, longitude, latitude, observer_height_m=1.7, target_height_m=0, radius_m=1000):
    args = (longitude, latitude, observer_height_m, target_height_m, radius_m)
    if (any(isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) for v in args)
            or abs(longitude) > 180 or abs(latitude) > 90 or not 0 <= observer_height_m <= 100
            or not 0 <= target_height_m <= 100 or not 0 < radius_m <= 5000):
        raise ValueError('观察点、高度或半径无效（半径不超过 5000 米）')
    dem = read_dem(raster)
    z, valid, dx, dy = dem
    h, w = z.shape
    row, col, distance, inside = observer_mask(raster, dem, longitude, latitude, radius_m)
    out = np.full((h, w), -1, dtype=np.int8)  # -1 outside; -2 unknown; 0 hidden; 1 visible
    out[inside & ~valid] = -2
    eye = z[row, col] + observer_height_m
    for r, c in np.argwhere(inside & valid):
        if (r, c) == (row, col):
            out[r, c] = 1
            continue
        total = distance[r, c]
        target_slope = (z[r, c] + target_height_m - eye) / total
        occluded, unknown = False, False
        for rr, cc in _line(row, col, int(r), int(c)):
            if not valid[rr, cc]:
                unknown = True
                break
            d = math.hypot((cc - col) * dx[row], (rr - row) * dy[row])
            if (z[rr, cc] - eye) / d > target_slope:
                occluded = True
                break
        out[r, c] = -2 if unknown else (0 if occluded else 1)
    areas = cell_areas(raster)
    stats = {name: float(areas[out == code].sum()) for name, code in [('visible_m2', 1), ('hidden_m2', 0), ('unknown_m2', -2)]}
    stats['valid_m2'] = stats['visible_m2'] + stats['hidden_m2']
    return out, stats, (row, col)
