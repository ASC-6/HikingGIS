"""Persistent, audited metadata for already-existing local products and jobs.

No source or derived artifact is changed by these operations. Product
registration requires a verified, immutable mesh and a matching DEM record.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
from pathlib import Path

from .files import resolve_relative

_ID = re.compile(r'^[A-Za-z0-9_.-]{1,100}$')
_HASH = re.compile(r'^[0-9a-f]{64}$')
_MAX_MESH_BYTES = 64 * 1024 * 1024
_DATUM = 'WGS84 ellipsoidal height, metres'


def _id(value: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError('标识只能包含字母、数字、点、下划线和连字符')
    return value


def _local_product(root: Path, relative: str) -> Path:
    path = resolve_relative(root, relative)
    allowed = (root / 'data' / 'terrain').resolve()
    if not path.is_relative_to(allowed) or path == allowed or path.suffix.lower() != '.json':
        raise ValueError('地形产品必须位于本地地形目录')
    if not path.is_file() or path.stat().st_size > _MAX_MESH_BYTES:
        raise ValueError('地形产品不存在或超过大小限制')
    return path


def inspect_mesh(root: Path, relative: str, source_sha256: str) -> dict:
    """Verify a v1 DEM grid and its adjacent PoC manifest before registration."""
    path = _local_product(root, relative)
    manifest_path = resolve_relative(root, relative + '.manifest.json')
    if not manifest_path.is_file() or manifest_path.stat().st_size > 1_000_000:
        raise ValueError('产品清单缺失或过大')
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        mesh = json.loads(data)
        if not isinstance(mesh, dict) or not isinstance(manifest, dict):
            raise ValueError('地形产品格式无效')
        if (manifest.get('artifact') != path.name or manifest.get('sha256') != digest
                or manifest.get('size_bytes') != len(data)
                or manifest.get('source_sha256') != source_sha256
                or mesh.get('source_sha256') != source_sha256
                or mesh.get('format') != 'hikinggis-dem-grid-v1'
                or mesh.get('horizontal_crs') != 'EPSG:4326'
                or mesh.get('vertical_datum') != _DATUM
                or mesh.get('stride_pixels') != 1
                or manifest.get('format') != mesh['format']
                or manifest.get('horizontal_crs') != mesh['horizontal_crs']
                or manifest.get('vertical_datum') != mesh['vertical_datum']
                or manifest.get('stride_pixels') != mesh['stride_pixels']):
            raise ValueError('产品、清单与来源数据不一致')
        vertices, triangles = mesh.get('vertices'), mesh.get('triangles')
        if (not isinstance(vertices, list) or not 3 <= len(vertices) <= 2_000_000
                or not isinstance(triangles, list) or not 1 <= len(triangles) <= 4_000_000
                or manifest.get('vertices') != len(vertices)
                or manifest.get('triangles') != len(triangles)):
            raise ValueError('网格顶点或三角形数量无效')
        for vertex in vertices:
            if (not isinstance(vertex, list) or len(vertex) != 3
                    or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in vertex)
                    or not -180 <= vertex[0] <= 180 or not -90 <= vertex[1] <= 90):
                raise ValueError('网格顶点无效')
        for triangle in triangles:
            if (not isinstance(triangle, list) or len(triangle) != 3
                    or any(isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(vertices) for i in triangle)
                    or len(set(triangle)) != 3):
                raise ValueError('网格三角形索引无效')
    except (OSError, json.JSONDecodeError, UnicodeDecodeError, TypeError, KeyError) as exc:
        raise ValueError('产品或清单读取失败') from exc
    return {'sha256': digest, 'format': mesh['format'], 'horizontal_crs': mesh['horizontal_crs'],
            'vertical_datum': mesh['vertical_datum'], 'stride_pixels': mesh['stride_pixels'],
            'vertex_count': len(vertices), 'triangle_count': len(triangles), 'size_bytes': len(data)}


def _verify_source(root: Path, relative: str, digest: str) -> None:
    source = resolve_relative(root, relative)
    if not source.is_file():
        raise ValueError('源 DEM 文件缺失')
    with source.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
            raise ValueError('源 DEM 哈希不匹配')


def register_mesh(conn: sqlite3.Connection, root: Path, *, product_id: str, dataset_id: str,
                  relative_path: str, product_version: str, _audit_action: str = 'register') -> dict:
    _id(product_id)
    _id(product_version)
    if _audit_action not in ('register', 'recover'):
        raise ValueError('登记操作无效')
    row = conn.execute('SELECT sha256,vertical_datum,resolution_m,relative_path FROM dem_datasets WHERE dataset_id=?',
                       (dataset_id,)).fetchone()
    if not row or not _HASH.fullmatch(row[0]) or row[1] != _DATUM:
        raise ValueError('数据集不存在或垂直基准不匹配')
    _verify_source(root, row[3], row[0])
    info = inspect_mesh(root, relative_path, row[0])
    with conn:
        # Reserve the write lock before looking for a duplicate so concurrent
        # registrations cannot both accept the same orphan file.
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute('''SELECT 1 FROM terrain_products WHERE relative_path=?
                           OR (dataset_id=? AND sha256=?)''',
                        (relative_path, dataset_id, info['sha256'])).fetchone():
            raise ValueError('产品路径或内容已登记')
        conn.execute('''INSERT INTO terrain_products(product_id,dataset_id,status,format,vertical_datum,
            relative_path,sha256,resolution_m,horizontal_crs,product_version) VALUES(?,?,?,?,?,?,?,?,?,?)''',
            (product_id, dataset_id, 'ready', info['format'], info['vertical_datum'], relative_path,
             info['sha256'], row[2], info['horizontal_crs'], product_version))
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES(?,'terrain',?)", (_audit_action, product_id))
    return get_product(conn, product_id)


def register_chunked(conn: sqlite3.Connection, root: Path, *, product_id: str, dataset_id: str,
                     relative_path: str, sha256: str, product_version: str) -> dict:
    """Register an immutable, independently verified complete or partial manifest."""
    import rasterio
    from app.terrain.chunked_surface import _nodata, inspect_chunked_surface
    _id(product_id)
    _id(product_version)
    row = conn.execute('SELECT sha256,vertical_datum,resolution_m,relative_path FROM dem_datasets WHERE dataset_id=?',
                       (dataset_id,)).fetchone()
    if not row or not _HASH.fullmatch(row[0]) or row[1] != _DATUM or not _HASH.fullmatch(sha256):
        raise ValueError('数据集不存在或垂直基准不匹配')
    _verify_source(root, row[3], row[0])
    checked = inspect_chunked_surface(root, relative_path, sha256, row[0], require_complete=False)
    manifest = checked['manifest']
    if manifest.get('dataset_id') != dataset_id:
        raise ValueError('分块产品与数据集不一致')
    with rasterio.open(resolve_relative(root, row[3])) as raster:
        if (manifest.get('source_width') != raster.width or manifest.get('source_height') != raster.height
                or manifest.get('source_crs') != str(raster.crs) or manifest.get('transform') != list(raster.transform)[:6]
                or manifest.get('resolution') != [abs(raster.res[0]), abs(raster.res[1])]
                or manifest.get('nodata') != _nodata(raster.nodata) or manifest.get('unit') != 'm'):
            raise ValueError('分块清单与源 DEM 空间参考不一致')
    _verify_source(root, row[3], row[0])
    status = 'ready' if checked['status'] == 'complete' else 'incomplete'
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute('SELECT 1 FROM terrain_products WHERE product_id=? OR relative_path=?',
                        (product_id, relative_path)).fetchone():
            raise ValueError('分块产品或路径已登记')
        conn.execute('''INSERT INTO terrain_products(product_id,dataset_id,status,format,vertical_datum,
            relative_path,sha256,resolution_m,horizontal_crs,product_version) VALUES(?,?,?,?,?,?,?,?,?,?)''',
            (product_id, dataset_id, status, 'hikinggis-dem-grid-chunk-v1', _DATUM, relative_path,
             sha256, row[2], 'EPSG:4326', product_version))
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES('register','terrain',?)", (product_id,))
    return get_product(conn, product_id)


def recover_mesh(conn: sqlite3.Connection, root: Path, *, product_id: str, dataset_id: str,
                 relative_path: str, product_version: str, confirmed: bool) -> dict:
    """Explicitly register an orphan mesh; never alter its source, file or manifest."""
    if confirmed is not True:
        raise ValueError('恢复登记前须明确确认')
    return register_mesh(conn, root, product_id=product_id, dataset_id=dataset_id,
                         relative_path=relative_path, product_version=product_version,
                         _audit_action='recover')


def list_products(conn: sqlite3.Connection) -> list[dict]:
    keys = ('product_id', 'dataset_id', 'status', 'format', 'vertical_datum', 'sha256',
            'resolution_m', 'horizontal_crs', 'product_version')
    return [dict(zip(keys, row)) for row in conn.execute('''SELECT product_id,dataset_id,status,format,
        vertical_datum,sha256,resolution_m,horizontal_crs,product_version FROM terrain_products ORDER BY product_id''')]


def get_product(conn: sqlite3.Connection, product_id: str) -> dict | None:
    return next((product for product in list_products(conn) if product['product_id'] == product_id), None)


def verify_product(conn: sqlite3.Connection, root: Path, product_id: str) -> dict:
    row = conn.execute('''SELECT p.relative_path,p.sha256,d.sha256,d.relative_path,d.vertical_datum,p.status,p.format
        FROM terrain_products p JOIN dem_datasets d ON d.dataset_id=p.dataset_id WHERE p.product_id=?''',
        (product_id,)).fetchone()
    if not row:
        raise KeyError('地形产品不存在')
    if row[4] != _DATUM or row[5] != 'ready':
        raise ValueError('产品状态或高程基准无效')
    _verify_source(root, row[3], row[2])
    if row[6] == 'hikinggis-dem-grid-chunk-v1':
        from app.terrain.chunked_surface import inspect_chunked_surface
        checked = inspect_chunked_surface(root, row[0], row[1], row[2])
        return {'sha256': checked['sha256'], 'format': row[6], 'horizontal_crs': 'EPSG:4326',
                'vertical_datum': _DATUM, 'total_chunks': checked['total_chunks'], 'ready_chunks': checked['ready_chunks']}
    result = inspect_mesh(root, row[0], row[2])
    if result['sha256'] != row[1]:
        raise ValueError('产品与目录记录哈希不一致')
    return result


def read_chunked_manifest(conn: sqlite3.Connection, root: Path, product_id: str) -> dict:
    """Return a complete verified manifest; no absolute paths are exposed."""
    checked = verify_product(conn, root, product_id)
    if checked.get('format') != 'hikinggis-dem-grid-chunk-v1':
        raise ValueError('产品不是分块地形')
    row = conn.execute('SELECT relative_path,sha256 FROM terrain_products WHERE product_id=?', (product_id,)).fetchone()
    data = resolve_relative(root, row[0]).read_bytes()
    if hashlib.sha256(data).hexdigest() != row[1]:
        raise ValueError('分块清单在读取期间发生变化')
    try:
        manifest = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError('分块清单不可读取') from exc
    return {'product_id': product_id, 'manifest_sha256': row[1], 'manifest': manifest}


def read_chunked_tile(conn: sqlite3.Connection, root: Path, product_id: str, chunk_key: str) -> dict:
    """Read exactly one referenced chunk after validating the complete product."""
    if not isinstance(chunk_key, str) or not _HASH.fullmatch(chunk_key):
        raise ValueError('分块标识无效')
    manifest = read_chunked_manifest(conn, root, product_id)['manifest']
    tile = next((item for item in manifest['chunks'] if item['key'] == chunk_key and item['status'] == 'ready'), None)
    if tile is None:
        raise KeyError('分块不存在')
    data = resolve_relative(root, tile['relative_path']).read_bytes()
    if hashlib.sha256(data).hexdigest() != tile['sha256']:
        raise ValueError('分块在读取期间发生变化')
    try:
        return {'product_id': product_id, 'chunk_key': chunk_key, 'sha256': tile['sha256'], 'chunk': json.loads(data)}
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError('分块内容不可读取') from exc


def list_tins(conn: sqlite3.Connection) -> list[dict]:
    keys = ('tin_id', 'dataset_id', 'vertex_count', 'triangle_count', 'vertical_datum',
            'sha256', 'sampling_interval', 'horizontal_crs')
    return [dict(zip(keys, row)) for row in conn.execute('''SELECT tin_id,dataset_id,vertex_count,
        triangle_count,vertical_datum,sha256,sampling_interval,horizontal_crs FROM tin_models ORDER BY tin_id''')]


def get_tin(conn: sqlite3.Connection, tin_id: str) -> dict | None:
    return next((tin for tin in list_tins(conn) if tin['tin_id'] == tin_id), None)


def inspect_tin(root: Path, relative: str, source_sha256: str) -> dict:
    path = resolve_relative(root, relative)
    allowed = [(root / 'data' / 'dem').resolve(), (root / 'data' / 'terrain').resolve()]
    if not any(path.is_relative_to(directory) and path != directory for directory in allowed) or path.suffix != '.json':
        raise ValueError('TIN 必须位于本地 DEM 或地形目录')
    metadata_path = path.with_suffix('.metadata.json')
    if not path.is_file() or path.stat().st_size > _MAX_MESH_BYTES or not metadata_path.is_file() or metadata_path.stat().st_size > 1_000_000:
        raise ValueError('TIN 数据或元数据缺失或过大')
    try:
        metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        tin = json.loads(raw)
        vertices, triangles = tin['vertices_lon_lat_ellipsoidal_m'], tin['triangles']
        if (tin.get('format') != 'hikinggis-tin-v1' or metadata.get('input_sha256') != source_sha256
                or metadata.get('output_sha256') != digest or metadata.get('vertical_datum') != _DATUM
                or metadata.get('source_crs') != 'EPSG:4326' or not isinstance(vertices, list)
                or not isinstance(triangles, list) or not 3 <= len(vertices) <= 2_000_000
                or not 1 <= len(triangles) <= 4_000_000
                or metadata.get('vertex_count') != len(vertices) or metadata.get('triangle_count') != len(triangles)
                or not isinstance(metadata.get('sampling_interval'), str)):
            raise ValueError('TIN 元数据、来源或计数不一致')
        for vertex in vertices:
            if (not isinstance(vertex, list) or len(vertex) != 3
                    or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in vertex)
                    or not -180 <= vertex[0] <= 180 or not -90 <= vertex[1] <= 90):
                raise ValueError('TIN 顶点无效')
        for triangle in triangles:
            if (not isinstance(triangle, list) or len(triangle) != 3
                    or any(isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(vertices) for i in triangle)
                    or len(set(triangle)) != 3):
                raise ValueError('TIN 三角形索引无效')
    except (OSError, json.JSONDecodeError, UnicodeDecodeError, TypeError, KeyError, AttributeError) as exc:
        raise ValueError('TIN 数据或元数据读取失败') from exc
    return {'sha256': digest, 'vertex_count': len(vertices), 'triangle_count': len(triangles),
            'vertical_datum': _DATUM, 'horizontal_crs': 'EPSG:4326',
            'sampling_interval': metadata['sampling_interval']}


def register_tin(conn: sqlite3.Connection, root: Path, *, tin_id: str, dataset_id: str, relative_path: str) -> dict:
    _id(tin_id)
    row = conn.execute('SELECT sha256,vertical_datum,relative_path FROM dem_datasets WHERE dataset_id=?',
                       (dataset_id,)).fetchone()
    if not row or not _HASH.fullmatch(row[0]) or row[1] != _DATUM:
        raise ValueError('数据集不存在或垂直基准不匹配')
    _verify_source(root, row[2], row[0])
    info = inspect_tin(root, relative_path, row[0])
    with conn:
        if conn.execute('SELECT 1 FROM tin_models WHERE dataset_id=? AND sha256=?',
                        (dataset_id, info['sha256'])).fetchone():
            raise ValueError('该数据集已登记相同 TIN')
        conn.execute('''INSERT INTO tin_models(tin_id,dataset_id,vertex_count,triangle_count,vertical_datum,
            relative_path,sha256,sampling_interval,horizontal_crs) VALUES(?,?,?,?,?,?,?,?,?)''',
            (tin_id, dataset_id, info['vertex_count'], info['triangle_count'], info['vertical_datum'],
             relative_path, info['sha256'], info['sampling_interval'], info['horizontal_crs']))
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES('register','tin',?)", (tin_id,))
    return get_tin(conn, tin_id)


def product_dependencies(conn: sqlite3.Connection, product_id: str) -> dict:
    if get_product(conn, product_id) is None:
        raise ValueError('产品不存在')
    return {'routes': conn.execute('SELECT count(*) FROM route_terrain_links WHERE product_id=?', (product_id,)).fetchone()[0],
            'children': conn.execute('SELECT count(*) FROM artifact_dependencies WHERE parent_product_id=?', (product_id,)).fetchone()[0],
            'jobs': conn.execute('SELECT count(*) FROM processing_jobs WHERE output_product_id=?', (product_id,)).fetchone()[0]}


def remove_product(conn: sqlite3.Connection, product_id: str, *, confirmed: bool) -> None:
    if confirmed is not True:
        raise ValueError('移除登记前须明确确认')
    with conn:
        if any(product_dependencies(conn, product_id).values()):
            raise ValueError('产品仍被路线、产品或任务引用')
        conn.execute('DELETE FROM artifact_dependencies WHERE child_product_id=?', (product_id,))
        conn.execute('DELETE FROM terrain_tiles WHERE product_id=?', (product_id,))
        conn.execute('DELETE FROM terrain_products WHERE product_id=?', (product_id,))
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES('remove_registration','terrain',?)", (product_id,))


def create_job(conn: sqlite3.Connection, *, job_id: str, parameters: dict, route_id: str | None = None) -> dict:
    _id(job_id)
    encoded = json.dumps(parameters, ensure_ascii=False, allow_nan=False, sort_keys=True)
    if len(encoded) > 16000:
        raise ValueError('任务参数过长')
    with conn:
        conn.execute("INSERT INTO processing_jobs(job_id,route_id,status,parameters_json,progress) VALUES(?,?,'pending',?,0)",
                     (job_id, route_id, encoded))
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES('create','job',?)", (job_id,))
    return get_job(conn, job_id)


def list_jobs(conn: sqlite3.Connection) -> list[dict]:
    keys = ('job_id', 'route_id', 'status', 'parameters_json', 'progress', 'started_at',
            'finished_at', 'error_message', 'output_product_id', 'created_at')
    return [dict(zip(keys, row)) for row in conn.execute('''SELECT j.job_id,j.route_id,j.status,j.parameters_json,
        j.progress,j.started_at,j.finished_at,j.error_message,j.output_product_id,
        (SELECT min(a.occurred_at) FROM catalog_audit a WHERE a.object_type='job'
         AND a.object_id=j.job_id AND a.action='create')
        FROM processing_jobs j ORDER BY j.job_id''')]


def get_job(conn: sqlite3.Connection, job_id: str) -> dict | None:
    return next((job for job in list_jobs(conn) if job['job_id'] == job_id), None)


def job_events(conn: sqlite3.Connection, job_id: str) -> list[dict]:
    if get_job(conn, job_id) is None:
        raise KeyError('任务不存在')
    return [{'action': row[0], 'occurred_at': row[1]} for row in conn.execute('''SELECT action,occurred_at
        FROM catalog_audit WHERE object_type='job' AND object_id=? ORDER BY id''', (job_id,))]


def transition_job(conn: sqlite3.Connection, job_id: str, *, status: str,
                   progress: float | None = None, error_message: str | None = None,
                   output_product_id: str | None = None,
                   _verification_result: dict | None = None) -> dict:
    allowed = {'pending': {'running', 'cancelled'}, 'running': {'running', 'succeeded', 'failed', 'cancelled'}}
    with conn:
        job = get_job(conn, job_id)
        if not job or status not in allowed.get(job['status'], set()):
            raise ValueError('任务不存在或状态变更无效')
        job_parameters = json.loads(job['parameters_json'])
        if (job_parameters.get('kind') == 'verify_existing_mesh' and status in ('succeeded', 'failed')
                and _verification_result is None):
            raise ValueError('核验任务只能由实际核验结果结束')
        if progress is not None and (not math.isfinite(progress) or not 0 <= progress <= 100
                                     or progress < (job['progress'] or 0)):
            raise ValueError('任务进度无效或倒退')
        if status == 'failed' and (not error_message or not error_message.strip()):
            raise ValueError('失败任务需要错误说明')
        if error_message and len(error_message) > 500:
            raise ValueError('错误说明过长')
        if status == 'succeeded':
            if not output_product_id or not (get_product(conn, output_product_id) or {}).get('status') == 'ready':
                raise ValueError('成功任务必须引用已登记的可用产品')
            progress = 100
        elif output_product_id is not None:
            raise ValueError('仅成功任务可以关联输出产品')
        parameters_json = job['parameters_json']
        if _verification_result is not None:
            parameters = job_parameters
            if (parameters.get('kind') != 'verify_existing_mesh' or status not in ('succeeded', 'failed')
                    or _verification_result.get('valid') is not (status == 'succeeded')):
                raise ValueError('核验结果与任务状态不匹配')
            parameters['verification_result'] = _verification_result
            parameters_json = json.dumps(parameters, ensure_ascii=False, allow_nan=False, sort_keys=True)
            if len(parameters_json) > 16000:
                raise ValueError('核验结果过长')
        conn.execute('''UPDATE processing_jobs SET status=?,progress=COALESCE(?,progress),error_message=?,parameters_json=?,
            output_product_id=?,started_at=CASE WHEN ?='running' AND started_at IS NULL
            THEN strftime('%Y-%m-%dT%H:%M:%fZ','now') ELSE started_at END,
            finished_at=CASE WHEN ? IN ('succeeded','failed','cancelled')
            THEN strftime('%Y-%m-%dT%H:%M:%fZ','now') ELSE finished_at END WHERE job_id=?''',
            (status, progress, error_message if status == 'failed' else None, parameters_json,
             output_product_id, status, status, job_id))
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES(?,'job',?)", (status, job_id))
    return get_job(conn, job_id)


def run_verification_job(conn: sqlite3.Connection, root: Path, *, job_id: str, product_id: str,
                         retry_of: str | None = None) -> dict:
    """Synchronously verify one existing mesh and persist the actual outcome.

    This is an explicit operation, not a background worker: interruption can
    leave a persisted pending/running record, which is not reported as success.
    No product/source/manifest files or existing registrations are modified.
    """
    _id(product_id)
    parameters = {'kind': 'verify_existing_mesh', 'product_id': product_id}
    if retry_of is not None:
        parameters['retry_of'] = _id(retry_of)
    create_job(conn, job_id=job_id, parameters=parameters)
    transition_job(conn, job_id, status='running')
    started = time.perf_counter()
    try:
        result = verify_product(conn, root, product_id)
    except KeyError:
        message = '地形产品不存在'
    except ValueError as exc:
        message = str(exc)[:500] or '产品校验失败'
    except OSError:
        message = '产品或源 DEM 文件读取失败'
    except Exception:
        # Avoid exposing local paths or runtime details through the API.
        message = '产品校验运行失败'
    else:
        result = {'valid': True, 'product_id': product_id, 'verification': result,
                  'elapsed_ms': round((time.perf_counter() - started) * 1000, 3)}
        return transition_job(conn, job_id, status='succeeded', output_product_id=product_id,
                              _verification_result=result)
    result = {'valid': False, 'product_id': product_id, 'message': message,
              'elapsed_ms': round((time.perf_counter() - started) * 1000, 3)}
    return transition_job(conn, job_id, status='failed', error_message=message,
                          _verification_result=result)


def retry_verification_job(conn: sqlite3.Connection, root: Path, *, original_job_id: str,
                           job_id: str, confirmed: bool) -> dict:
    """Run a fresh check without changing a failed or potentially live old job."""
    if confirmed is not True:
        raise ValueError('重试核验前须明确确认')
    old = get_job(conn, original_job_id)
    if not old or old['status'] not in ('pending', 'running', 'failed', 'cancelled'):
        raise ValueError('任务不存在或当前状态不需要重试')
    try:
        params = json.loads(old['parameters_json'])
        product_id = params['product_id']
        if params.get('kind') != 'verify_existing_mesh':
            raise ValueError('仅支持重试已有网格核验任务')
        _id(product_id)
    except (TypeError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError('原任务缺少有效的核验产品信息') from exc
    return run_verification_job(conn, root, job_id=job_id, product_id=product_id, retry_of=original_job_id)
