"""Build an experimental local quantized-mesh pyramid from verified ellipsoid DEM.

The mesh covers only valid raster cells: no global elevation is invented. It is
not production-ready until Cesium browser, coverage and tile seams are checked.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import rasterio
from quantized_mesh_tile import decode, encode


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def indices(low, high, start, width, count):
    # Quantized coordinates are integral; never create collapsed vertices.
    lo = max(0, math.ceil((low - start) / width * 32767))
    hi = min(32767, math.floor((high - start) / width * 32767))
    if hi - lo < 1:
        return []
    return np.unique(np.rint(np.linspace(lo, hi, min(count, hi - lo + 1))).astype(int))


def build(source, output, max_level, grid_size):
    if output.exists():
        raise ValueError('输出目录已存在，拒绝覆盖')
    with rasterio.open(source) as dem:
        if dem.crs is None or dem.crs.to_epsg() != 4326 or dem.count != 1:
            raise ValueError('输入必须是 EPSG:4326 单波段椭球高 DEM')
        a = dem.transform
        if a.b != 0 or a.d != 0 or a.a <= 0 or a.e >= 0:
            raise ValueError('输入必须为北向上栅格')
        # Restrict interpolation/sampling to valid cell centres, never outside.
        west, east = dem.bounds.left + a.a / 2, dem.bounds.right - a.a / 2
        south, north = dem.bounds.bottom - a.e / 2, dem.bounds.top + a.e / 2
        pyramid = []
        stats = []
        for level in range(max_level + 1):
            size = 180 / (2 ** level)
            xmin = int(math.floor((west + 180) / size))
            xmax = int(math.floor((east + 180) / size))
            ymin = int(math.floor((south + 90) / size))
            ymax = int(math.floor((north + 90) / size))
            pyramid.append([dict(startX=xmin, endX=xmax, startY=ymin, endY=ymax)])
            for x in range(xmin, xmax + 1):
                for y in range(ymin, ymax + 1):
                    left, bottom = -180 + x * size, -90 + y * size
                    qx = indices(west, east, left, size, grid_size)
                    qy = indices(south, north, bottom, size, grid_size)
                    if len(qx) < 2 or len(qy) < 2:
                        raise ValueError('瓦片有效区域过窄，无法生成非退化网格')
                    xs = left + qx / 32767 * size
                    ys = bottom + qy / 32767 * size
                    points = [(float(lon), float(lat)) for lat in ys for lon in xs]
                    values = np.array([v[0] for v in dem.sample(points, masked=True)])
                    if np.ma.is_masked(values) or not np.isfinite(values).all() or (dem.nodata is not None and (values == dem.nodata).any()):
                        raise ValueError('采样遇到 NoData；为避免跨越缺失区域，停止生成')
                    rows, cols = len(ys), len(xs)
                    coords = [(lon, lat, float(height)) for (lon, lat), height in zip(points, values)]
                    triangles = []
                    for row in range(rows - 1):
                        for col in range(cols - 1):
                            i = row * cols + col
                            triangles.extend(((coords[i], coords[i + 1], coords[i + cols + 1]),
                                              (coords[i], coords[i + cols + 1], coords[i + cols])))
                    bounds = (left, bottom, left + size, bottom + size)
                    tile = encode(triangles, bounds=bounds)
                    path = output / str(level) / str(x) / f'{y}.terrain'
                    path.parent.mkdir(parents=True, exist_ok=True)
                    tile.toFile(str(path))
                    check = decode(str(path), bounds)
                    if len(check.indices) != len(triangles) * 3 or not check.u:
                        raise ValueError('瓦片解码复核失败')
                    stats.append(dict(z=level, x=x, y=y, vertices=len(check.u), triangles=len(check.indices) // 3,
                                      min_height_m=check.header['minimumHeight'], max_height_m=check.header['maximumHeight'], sha256=digest(path)))
        layer = dict(tilejson='2.1.0', format='quantized-mesh-1.0', version='1.0.0', scheme='tms',
                     projection='EPSG:4326', tiles=['{z}/{x}/{y}.terrain?v={version}'],
                     bounds=[west, south, east, north], available=pyramid,
                     attribution='FABDEM V1-2, University of Bristol, CC BY-NC-SA 4.0; EGM2008 / NGA')
        (output / 'layer.json').write_text(json.dumps(layer, indent=2), encoding='utf-8')
        metadata = dict(source=str(source), source_sha256=digest(source), vertical_datum='WGS84 ellipsoidal metres (input must be independently verified)',
                        sampling='nearest DEM pixel; max grid size per tile', grid_size=grid_size,
                        missing_data='NoData rejected, no outside coverage fill', max_level=max_level,
                        status='experimental: Cesium browser, availability and seams not yet verified', tiles=stats)
        (output / 'build-metadata.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
        print(f'生成并解码验证 {len(stats)} 个瓦片；浏览器和边界尚需验证。')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='已验证的 WGS84 椭球高 GeoTIFF')
    parser.add_argument('output', type=Path, help='不存在的新目录')
    parser.add_argument('--max-level', type=int, default=12, choices=range(0, 16))
    parser.add_argument('--grid-size', type=int, default=65, choices=range(2, 129))
    args = parser.parse_args()
    build(args.source, args.output, args.max_level, args.grid_size)
