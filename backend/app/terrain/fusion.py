"""Experimental aligned-raster fusion; inputs must already be transformed.

Only valid overlapping samples may be blended. No reprojection, interpolation,
terrain generation or assumptions about data availability are performed here.
"""
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class GridReference:
    horizontal_crs: str
    vertical_datum: str
    unit: str
    transform: tuple[float, float, float, float, float, float]


def fuse_aligned(local, global_height, local_valid, global_valid, weight, *, local_grid, global_grid):
    """Return metres, validity, source codes, and global-minus-local statistics.

    Codes: 0 missing, 1 global only, 2 local only, 3 overlap blended.
    Weight is the local fraction in [0,1]; alignment must be established upstream.
    """
    if local_grid != global_grid or not local_grid.horizontal_crs or not local_grid.vertical_datum or local_grid.unit != 'm':
        raise ValueError('必须先统一水平网格、垂直基准和米制单位')
    if len(local_grid.transform) != 6 or not np.isfinite(local_grid.transform).all():
        raise ValueError('网格变换无效')
    a, b = np.asarray(local, dtype=float), np.asarray(global_height, dtype=float)
    lv, gv, w = np.asarray(local_valid), np.asarray(global_valid), np.asarray(weight, dtype=float)
    if a.ndim != 2 or a.shape != b.shape or lv.shape != a.shape or gv.shape != a.shape or w.shape != a.shape:
        raise ValueError('输入必须为同尺寸二维网格')
    if lv.dtype != np.bool_ or gv.dtype != np.bool_:
        raise ValueError('有效性掩膜必须为布尔型')
    if not np.isfinite(a[lv]).all() or not np.isfinite(b[gv]).all():
        raise ValueError('有效高程必须为有限值')
    both = lv & gv
    if not np.isfinite(w[both]).all() or ((w[both] < 0) | (w[both] > 1)).any():
        raise ValueError('重叠区域权重须在 0 到 1 之间')
    output = np.full(a.shape, np.nan)
    source = np.zeros(a.shape, dtype=np.uint8)
    output[gv & ~lv], source[gv & ~lv] = b[gv & ~lv], 1
    output[lv & ~gv], source[lv & ~gv] = a[lv & ~gv], 2
    output[both], source[both] = w[both] * a[both] + (1 - w[both]) * b[both], 3
    delta = b[both] - a[both]
    stats = None if delta.size == 0 else {'count': int(delta.size), 'min_m': float(delta.min()),
        'max_m': float(delta.max()), 'mean_m': float(delta.mean()),
        'rmse_m': float(np.sqrt(np.mean(delta ** 2))), 'p95_absolute_m': float(np.percentile(np.abs(delta), 95))}
    return output, lv | gv, source, stats
