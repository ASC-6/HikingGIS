"""Generate a local Delaunay TIN from the verified ellipsoidal FABDEM crop."""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
from pathlib import Path

import numpy as np
import pyproj
import rasterio
import shapely
from pyproj import Transformer
from rasterio.transform import xy
from shapely import MultiPoint, delaunay_triangles


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def create_tin(data, valid, transform, source_crs, stride):
    if stride < 1:
        raise ValueError('采样间隔必须为正整数')
    rows = list(range(0, data.shape[0], stride))
    cols = list(range(0, data.shape[1], stride))
    if rows[-1] != data.shape[0] - 1:
        rows.append(data.shape[0] - 1)
    if cols[-1] != data.shape[1] - 1:
        cols.append(data.shape[1] - 1)
    center_lon, center_lat = xy(transform, data.shape[0] // 2, data.shape[1] // 2)
    to_geo = Transformer.from_crs(source_crs, 'EPSG:4326', always_xy=True)
    center_lon, center_lat = to_geo.transform(center_lon, center_lat)
    zone = min(60, max(1, int((center_lon + 180) // 6) + 1))
    epsg = (32600 if center_lat >= 0 else 32700) + zone
    to_utm = Transformer.from_crs(source_crs, f'EPSG:{epsg}', always_xy=True)
    vertices, projected, positions = [], [], []
    for row in rows:
        for col in cols:
            if not valid[row, col]:
                continue
            sx, sy = xy(transform, row, col)
            lon, lat = to_geo.transform(sx, sy)
            x, y = to_utm.transform(sx, sy)
            vertices.append([float(lon), float(lat), float(data[row, col])])
            projected.append((float(x), float(y)))
            positions.append((row, col))
    if len(vertices) < 3:
        raise ValueError('有效采样点不足，无法生成 TIN')
    index = {point: i for i, point in enumerate(projected)}
    if len(index) != len(projected):
        raise ValueError('投影后的采样点重复')
    # Integral image gives a conservative rejection of any triangle whose pixel
    # bounding rectangle contains NoData. This may omit valid edge triangles.
    invalid = (~valid).astype(np.int64)
    integral = np.pad(invalid.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    triangles = []
    rejected = 0
    for polygon in delaunay_triangles(MultiPoint(projected)).geoms:
        ids = [index[(float(x), float(y))] for x, y in list(polygon.exterior.coords)[:3]]
        rr = [positions[i][0] for i in ids]
        cc = [positions[i][1] for i in ids]
        r0, r1, c0, c1 = min(rr), max(rr), min(cc), max(cc)
        no_data_count = integral[r1 + 1, c1 + 1] - integral[r0, c1 + 1] - integral[r1 + 1, c0] + integral[r0, c0]
        if no_data_count or r1 - r0 > stride or c1 - c0 > stride:
            rejected += 1
            continue
        triangles.append(ids)
    if not triangles:
        raise ValueError('过滤后无有效三角形')
    return vertices, triangles, {'projection': f'EPSG:{epsg}', 'sampled_candidates': len(rows) * len(cols),
        'nodata_samples_removed': len(rows) * len(cols) - len(vertices), 'triangles_rejected': rejected,
        'sampling_stride_pixels': stride}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--stride', type=int, default=6)
    args = parser.parse_args()
    metadata = args.output.with_suffix('.metadata.json')
    if args.output.exists() or metadata.exists():
        raise FileExistsError('Output or metadata already exists; choose a new output path')
    with rasterio.open(args.input) as src:
        if not src.crs:
            raise ValueError('输入栅格缺少坐标系')
        a = src.read(1, masked=True)
        valid = ~np.ma.getmaskarray(a) & np.isfinite(a.data)
        vertices, triangles, stats = create_tin(a.data, valid, src.transform, src.crs, args.stride)
        stats.update({'source_crs': str(src.crs), 'source_resolution_degrees': list(src.res),
                      'nominal_source_resolution': 'approximately 30 m', 'source_nodata': src.nodata})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result = {'format': 'hikinggis-tin-v1', 'vertices_lon_lat_ellipsoidal_m': vertices, 'triangles': triangles}
    with args.output.open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    stats.update({'source': 'FABDEM V1-2 WGS84 ellipsoidal height derived DEM', 'vertical_datum': 'WGS84 ellipsoidal height, metres',
        'input_file': str(args.input), 'input_sha256': sha256(args.input), 'output_file': str(args.output),
        'output_sha256': sha256(args.output), 'vertex_count': len(vertices), 'triangle_count': len(triangles),
        'sampling_strategy': 'Every N source pixel centers plus last row and column; reject triangles whose pixel bounding box contains NoData or spans more than N pixels',
        'sampling_interval': f'{args.stride} pixels, nominally {args.stride * 30} m; actual east-west spacing varies with latitude',
        'limitations': 'TIN represents sampled DEM and does not increase source accuracy; conservative gaps can remain near NoData.',
        'versions': {'python': platform.python_version(), 'numpy': np.__version__, 'rasterio': rasterio.__version__, 'pyproj': pyproj.__version__, 'shapely': shapely.__version__, 'geos': shapely.geos_version_string}})
    with metadata.open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(stats, ensure_ascii=False, indent=2))
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
