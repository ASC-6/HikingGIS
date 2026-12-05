"""Create a local visual hillshade from a verified DEM without changing it.

The image is only a visual overlay: height sampling must use the DEM or terrain.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import zlib
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Geod


def chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


def render(source: Path, output: Path) -> dict:
    metadata = output.with_suffix('.metadata.json')
    if output.exists() or metadata.exists():
        raise FileExistsError('输出已存在，拒绝覆盖')
    with rasterio.open(source) as src:
        if src.crs is None or src.crs.to_epsg() != 4326 or src.count != 1:
            raise ValueError('输入必须是 EPSG:4326 单波段 DEM')
        z = src.read(1, masked=True)
        invalid = np.ma.getmaskarray(z) | ~np.isfinite(z.data)
        if invalid.any() or min(z.shape) < 3:
            raise ValueError('晕渲暂不支持存在 NoData 或尺寸过小的输入')
        lon = (src.bounds.left + src.bounds.right) / 2
        lat = (src.bounds.top + src.bounds.bottom) / 2
        geod = Geod(ellps='WGS84')
        dx = abs(geod.inv(lon, lat, lon + src.res[0], lat)[2])
        dy = abs(geod.inv(lon, lat, lon, lat + abs(src.res[1]))[2])
        north_down, east = np.gradient(z.data.astype('float64'), dy, dx)
        north = -north_down
        sun_azimuth, sun_altitude = math.radians(315), math.radians(45)
        nx, ny, nz = -east, -north, np.ones_like(east)
        denom = np.sqrt(nx * nx + ny * ny + nz * nz)
        light = (nx * math.sin(sun_azimuth) * math.cos(sun_altitude)
                 + ny * math.cos(sun_azimuth) * math.cos(sun_altitude)
                 + nz * math.sin(sun_altitude)) / denom
        shade = np.clip(0.36 + 0.64 * np.maximum(light, 0), 0, 1)
        rgb = np.stack([shade * 190, shade * 205, shade * 178], axis=-1).astype('uint8')
        h, w = rgb.shape[:2]
        scanlines = b''.join(b'\x00' + rgb[row].tobytes() for row in range(h))
        png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
               + chunk(b'IDAT', zlib.compress(scanlines, 9)) + chunk(b'IEND', b''))
        bounds = [src.bounds.left, src.bounds.bottom, src.bounds.right, src.bounds.top]
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('xb') as file:
        file.write(png)
    result = {'bounds_wgs84': bounds, 'width': w, 'height': h, 'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
              'image_sha256': hashlib.sha256(png).hexdigest(), 'purpose': 'display hillshade only; not elevation data',
              'azimuth_degrees': 315, 'altitude_degrees': 45, 'dx_m': dx, 'dy_m': dy}
    with metadata.open('x', encoding='utf-8') as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(json.dumps(render(args.source, args.output), ensure_ascii=False, indent=2))
