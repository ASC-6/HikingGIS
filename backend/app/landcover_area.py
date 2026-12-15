"""Local WorldCover raster preview and geodesic pixel-centre area statistics.

No raster is written, reprojected, uploaded, or interpreted as land use. Output
areas are estimates: membership is by pixel centre, while per-pixel area is
computed on the WGS84 ellipsoid. Missing and unknown classes stay separate.
"""
from __future__ import annotations

import hashlib
import math
import struct
import zlib
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Geod
from rasterio.features import geometry_mask
from rasterio.windows import Window, bounds as window_bounds, from_bounds
from shapely.geometry import box, mapping, shape
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from .landcover import CLASSES
from .terrain.aoi import buffered_chunks

WORLD_COVER = Path(__file__).resolve().parents[2] / 'data/landcover/ESA_WorldCover_10m_2021_v200_N27E114_Map.tif'
_GEOD = Geod(ellps='WGS84')
_MAX_PIXELS = 4_000_000
_DATASET_SHA = '69d46093251324a1b6e90b4f31411de94a9023cfde407f69776dd0daef0a95ee'


def worldcover_metadata(path: Path = WORLD_COVER) -> dict:
    """Verify the existing file hash before describing it as the known dataset."""
    path = Path(path)
    if not path.is_file():
        raise ValueError('本地 WorldCover 数据不存在')
    with path.open('rb') as source:
        digest = hashlib.file_digest(source, 'sha256').hexdigest()
    if digest != _DATASET_SHA:
        raise ValueError('WorldCover 数据哈希与已知资产不一致，请检查')
    with rasterio.open(path) as raster:
        _validate_raster(raster)
        return {'dataset_id': 'esa-worldcover-2021-v200-n27e114',
                'source': 'ESA WorldCover 2021 v200', 'year': 2021, 'acquired_on': '2026-10-31', 'license': 'CC BY 4.0',
                'attribution': '© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium',
                'doi': '10.5281/zenodo.7254221', 'crs': str(raster.crs),
                'resolution_degrees': list(raster.res), 'nominal_resolution_m': 10,
                'bounds': list(raster.bounds), 'nodata': raster.nodata, 'sha256': digest,
                'size_bytes': path.stat().st_size, 'overviews': raster.overviews(1),
                'classes': [{'code': code, 'name': name, 'color': color} for code, (name, color) in CLASSES.items()],
                'note': '土地覆盖反映 2021 年分类结果，不代表现时土地利用、可见景观或安全性'}


def _validate_raster(raster):
    if (raster.crs is None or raster.crs.to_epsg() != 4326 or raster.count != 1
            or raster.transform.b != 0 or raster.transform.d != 0
            or raster.transform.a <= 0 or raster.transform.e >= 0):
        raise ValueError('分类栅格必须是北向 EPSG:4326 单波段数据')


def _window(raster, bounds):
    west, south, east, north = bounds
    overlap = box(*raster.bounds).intersection(box(west, south, east, north))
    if overlap.is_empty or overlap.area == 0:
        return None
    raw = from_bounds(*overlap.bounds, transform=raster.transform)
    x0, y0 = max(0, math.floor(raw.col_off)), max(0, math.floor(raw.row_off))
    x1, y1 = min(raster.width, math.ceil(raw.col_off + raw.width)), min(raster.height, math.ceil(raw.row_off + raw.height))
    window = Window(x0, y0, x1-x0, y1-y0)
    if window.width * window.height > _MAX_PIXELS:
        raise ValueError('土地覆盖请求超出像元预算，请缩小范围')
    return window


