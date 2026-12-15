"""Drape a parsed GPX on the full-resolution DEM triangle surface.

All coordinates are WGS84 lon/lat and all distances and heights are in metres.
Original parser segments remain separate; this module never uses GPS elevation.
"""
from __future__ import annotations

import math

import numpy as np
from pyproj import Geod, Transformer

from .dem_surface import sample_full_resolution_surface

_GEOD = Geod(ellps='WGS84')


def _touching_cells(position, size):
    # An outer centre-grid edge has one interior cell; an internal grid line
    # touches both. Round before selecting neighbours to handle projection
    # roundoff near a grid line without selecting a cell one place away.
    nearest = round(position)
    if abs(position - nearest) < 1e-10:
        return tuple(index for index in (nearest - 1, nearest) if 0 <= index < size - 1)
    return (math.floor(position),)


def _line_cells_valid(first, second, mask):
    """Conservatively check centre-grid cells crossed by a projected chord."""
    x0, y0 = first
    x1, y1 = second
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
        return False
    cuts = [0., 1.]
    for start, end in ((x0, x1), (y0, y1)):
        if start == end:
            continue
        low, high = sorted((start, end))
        if high - low > max(mask.shape) + 1:
            return False
        for boundary in range(math.floor(low) + 1, math.ceil(high)):
            t = (boundary - start) / (end - start)
            if 0 < t < 1:
                cuts.append(t)
    cuts.sort()
    for left, right in zip(cuts, cuts[1:]):
        t = (left + right) / 2
        x, y = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
        cols = _touching_cells(x, mask.shape[1])
        rows = _touching_cells(y, mask.shape[0])
        if not cols or not rows:
            return False
        for r in rows:
            for c in cols:
                if r < 0 or c < 0 or r + 1 >= mask.shape[0] or c + 1 >= mask.shape[1]:
                    return False
                if not mask[r:r + 2, c:c + 2].all():
                    return False
    return True


def drape_track(raster, segments, spacing_m=15.0, *, max_samples=150000):
    """Sample geodesically densified source segments without joining missing runs.

    Raster and its vertical datum must be validated by the caller. Each run
    carries one distance from the original segment start per coordinate. A
    NoData break keeps that distance, while a new source segment starts at zero.
    The mask guard traverses a projected chord between samples; the geodesic
    curve remains approximated.
    """
    if isinstance(spacing_m, bool) or not isinstance(spacing_m, (int, float)) or not math.isfinite(spacing_m) or not 0 < spacing_m <= 1000:
        raise ValueError('路线采样间距必须为 0 至 1000 米之间的正数')
    if isinstance(max_samples, bool) or not isinstance(max_samples, int) or not 1 <= max_samples <= 500000:
        raise ValueError('路线采样预算无效')

    runs = []
    count = missing = guarded_breaks = 0
    start = end = None
    seen_start = False
    if raster is not None:
        if raster.crs is None or raster.width * raster.height > 2_000_000:
            raise ValueError('DEM 缺少坐标系或超过地形采样预算')
        cells = raster.read(1, masked=True)
        mask = ~np.ma.getmaskarray(cells) & np.isfinite(cells.data)
        projection = Transformer.from_crs('EPSG:4326', raster.crs, always_xy=True)
        inverse = ~raster.transform
    else:
        mask = None
    for segment_index, segment in enumerate(segments):
        points = []
        for point in segment:
            try:
                lon, lat = float(point['lon']), float(point['lat'])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError('轨迹坐标无效') from exc
            if not (math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90):
                raise ValueError('轨迹坐标无效')
            points.append((lon, lat))
        if not points:
            continue

        current = []
        current_distances_m = []
        previous_pixel = None

        def emit():
            nonlocal current, current_distances_m, previous_pixel
            if current:
                runs.append({'segment_index': segment_index, 'coordinates': current,
                             'segment_distances_m': current_distances_m})
                current = []
                current_distances_m = []
            previous_pixel = None

        def visit(lon, lat, segment_distance_m):
            nonlocal count, missing, start, end, seen_start, previous_pixel, guarded_breaks
            if count >= max_samples:
                raise ValueError('路线采样超过预算，请增加间距或分块处理')
            count += 1
            height = sample_full_resolution_surface(raster, lon, lat)
            item = None if height is None or not math.isfinite(height) else [lon, lat, float(height)]
            if not seen_start:
                start = item
                seen_start = True
            end = item
            if item is None:
                missing += 1
                emit()
            else:
                if mask is not None:
                    x, y = projection.transform(lon, lat)
                    col, row = inverse @ (x, y)
                    pixel = (col - .5, row - .5)
                    if previous_pixel is not None and not _line_cells_valid(previous_pixel, pixel, mask):
                        emit()
                        guarded_breaks += 1
                    previous_pixel = pixel
                current.append(item)
                current_distances_m.append(segment_distance_m)

        segment_distance_m = 0.0
        visit(*points[0], segment_distance_m)
        for first, second in zip(points, points[1:]):
            azimuth, _, distance = _GEOD.inv(*first, *second)
            if not math.isfinite(distance):
                raise ValueError('轨迹测地线计算失败')
            # Duplicate positions need no additional sampling or invented edge.
            if distance == 0:
                continue
            count_on_edge = max(1, math.ceil(distance / spacing_m))
            if count_on_edge > max_samples - count:
                raise ValueError('路线采样超过预算，请增加间距或分块处理')
            for index in range(1, count_on_edge):
                edge_distance_m = distance * index / count_on_edge
                lon, lat, _ = _GEOD.fwd(*first, azimuth, edge_distance_m)
                visit(lon, lat, segment_distance_m + edge_distance_m)
            segment_distance_m += distance
            visit(*second, segment_distance_m)
        emit()
    return {'segments': runs, 'sample_count': count, 'missing_count': missing,
            'start': start, 'end': end, 'sampling_method': 'dem_grid_triangle_stride_1',
            'spacing_m': float(spacing_m), 'guarded_break_count': guarded_breaks,
            'limitations': '相邻采样点间按投影直线检查掩膜；测地曲线仍为近似'}
