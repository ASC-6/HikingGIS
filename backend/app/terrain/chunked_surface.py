"""Immutable windowed DEM grids with shared pixel-centre edges.

This is a local product builder, not a TerrainProvider or catalogue registration.
Adjacent chunks overlap one vertex row/column, but own disjoint raster *cells*.
Incomplete runs retain verified chunks and publish an explicitly partial manifest.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window
from rasterio.warp import transform

from app.catalog.files import publish_bytes, resolve_relative

_DATUM = 'WGS84 ellipsoidal height, metres'
_ALGORITHM = 'pixel-centre-window-grid-v1'


def _bytes(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _hash_file(path: Path) -> str:
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def inspect_chunked_surface(root: Path, relative: str, expected_sha256: str, source_sha256: str,
                            *, require_complete: bool = True) -> dict:
    """Validate an immutable manifest, every ready chunk and its recipe.

    Reject duplicate, missing, unsafe or overlapping cell windows. This is a
    verifier, never a repair operation. It validates partial manifests too,
    but they may not be presented as ready products.
    """
    path = resolve_relative(root, relative)
    products = (root / 'data/terrain/products').resolve()
    if not path.is_relative_to(products) or not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError('分块清单不存在、路径无效或过大')
    if _hash_file(path) != expected_sha256:
        raise ValueError('分块清单哈希不一致')
    try:
        manifest = json.loads(path.read_text(encoding='utf-8'))
        if (not isinstance(manifest, dict) or manifest.get('format') != 'hikinggis-dem-grid-chunk-manifest-v1'
                or manifest.get('source_sha256') != source_sha256
                or manifest.get('horizontal_crs') != 'EPSG:4326' or manifest.get('vertical_datum') != _DATUM
                or manifest.get('algorithm_version') != _ALGORITHM
                or manifest.get('status') not in ('complete', 'partial')):
            raise ValueError('分块清单来源、格式或状态无效')
        width, height, size = (manifest.get(k) for k in ('source_width', 'source_height', 'chunk_cells'))
        if (any(isinstance(v, bool) or not isinstance(v, int) for v in (width, height, size))
                or width < 2 or height < 2 or not 1 <= size <= 512):
            raise ValueError('分块尺寸无效')
        count = math.ceil((height - 1) / size) * math.ceil((width - 1) / size)
        items = manifest.get('chunks')
        if (count > 100_000 or manifest.get('total_chunks') != count
                or not isinstance(items, list) or len(items) != count):
            raise ValueError('分块数量不完整')
        expected = {(r, c, min(size, height - 1-r), min(size, width - 1-c))
                    for r in range(0, height - 1, size) for c in range(0, width - 1, size)}
        seen, seen_keys, failures = set(), set(), []
        triangle_count = 0
        base_keys = ('dataset_id', 'source_sha256', 'source_crs', 'horizontal_crs', 'vertical_datum', 'unit',
                     'nodata', 'nodata_policy', 'algorithm_version', 'transform', 'resolution', 'source_width',
                     'source_height', 'chunk_cells')
        for item in items:
            if not isinstance(item, dict):
                raise ValueError('分块记录无效')
            window = tuple(item.get('cell_window', ()))
            if window not in expected or window in seen:
                raise ValueError('分块窗口重复或缺失')
            seen.add(window)
            key = item.get('key')
            if not isinstance(key, str) or len(key) != 64 or any(c not in '0123456789abcdef' for c in key):
                raise ValueError('分块键无效')
            if key in seen_keys:
                raise ValueError('分块键重复')
            seen_keys.add(key)
            if item.get('relative_path') != f'data/terrain/chunk-cache/{key}.json':
                raise ValueError('分块路径无效')
            r, c, cy, cx = window
            if item.get('pixel_window') != [r, c, cy + 1, cx + 1]:
                raise ValueError('分块像元窗口无效')
            if item.get('status') != 'ready':
                if item.get('status') != 'needs_review':
                    raise ValueError('分块状态无效')
                failures.append(key)
                continue
            chunk = resolve_relative(root, item['relative_path'])
            sidecar = resolve_relative(root, item['relative_path'] + '.manifest.json')
            if (not chunk.is_file() or not sidecar.is_file() or chunk.stat().st_size > 64 * 1024 * 1024
                    or sidecar.stat().st_size > 100_000):
                raise ValueError('分块或清单缺失')
            meta = json.loads(sidecar.read_text(encoding='utf-8'))
            data = json.loads(chunk.read_text(encoding='utf-8'))
            if not isinstance(meta, dict) or not isinstance(data, dict):
                raise ValueError('分块内容无效')
            recipe = meta.get('recipe')
            if (not isinstance(recipe, dict) or _hash_file(chunk) != item.get('sha256')
                    or meta.get('sha256') != item.get('sha256') or meta.get('size_bytes') != chunk.stat().st_size
                    or any(recipe.get(k) != manifest.get(k) for k in base_keys)
                    or recipe.get('cell_window') != item['cell_window'] or recipe.get('pixel_window') != item['pixel_window']
                    or hashlib.sha256(_bytes(recipe)).hexdigest() != key
                    or data.get('format') != 'hikinggis-dem-grid-chunk-v1' or data.get('recipe') != recipe
                    or not isinstance(data.get('vertices'), list) or not isinstance(data.get('triangles'), list)):
                raise ValueError('分块、清单与处理配方不一致')
            vertices, triangles = data['vertices'], data['triangles']
            if len(vertices) > (cy + 1) * (cx + 1) or len(triangles) > 2 * cy * cx:
                raise ValueError('分块几何数量无效')
            for vertex in vertices:
                if (not isinstance(vertex, list) or len(vertex) != 3
                        or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in vertex)
                        or not -180 <= vertex[0] <= 180 or not -90 <= vertex[1] <= 90):
                    raise ValueError('分块顶点无效')
            for triangle in triangles:
                if (not isinstance(triangle, list) or len(triangle) != 3
                        or any(isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(vertices) for i in triangle)
                        or len(set(triangle)) != 3):
                    raise ValueError('分块三角形无效')
            triangle_count += len(triangles)
        if (set(manifest.get('failed_chunks', [])) != set(failures)
                or (manifest['status'] == 'complete') != (not failures)):
            raise ValueError('分块完成状态不一致')
        if require_complete and failures:
            raise ValueError('分块产品不完整')
        if not failures and triangle_count == 0:
            raise ValueError('分块产品没有有效地表三角形')
        return {'manifest': manifest, 'sha256': expected_sha256, 'total_chunks': count,
                'ready_chunks': count-len(failures), 'triangle_count': triangle_count, 'status': manifest['status']}
    except (OSError, TypeError, KeyError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError('分块产品读取失败') from exc


def _publish_identical(root: Path, relative: str, payload: bytes) -> None:
    try:
        publish_bytes(root, relative, payload)
    except FileExistsError:
        path = resolve_relative(root, relative)
        if not path.is_file() or path.read_bytes() != payload:
            raise ValueError('已有文件与预期不一致，拒绝覆盖') from None


def _nodata(value):
    if value is None:
        return None
    if not math.isfinite(value):
        return 'NaN' if math.isnan(value) else ('Infinity' if value > 0 else '-Infinity')
    return float(value)


def _window_grid(raster, row: int, col: int, cells_y: int, cells_x: int) -> dict:
    """Build cells [row,row+cells_y) x [col,col+cells_x), with halo vertices."""
    pixels = raster.read(1, window=Window(col, row, cells_x + 1, cells_y + 1), masked=True)
    valid = ~np.ma.getmaskarray(pixels) & np.isfinite(pixels.data)
    indices, vertices = {}, []
    affine = raster.transform
    for y in range(cells_y + 1):
        for x in range(cells_x + 1):
            if valid[y, x]:
                px, py = col + x + .5, row + y + .5
                indices[y, x] = len(vertices)
                vertices.append([affine.a * px + affine.b * py + affine.c,
                                 affine.d * px + affine.e * py + affine.f, float(pixels.data[y, x])])
    if vertices:
        lon, lat = transform(raster.crs, 'EPSG:4326', [v[0] for v in vertices], [v[1] for v in vertices])
        vertices = [[x, y, v[2]] for x, y, v in zip(lon, lat, vertices)]
    triangles = []
    for y in range(cells_y):
        for x in range(cells_x):
            if not valid[y:y + 2, x:x + 2].all():
                continue
            a, b, c, d = indices[y, x], indices[y, x + 1], indices[y + 1, x], indices[y + 1, x + 1]
            triangles.extend([[a, c, b], [b, c, d]])
    return {'vertices': vertices, 'triangles': triangles, 'valid_pixels_in_window': int(valid.sum())}


def build_chunked_surface(root: Path, source: Path, *, dataset_id: str, source_sha256: str,
                          vertical_datum: str, output_relative: str, chunk_cells: int = 256,
                          progress=None) -> dict:
    """Build/reuse immutable chunks; publish complete or partial immutable manifest.

    ``output_relative`` is a warehouse-relative output directory; source is read
    only. A corrupt/partial previous chunk is reported for review, never replaced.
    The callback, if supplied, receives (done,total); it must not modify source.
    Returned paths are warehouse-relative, never host paths.
    """
    if (not isinstance(dataset_id, str) or not dataset_id.strip() or len(dataset_id) > 100
            or not isinstance(source_sha256, str) or len(source_sha256) != 64
            or any(c not in '0123456789abcdef' for c in source_sha256)
            or vertical_datum != _DATUM or isinstance(chunk_cells, bool)
            or not isinstance(chunk_cells, int) or not 1 <= chunk_cells <= 512):
        raise ValueError('数据集、哈希、垂直基准或分块大小无效')
    # Validate both paths before any writes, including source symlink escapes.
    source = source.resolve(strict=True)
    if not source.is_relative_to(root.resolve(strict=True)) or not source.is_file():
        raise ValueError('源 DEM 必须位于本地仓库内')
    target = resolve_relative(root, output_relative + '/validate')
    product_dir = (root / 'data' / 'terrain' / 'products').resolve()
    if not target.is_relative_to(product_dir) or target == product_dir:
        raise ValueError('分块产品清单必须位于本地地形产品目录')
    if _hash_file(source) != source_sha256:
        raise ValueError('源 DEM 哈希不匹配')
    with rasterio.open(source) as raster:
        if raster.count != 1 or raster.crs is None or raster.width < 2 or raster.height < 2:
            raise ValueError('需要至少 2×2 且具有坐标系的单波段 DEM')
        total = math.ceil((raster.width - 1) / chunk_cells) * math.ceil((raster.height - 1) / chunk_cells)
        if total > 100_000:
            raise ValueError('分块数超过安全预算')
        base = {'dataset_id': dataset_id, 'source_sha256': source_sha256,
                'source_crs': str(raster.crs), 'horizontal_crs': 'EPSG:4326',
                'vertical_datum': vertical_datum, 'unit': 'm', 'nodata': _nodata(raster.nodata),
                'nodata_policy': 'any invalid corner suppresses cell', 'algorithm_version': _ALGORITHM,
                'transform': list(raster.transform)[:6], 'resolution': [abs(raster.res[0]), abs(raster.res[1])],
                'source_width': raster.width, 'source_height': raster.height, 'chunk_cells': chunk_cells}
        chunks, failed = [], []
        for row in range(0, raster.height - 1, chunk_cells):
            for col in range(0, raster.width - 1, chunk_cells):
                cy, cx = min(chunk_cells, raster.height - 1 - row), min(chunk_cells, raster.width - 1 - col)
                corners = [raster.transform @ (x + .5, y + .5) for x, y in
                           ((col, row), (col + cx, row), (col, row + cy), (col + cx, row + cy))]
                lon, lat = transform(raster.crs, 'EPSG:4326', [v[0] for v in corners], [v[1] for v in corners])
                recipe = {**base, 'cell_window': [row, col, cy, cx], 'pixel_window': [row, col, cy + 1, cx + 1],
                          'centre_corners_wgs84': [[x, y] for x, y in zip(lon, lat)]}
                key = hashlib.sha256(_bytes(recipe)).hexdigest()
                relative = f'data/terrain/chunk-cache/{key}.json'
                sidecar = relative + '.manifest.json'
                item = {'key': key, 'cell_window': recipe['cell_window'], 'pixel_window': recipe['pixel_window'],
                        'relative_path': relative}
                try:
                    path, meta = resolve_relative(root, relative), resolve_relative(root, sidecar)
                    if path.is_file() and meta.is_file():
                        if meta.stat().st_size > 100_000:
                            raise ValueError('分块清单过大')
                        checked = json.loads(meta.read_text(encoding='utf-8'))
                        if not isinstance(checked, dict):
                            raise ValueError('分块清单格式无效')
                        digest = _hash_file(path)
                        if (checked.get('recipe') != recipe or checked.get('sha256') != digest
                                or checked.get('size_bytes') != path.stat().st_size):
                            raise ValueError('分块清单或哈希不一致，需人工检查')
                        item.update(sha256=digest, status='ready', reused=True)
                    else:
                        grid = _window_grid(raster, row, col, cy, cx)
                        payload = _bytes({'format': 'hikinggis-dem-grid-chunk-v1', 'recipe': recipe, **grid})
                        digest = hashlib.sha256(payload).hexdigest()
                        if meta.exists():
                            if not meta.is_file() or meta.stat().st_size > 100_000:
                                raise ValueError('分块清单无效')
                            checked = json.loads(meta.read_text(encoding='utf-8'))
                            if not isinstance(checked, dict):
                                raise ValueError('分块清单格式无效')
                            if (checked.get('recipe') != recipe or checked.get('sha256') != digest
                                    or checked.get('size_bytes') != len(payload)):
                                raise ValueError('已有清单与重算分块不一致')
                        _publish_identical(root, relative, payload)
                        _publish_identical(root, sidecar, _bytes({'recipe': recipe, 'sha256': digest, 'size_bytes': len(payload)}))
                        item.update(sha256=digest, status='ready', reused=False)
                except (OSError, ValueError, TypeError, json.JSONDecodeError):
                    item.update(status='needs_review', reused=False)
                    failed.append(key)
                chunks.append(item)
                if progress:
                    progress(len(chunks), total)
        if _hash_file(source) != source_sha256:
            raise ValueError('构建期间源 DEM 已变化；保留产物供检查，不发布完整清单')
    manifest = {'format': 'hikinggis-dem-grid-chunk-manifest-v1', **base,
                'status': 'partial' if failed else 'complete', 'total_chunks': total,
                'failed_chunks': failed, 'chunks': chunks}
    payload = _bytes(manifest)
    manifest_hash = hashlib.sha256(payload).hexdigest()
    relative_manifest = f'{output_relative}/manifest-{manifest_hash}.json'
    _publish_identical(root, relative_manifest, payload)
    return {'status': manifest['status'], 'manifest_relative_path': relative_manifest,
            'manifest_sha256': manifest_hash, 'total_chunks': total, 'failed_chunks': failed,
            'reused_chunks': sum(item['reused'] for item in chunks), 'chunks': chunks}
