"""Build a local pixel-centre DEM mesh without crossing invalid raster cells."""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import rasterio
from rasterio.warp import transform


def build_surface(path: Path, stride: int = 1, *, vertical_datum: str) -> dict:
    if not isinstance(stride, int) or not 1 <= stride <= 32:
        raise ValueError('采样步长必须是 1 至 32 的整数')
    if vertical_datum != 'WGS84 ellipsoidal height, metres':
        raise ValueError('地表网格要求已确认的 WGS84 椭球高（米）')
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with rasterio.open(path) as raster:
        if raster.count != 1 or raster.crs is None or raster.width * raster.height > 2_000_000:
            raise ValueError('需要有坐标系且不超过像元预算的单波段 DEM')
        values = raster.read(1, masked=True)
        valid = ~np.ma.getmaskarray(values) & np.isfinite(values.data)
        rows = list(range(0, raster.height, stride))
        cols = list(range(0, raster.width, stride))
        if rows[-1] != raster.height - 1:
            rows.append(raster.height - 1)
        if cols[-1] != raster.width - 1:
            cols.append(raster.width - 1)
        indexes = {}
        vertices = []
        for row in rows:
            for col in cols:
                if valid[row, col]:
                    x, y = raster.xy(row, col)
                    indexes[row, col] = len(vertices)
                    vertices.append([x, y, float(values.data[row, col])])
        if vertices:
            lon, lat = transform(raster.crs, 'EPSG:4326', [v[0] for v in vertices], [v[1] for v in vertices])
            vertices = [[x, y, v[2]] for x, y, v in zip(lon, lat, vertices)]
        triangles = []
        for r0, r1 in zip(rows, rows[1:]):
            for c0, c1 in zip(cols, cols[1:]):
                # Conservative for downsampling: never bridge an invalid source pixel.
                if not valid[r0:r1 + 1, c0:c1 + 1].all():
                    continue
                a, b, c, d = (indexes[r0, c0], indexes[r0, c1], indexes[r1, c0], indexes[r1, c1])
                triangles.extend([[a, c, b], [b, c, d]])
        return {'format': 'hikinggis-dem-grid-v1', 'source_sha256': digest,
                'horizontal_crs': 'EPSG:4326', 'source_crs': str(raster.crs),
                'vertical_datum': vertical_datum, 'stride_pixels': stride,
                'nodata': raster.nodata, 'width': raster.width, 'height': raster.height,
                'valid_pixels': int(valid.sum()), 'vertices': vertices, 'triangles': triangles,
                'sampling': 'pixel-centre; entire source cell must be valid'}


def _sample_cell(raster, lon: float, lat: float):
    """Read a valid pixel-centre cell and fractional position, or None."""
    if raster.crs is None or not np.isfinite([lon, lat]).all():
        return None
    x, y = transform('EPSG:4326', raster.crs, [lon], [lat])
    col, row = (~raster.transform) @ (x[0], y[0])
    col -= .5
    row -= .5
    # A WGS84 round trip can move an outer pixel centre by a small fraction of a pixel.
    tolerance = 1e-9
    if raster.width < 2 or raster.height < 2 or not (
        -tolerance <= col <= raster.width - 1 + tolerance and -tolerance <= row <= raster.height - 1 + tolerance
    ):
        return None
    col = max(0.0, min(col, raster.width - 1))
    row = max(0.0, min(row, raster.height - 1))
    # The outermost pixel centres are vertices of the mesh too. Use the last
    # existing cell at its right/bottom edge instead of rejecting that boundary.
    c0 = min(int(np.floor(col)), raster.width - 2)
    r0 = min(int(np.floor(row)), raster.height - 2)
    cell = raster.read(1, window=((r0, r0 + 2), (c0, c0 + 2)), masked=True)
    if np.ma.getmaskarray(cell).any() or not np.isfinite(cell.data).all():
        return None
    a, b, c, d = map(float, (cell[0, 0], cell[0, 1], cell[1, 0], cell[1, 1]))
    u, v = col - c0, row - r0
    return a, b, c, d, u, v


def sample_full_resolution_surface(raster, lon: float, lat: float) -> float | None:
    """Sample the same pixel-centre triangles as stride=1, without display offset.

    Returns None outside the centre grid or if any corner of a cell is masked;
    this deliberately matches the conservative mesh, not raster nearest-neighbour.
    """
    cell = _sample_cell(raster, lon, lat)
    if cell is None:
        return None
    a, b, c, d, u, v = cell
    if u + v <= 1:
        return a * (1 - u - v) + b * u + c * v
    return d * (u + v - 1) + b * (1 - v) + c * (1 - u)


def sample_bilinear(raster, lon: float, lat: float) -> float | None:
    """Bilinear pixel-centre interpolation; never interpolate across NoData."""
    cell = _sample_cell(raster, lon, lat)
    if cell is None:
        return None
    a, b, c, d, u, v = cell
    return a * (1 - u) * (1 - v) + b * u * (1 - v) + c * (1 - u) * v + d * u * v
