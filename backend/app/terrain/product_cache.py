"""Persistent, fail-closed index of already registered local terrain products.

This module only indexes existing artifacts; it does not generate, modify, or
delete terrain products or source datasets.  Callers supply a complete recipe
fingerprint covering every material processing input and licensing constraint.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

from app.catalog.files import publish_bytes, resolve_relative

_SHA = re.compile(r'^[0-9a-f]{64}$')
_ID = re.compile(r'^[A-Za-z0-9_-]{1,128}$')


def _hash_file(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _validate_recipe(recipe: dict) -> dict:
    """Require explicit versions and a complete, precomputed tile recipe hash."""
    fields = {'dataset_id', 'source_sha256', 'source_version', 'vertical_datum',
              'horizontal_crs', 'provider_version', 'product_version', 'format',
              'tile_scheme', 'algorithm_version', 'recipe_sha256'}
    if not isinstance(recipe, dict) or set(recipe) != fields:
        raise ValueError('缓存复用需要完整的数据源、基准和处理配方')
    if not all(isinstance(value, str) and value.strip() for value in recipe.values()):
        raise ValueError('缓存复用的版本或基准缺失')
    if not _ID.fullmatch(recipe['dataset_id']) or not _SHA.fullmatch(recipe['source_sha256']) or not _SHA.fullmatch(recipe['recipe_sha256']):
        raise ValueError('缓存复用的数据源或哈希无效')
    if recipe['tile_scheme'] not in ('tms', 'xyz', 'whole_mesh'):
        raise ValueError('产品方案必须是 tms、xyz 或 whole_mesh')
    return dict(recipe)


def _recipe_hash(recipe: dict) -> str:
    return hashlib.sha256(json.dumps(recipe, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('utf-8')).hexdigest()


def _publish_index(root: Path, relative: str, payload: bytes) -> None:
    """Retry an identical index safely after an interrupted two-index write."""
    try:
        publish_bytes(root, relative, payload)
    except FileExistsError:
        path = resolve_relative(root, relative)
        if not path.is_file() or path.read_bytes() != payload:
            raise ValueError('已有缓存索引内容不一致，拒绝覆盖') from None


def _product_record(conn: sqlite3.Connection, product_id: str):
    return conn.execute('''SELECT p.status,p.format,p.vertical_datum,p.relative_path,
        p.sha256,p.product_version,p.horizontal_crs,d.dataset_id,d.sha256,s.version
        FROM terrain_products p JOIN dem_datasets d ON d.dataset_id=p.dataset_id
        JOIN data_sources s ON s.source_id=d.source_id WHERE p.product_id=?''', (product_id,)).fetchone()


def _matches_product(conn: sqlite3.Connection, root: Path, product_id: str, recipe: dict) -> bool:
    record = _product_record(conn, product_id)
    if not record:
        return False
    status, fmt, datum, relative, digest, version, crs, dataset_id, source_hash, source_version = record
    if (status != 'ready' or fmt != recipe['format'] or datum != recipe['vertical_datum']
            or version != recipe['product_version'] or crs != recipe['horizontal_crs']
            or dataset_id != recipe['dataset_id'] or source_hash != recipe['source_sha256']
            or source_version != recipe['source_version'] or not isinstance(relative, str)
            or not isinstance(digest, str) or not _SHA.fullmatch(digest)):
        return False
    try:
        if fmt == 'hikinggis-dem-grid-v1':
            # Product reuse must also validate the input DEM and manifest, not
            # merely compare the output file with the catalogue's hash.
            from app.catalog.products import verify_product
            return verify_product(conn, root, product_id)['sha256'] == digest
        path = resolve_relative(root, relative)
        return path.is_file() and _hash_file(path) == digest
    except (OSError, ValueError, KeyError):
        return False


def register_cache_entry(conn: sqlite3.Connection, root: Path, cache_key: str,
                         product_id: str, recipe: dict, *, index_root: Path | None = None) -> None:
    """Index an immutable, verified DB product without storing GPX coordinates.

    ``cache_key`` should come from terrain_cache_key. ``recipe_sha256`` must
    cover AOI, NoData, geoid grid, processing, neighbors and transition rules;
    unknown/incomplete recipes must never be supplied for cross-route reuse.
    """
    if not isinstance(cache_key, str) or not _SHA.fullmatch(cache_key) or not isinstance(product_id, str) or not _ID.fullmatch(product_id):
        raise ValueError('缓存键或产品标识无效')
    recipe = _validate_recipe(recipe)
    if not _matches_product(conn, root, product_id, recipe):
        raise ValueError('产品不存在、元数据不一致或文件哈希校验失败')
    payload = json.dumps({'schema': 1, 'cache_key': cache_key, 'product_id': product_id, 'recipe': recipe},
                         ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode('utf-8')
    index_root = root if index_root is None else index_root
    _publish_index(index_root, f'cache/product-index/{cache_key}/{product_id}.json', payload)
    if recipe['tile_scheme'] != 'whole_mesh':
        _publish_index(index_root, f'cache/tile-index/{_recipe_hash(recipe)}/{product_id}-{cache_key}.json', payload)


def _entries(root: Path, folder_relative: str):
    folder = resolve_relative(root, folder_relative)
    if not folder.is_dir():
        return
    for path in sorted(folder.glob('*.json')):
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
                continue
            entry = json.loads(path.read_text(encoding='utf-8'))
            if (not isinstance(entry, dict) or entry.get('schema') != 1
                    or not isinstance(entry.get('cache_key'), str)
                    or not _SHA.fullmatch(entry['cache_key'])
                    or not isinstance(entry.get('product_id'), str)
                    or not _ID.fullmatch(entry['product_id'])):
                continue
            _validate_recipe(entry.get('recipe'))
            yield entry
        except (OSError, ValueError, TypeError):
            continue


def lookup_product(conn: sqlite3.Connection, root: Path, cache_key: str, recipe: dict,
                   *, index_root: Path | None = None) -> str | None:
    """Return a verified registered product ID or None; never delete on miss."""
    if not isinstance(cache_key, str) or not _SHA.fullmatch(cache_key):
        raise ValueError('缓存键无效')
    recipe = _validate_recipe(recipe)
    index_root = root if index_root is None else index_root
    for entry in _entries(index_root, f'cache/product-index/{cache_key}'):
        if entry['cache_key'] == cache_key and entry['recipe'] == recipe and _matches_product(conn, root, entry['product_id'], recipe):
            return entry['product_id']
    return None


def registered_grid_recipe(conn: sqlite3.Connection, root: Path, product_id: str,
                           *, parameters: dict) -> dict:
    """Describe a verified whole-DEM grid, including all request parameters.

    The current grid covers the full source DEM rather than individual tiles;
    AOI remains in the route cache key and no cross-route tile reuse is claimed.
    No route coordinates or paths are persisted in the recipe.
    """
    if not isinstance(parameters, dict) or not parameters:
        raise ValueError('产品请求参数不能为空')
    record = _product_record(conn, product_id)
    if not record:
        raise ValueError('产品不存在')
    status, fmt, datum, relative, digest, version, crs, dataset_id, source_hash, source_version = record
    if status != 'ready' or fmt != 'hikinggis-dem-grid-v1' or not source_version:
        raise ValueError('产品状态、格式或来源版本不适合复用')
    from app.catalog.products import verify_product
    try:
        verified = verify_product(conn, root, product_id)
        manifest = json.loads(resolve_relative(root, relative + '.manifest.json').read_text(encoding='utf-8'))
        resolution = conn.execute('SELECT resolution_m FROM terrain_products WHERE product_id=?', (product_id,)).fetchone()[0]
        if (not isinstance(manifest.get('generator_version'), str) or not manifest['generator_version']
                or any(key not in manifest for key in ('nodata', 'valid_pixels', 'stride_pixels', 'sampling'))
                or not isinstance(resolution, (int, float)) or resolution <= 0):
            raise ValueError('产品生成器版本缺失')
        recipe_inputs = {'grid_sha256': digest, 'parameters': parameters, 'nodata': manifest.get('nodata'),
                         'valid_pixels': manifest.get('valid_pixels'), 'stride_pixels': manifest.get('stride_pixels'),
                         'sampling': manifest.get('sampling'), 'size_bytes': verified['size_bytes'],
                         'resolution_m': resolution}
        normalized = json.dumps(recipe_inputs, ensure_ascii=True, sort_keys=True,
                                separators=(',', ':'), allow_nan=False).encode('utf-8')
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError('产品校验失败或配方不可序列化') from exc
    return _validate_recipe({'dataset_id': dataset_id, 'source_sha256': source_hash,
                             'source_version': source_version, 'vertical_datum': datum,
                             'horizontal_crs': crs, 'provider_version': 'local-only',
                             'product_version': version, 'format': fmt, 'tile_scheme': 'whole_mesh',
                             'algorithm_version': manifest['generator_version'],
                             'recipe_sha256': hashlib.sha256(normalized).hexdigest()})


def grid_route_cache_key(segments, recipe: dict) -> str:
    """Include route geometry and the complete, verified grid recipe in a key."""
    from app.terrain.cache import terrain_cache_key
    recipe = _validate_recipe(recipe)
    if recipe['tile_scheme'] != 'whole_mesh':
        raise ValueError('此键仅适用于完整 DEM 网格')
    return terrain_cache_key(segments=segments, source_sha256=recipe['source_sha256'],
                             geoid_sha256=None, vertical_datum=recipe['vertical_datum'],
                             config={'whole_mesh_recipe': recipe}, algorithm_version=recipe['algorithm_version'],
                             provider_version=recipe['provider_version'])


def reuse_registered_grid(conn: sqlite3.Connection, root: Path, index_root: Path,
                          cache_key: str, product_id: str, *, parameters: dict) -> dict:
    """Read or safely create a persistent route-to-existing-grid index.

    A newly indexed product is reuse of a pre-existing product, but *not* a
    cache hit. Verification occurs on both paths; no files are regenerated.
    """
    recipe = registered_grid_recipe(conn, root, product_id, parameters=parameters)
    hit = lookup_product(conn, root, cache_key, recipe, index_root=index_root)
    if hit is not None:
        if hit != product_id:
            raise ValueError('缓存索引与请求产品不一致')
        return {'product_id': hit, 'cache_hit': True, 'recipe': recipe}
    register_cache_entry(conn, root, cache_key, product_id, recipe, index_root=index_root)
    return {'product_id': product_id, 'cache_hit': False, 'recipe': recipe}


def lookup_tile(conn: sqlite3.Connection, root: Path, cache_key: str, recipe: dict,
                z: int, x: int, y: int) -> str | None:
    """Return a checked local tile path only when its entire recipe agrees."""
    if any(isinstance(n, bool) or not isinstance(n, int) or n < 0 for n in (z, x, y)):
        raise ValueError('瓦片索引无效')
    product_id = lookup_product(conn, root, cache_key, recipe)
    if product_id is None:
        return None
    row = conn.execute('''SELECT relative_path,sha256,status FROM terrain_tiles
        WHERE product_id=? AND scheme=? AND z=? AND x=? AND y=?''',
        (product_id, recipe['tile_scheme'], z, x, y)).fetchone()
    if not row:
        return None
    relative, digest, status = row
    if status != 'ready' or not isinstance(relative, str) or not isinstance(digest, str) or not _SHA.fullmatch(digest):
        return None
    try:
        path = resolve_relative(root, relative)
        return relative if path.is_file() and _hash_file(path) == digest else None
    except (OSError, ValueError):
        return None


def lookup_shared_tile(conn: sqlite3.Connection, root: Path, recipe: dict,
                       z: int, x: int, y: int) -> str | None:
    """Reuse across routes only for the same complete, verifiable tile recipe.

    Caller must include all AOI-sensitive and neighboring data in recipe_sha256;
    if identical tile output cannot be guaranteed, it must not ask for reuse.
    """
    if any(isinstance(n, bool) or not isinstance(n, int) or n < 0 for n in (z, x, y)):
        raise ValueError('瓦片索引无效')
    recipe = _validate_recipe(recipe)
    for entry in _entries(root, f'cache/tile-index/{_recipe_hash(recipe)}'):
        if entry['recipe'] != recipe:
            continue
        found = lookup_tile(conn, root, entry['cache_key'], recipe, z, x, y)
        if found is not None:
            return found
    return None


def _index_root(root: Path, index_root: Path | None) -> Path:
    """Restrict maintenance to the two index locations used by the app."""
    base = root.resolve(strict=True)
    candidate = (root if index_root is None else index_root).resolve(strict=True)
    if not candidate.is_relative_to(base) or candidate not in (base, (base / 'data' / 'terrain').resolve()):
        raise ValueError('缓存目录不在允许的位置')
    return candidate


def _json_mentions(value, target: str) -> bool:
    if isinstance(value, str):
        return value == target
    if isinstance(value, list):
        return any(_json_mentions(item, target) for item in value)
    if isinstance(value, dict):
        return any(_json_mentions(item, target) for item in value.values())
    return False


def _reference_status(conn: sqlite3.Connection, product_id: str, relative_path: str) -> str:
    """Fail closed even for orphan references or unparseable job parameters."""
    queries = (
        ('SELECT 1 FROM terrain_products WHERE product_id=? LIMIT 1', (product_id,)),
        ('SELECT 1 FROM terrain_tiles WHERE product_id=? LIMIT 1', (product_id,)),
        ('SELECT 1 FROM route_terrain_links WHERE product_id=? LIMIT 1', (product_id,)),
        ('SELECT 1 FROM artifact_dependencies WHERE parent_product_id=? OR child_product_id=? LIMIT 1',
         (product_id, product_id)),
        ('SELECT 1 FROM processing_jobs WHERE output_product_id=? LIMIT 1', (product_id,)),
        ("SELECT 1 FROM dem_datasets WHERE replace(relative_path, char(92), '/') = ? COLLATE NOCASE LIMIT 1", (relative_path,)),
        ("SELECT 1 FROM terrain_products WHERE replace(relative_path, char(92), '/') = ? COLLATE NOCASE LIMIT 1", (relative_path,)),
        ("SELECT 1 FROM terrain_tiles WHERE replace(relative_path, char(92), '/') = ? COLLATE NOCASE LIMIT 1", (relative_path,)),
        ("SELECT 1 FROM tin_models WHERE replace(relative_path, char(92), '/') = ? COLLATE NOCASE LIMIT 1", (relative_path,)),
    )
    if any(conn.execute(sql, args).fetchone() for sql, args in queries):
        return 'referenced'
    for (encoded,) in conn.execute('SELECT parameters_json FROM processing_jobs'):
        try:
            content = json.loads(encoded)
            if _json_mentions(content, product_id) or _json_mentions(content, relative_path):
                return 'referenced'
        except (json.JSONDecodeError, TypeError, RecursionError):
            return 'needs_review'
    return 'unreferenced'


def inspect_cache_indexes(conn: sqlite3.Connection, root: Path, *, index_root: Path | None = None) -> dict:
    """List canonical index files and conservative reference classifications.

    Malformed files and symlinks are never considered eligible for cleanup.
    Returned ``index_id`` is relative to the approved index root and contains
    no route geometry. Files outside the two exact index trees are not scanned.
    """
    index_root = _index_root(root, index_root)
    entries = []
    for kind in ('product-index', 'tile-index'):
        folder = index_root / 'cache' / kind
        if folder.is_symlink() or folder.parent.is_symlink():
            raise ValueError('缓存索引目录为符号链接，拒绝操作')
        if not folder.exists():
            continue
        if not folder.is_dir():
            raise ValueError('缓存索引目录无效')
        for group in sorted(folder.iterdir()):
            if group.is_symlink() or not group.is_dir():
                entries.append({'index_id': group.relative_to(index_root).as_posix(), 'status': 'needs_review', 'sha256': None})
                continue
            for item in sorted(group.iterdir()):
                relative = item.relative_to(index_root).as_posix()
                result = {'index_id': relative, 'status': 'needs_review', 'sha256': None}
                try:
                    if item.is_symlink() or not item.is_file() or item.stat().st_size > 16384:
                        entries.append(result)
                        continue
                    raw = item.read_bytes()
                    result['sha256'] = hashlib.sha256(raw).hexdigest()
                    data = json.loads(raw)
                    if (not isinstance(data, dict) or data.get('schema') != 1
                            or not isinstance(data.get('cache_key'), str) or not _SHA.fullmatch(data['cache_key'])
                            or not isinstance(data.get('product_id'), str) or not _ID.fullmatch(data['product_id'])):
                        raise ValueError('缓存索引内容无效')
                    recipe = _validate_recipe(data.get('recipe'))
                    if kind == 'product-index':
                        valid_path = group.name == data['cache_key'] and item.name == data['product_id'] + '.json'
                    else:
                        valid_path = (recipe['tile_scheme'] != 'whole_mesh' and group.name == _recipe_hash(recipe)
                                      and item.name == data['product_id'] + '-' + data['cache_key'] + '.json')
                    if not valid_path:
                        raise ValueError('缓存索引路径与内容不一致')
                    actual_relative = item.relative_to(root.resolve(strict=True)).as_posix()
                    result['status'] = _reference_status(conn, data['product_id'], actual_relative)
                except (OSError, ValueError, TypeError, UnicodeDecodeError, RecursionError):
                    pass
                entries.append(result)
    return {'counts': {status: sum(item['status'] == status for item in entries)
                       for status in ('referenced', 'unreferenced', 'needs_review')}, 'indexes': entries}


def cleanup_unreferenced_indexes(conn: sqlite3.Connection, root: Path, selections: list[dict], *,
                                 confirmed: bool, index_root: Path | None = None) -> dict:
    """Delete only explicitly selected, unchanged, unreferenced cache indexes.

    A durable audit intent is written before deleting anything; a write lock is
    held while rechecking catalogue references and unlinking. Filesystem and
    SQLite cannot commit atomically, so a failed final audit requires review.
    Source rasters, products, tiles and malformed indexes are never touched.
    """
    if confirmed is not True or not isinstance(selections, list) or not 1 <= len(selections) <= 1000:
        raise ValueError('清理需明确确认并选择 1 至 1000 个索引')
    if conn.in_transaction:
        raise ValueError('清理必须在独立事务中执行')
    chosen = {}
    for item in selections:
        if (not isinstance(item, dict) or set(item) != {'index_id', 'sha256'}
                or not isinstance(item['index_id'], str) or not isinstance(item['sha256'], str)
                or not _SHA.fullmatch(item['sha256']) or item['index_id'] in chosen):
            raise ValueError('索引选择或哈希无效')
        chosen[item['index_id']] = item['sha256']
    base = _index_root(root, index_root)
    # No side effects if the initial selection is invalid.
    def check():
        entries = {item['index_id']: item for item in inspect_cache_indexes(conn, root, index_root=base)['indexes']}
        for relative, digest in chosen.items():
            entry = entries.get(relative)
            if not entry or entry['status'] != 'unreferenced' or entry['sha256'] != digest:
                raise ValueError('索引已变化、仍被引用或无法确认安全，请重新检查')
        return entries
    check()
    audit_id = hashlib.sha256(json.dumps(chosen, sort_keys=True).encode('utf-8')).hexdigest()
    with conn:
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES('cleanup_intent','cache_index',?)", (audit_id,))
    removed, failed = [], []
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        check()
        for relative, digest in chosen.items():
            path = base / relative
            try:
                if (path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink()
                        or path.parent.parent.parent.is_symlink() or not path.is_file() or _hash_file(path) != digest):
                    raise ValueError('索引已变化')
                path.unlink()
                removed.append(relative)
            except (OSError, ValueError):
                failed.append(relative)
        action = 'cleanup_partial' if failed else 'cleanup_complete'
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES(?,'cache_index',?)", (action, audit_id))
    return {'removed': len(removed), 'index_ids': removed, 'failed_index_ids': failed, 'audit_id': audit_id}