def area_statistics(path: Path, geometry) -> dict:
    """Summarise a WGS84 polygon with geodesic row-wise pixel areas in m²."""
    if geometry.is_empty or not geometry.is_valid or geometry.geom_type not in ('Polygon', 'MultiPolygon'):
        raise ValueError('分析范围必须是有效多边形')
    west, south, east, north = geometry.bounds
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90) or east - west > 180:
        raise ValueError('分析范围无效或跨越日期变更线')
    with rasterio.open(path) as raster:
        _validate_raster(raster)
        window = _window(raster, geometry.bounds)
        if window is None:
            return {'available': False, 'message': '当前土地覆盖数据没有覆盖分析范围', 'classes': [], 'coverage_pct': 0}
        data = raster.read(1, window=window, masked=True)
        inside = geometry_mask([mapping(geometry)], data.shape, raster.window_transform(window), invert=True)
        masks = np.ma.getmaskarray(data)
        totals = {code: 0.0 for code in CLASSES}
        nodata_area = unknown_area = valid_area = 0.0
        transform = raster.window_transform(window)
        for row in range(data.shape[0]):
            if not inside[row].any():
                continue
            x0, y0 = transform @ (0, row)
            x1, y1 = transform @ (1, row + 1)
            area = abs(_GEOD.polygon_area_perimeter([x0, x1, x1, x0], [y0, y0, y1, y1])[0])
            inrow = inside[row]
            nodata_area += int(np.count_nonzero(inrow & masks[row])) * area
            recognized = np.isin(data.data[row], list(CLASSES)) & inrow & ~masks[row]
            unknown_area += int(np.count_nonzero(inrow & ~masks[row] & ~recognized)) * area
            for code in np.unique(data.data[row][recognized]):
                amount = int(np.count_nonzero(recognized & (data.data[row] == code))) * area
                totals[int(code)] += amount
                valid_area += amount
        # Outside-raster area uses exact WGS84 geodesic polygon intersections;
        # pixel-centre membership inside the raster is an approximation.
        outside = geometry.difference(box(*raster.bounds))
        parts = list(outside.geoms) if outside.geom_type in ('MultiPolygon', 'GeometryCollection') else [outside]
        outside_area = sum(abs(_GEOD.geometry_area_perimeter(orient(part, sign=1))[0]) for part in parts if part.geom_type == 'Polygon')
        measured = valid_area + nodata_area + unknown_area + outside_area
        stats = [{'code': code, 'name': CLASSES[code][0], 'color': CLASSES[code][1],
                  'area_m2': area, 'pct_of_valid': area / valid_area * 100 if valid_area else 0}
                 for code, area in totals.items() if area > 0]
        return {'available': True, 'classes': stats, 'valid_area_m2': valid_area,
                'nodata_area_m2': nodata_area, 'unknown_area_m2': unknown_area,
                'outside_area_m2': outside_area, 'estimated_area_m2': measured,
                'coverage_pct': valid_area / measured * 100 if measured else 0,
                'method': 'WGS84 geodesic area per pixel row; pixel-centre inclusion',
                'warning': '像元中心近似计算面积，边缘像元可能引入误差；不代表当前土地利用或安全状态'}


def corridor_parts(segments, buffer_m: float):
    """Keep GPX pieces independent for rendering; dissolve overlaps for area only."""
    corridor = buffered_chunks(segments, buffer_m)
    by_segment = {}
    for feature in corridor['features']:
        index = feature['properties']['segment_index']
        by_segment.setdefault(index, []).append(shape(feature['geometry']))
    pieces = [(index, unary_union(parts)) for index, parts in sorted(by_segment.items())]
    geometry = unary_union([piece for _, piece in pieces])
    return (geometry, corridor['method']), pieces


def corridor_geometry(segments, buffer_m: float):
    return corridor_parts(segments, buffer_m)[0]


def corridor_statistics(path: Path, segments, buffer_m: float = 500, *, corridor=None) -> dict:
    geometry, method = corridor if corridor is not None else corridor_geometry(segments, buffer_m)
    result = area_statistics(path, geometry)
    result.update(buffer_m=buffer_m, buffer_method=method, buffer_approximate=True)
    return result


def rgba_preview(path: Path, bounds: tuple[float, float, float, float]) -> tuple[bytes, dict]:
    """Make an in-memory RGBA PNG of a bounded source window, without resampling."""
    if len(bounds) != 4 or not all(math.isfinite(v) for v in bounds):
        raise ValueError('影像范围无效')
    west, south, east, north = bounds
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError('影像范围无效')
    with rasterio.open(path) as raster:
        _validate_raster(raster)
        window = _window(raster, bounds)
        if window is None:
            raise ValueError('当前土地覆盖数据没有覆盖请求范围')
        data = raster.read(1, window=window, masked=True)
        rgba = np.zeros((*data.shape, 4), dtype=np.uint8)
        for code, (_, color) in CLASSES.items():
            valid = (data.data == code) & ~np.ma.getmaskarray(data)
            rgba[valid] = [int(color[i:i+2], 16) for i in (1, 3, 5)] + [255]
        def chunk(kind, content):
            data = kind + content
            return struct.pack('>I', len(content)) + data + struct.pack('>I', zlib.crc32(data) & 0xffffffff)
        scanlines = b''.join(b'\x00' + row.tobytes() for row in rgba)
        png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', data.shape[1], data.shape[0], 8, 6, 0, 0, 0))
               + chunk(b'IDAT', zlib.compress(scanlines)) + chunk(b'IEND', b''))
        return png, {'bounds': list(window_bounds(window, raster.transform)),
                                   'width': data.shape[1], 'height': data.shape[0],
                                   'horizontal_crs': 'EPSG:4326', 'resampling': 'none',
                                   'mask': 'NoData and unrecognized classes transparent'}
