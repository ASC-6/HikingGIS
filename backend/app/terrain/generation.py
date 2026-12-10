"""Explicit, versioned creation of a local DEM grid for an unserved dataset.

Never overwrites source data or existing products. Files published before a
database failure remain in the local warehouse for explicit reconciliation.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from uuid import uuid4

import rasterio

from app.catalog.files import publish_bytes, resolve_relative
from app.catalog.products import list_products, register_chunked, register_mesh, transition_job, verify_product
from app.catalog.store import connect_catalog
from .chunked_surface import build_chunked_surface
from .dem_surface import build_surface

_DATUM = 'WGS84 ellipsoidal height, metres'
_MAX_PIXELS = 500_000


def _dataset(conn: sqlite3.Connection, root: Path, dataset_id: str):
    row = conn.execute('''SELECT d.sha256,d.relative_path,d.vertical_datum,d.resolution_m,s.license
                          FROM dem_datasets d JOIN data_sources s ON s.source_id=d.source_id
                          WHERE d.dataset_id=?''', (dataset_id,)).fetchone()
    if not row or row[2] != _DATUM or not row[4] or not row[4].strip():
        raise ValueError('DEM 不存在，或许可与椭球高基准信息不完整')
    source = resolve_relative(root, row[1])
    with source.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != row[0]:
            raise ValueError('源 DEM 哈希不一致')
    with rasterio.open(source) as raster:
        if raster.count != 1 or raster.crs is None or raster.width < 2 or raster.height < 2:
            raise ValueError('DEM 缺少坐标系、不是单波段或小于 2×2 像元')
    return row, source


def _unregistered_grid_exists(root: Path, source_hash: str, registered_paths: set[str]) -> bool:
    folder = (root / 'data' / 'terrain').resolve()
    if not folder.is_dir():
        return False
    for manifest in folder.rglob('*.json.manifest.json'):
        if manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 1_000_000:
            continue
        try:
            info = json.loads(manifest.read_text(encoding='utf-8'))
            if info.get('source_sha256') != source_hash or info.get('stride_pixels') != 1:
                continue
            product = manifest.with_name(manifest.name.removesuffix('.manifest.json')).resolve()
            if not product.is_relative_to(folder):
                raise ValueError('已有网格路径不安全')
            relative = product.relative_to(root.resolve()).as_posix()
            if relative not in registered_paths and product.is_file():
                return True
        except (OSError, json.JSONDecodeError, UnicodeDecodeError, AttributeError):
            continue
    return False


def schedule_grid(conn: sqlite3.Connection, root: Path, dataset_id: str, *, confirmed: bool) -> dict:
    """Atomically schedule one new dataset job, or return an existing product."""
    if confirmed is not True:
        raise ValueError('生成地形产品需要明确确认')
    row, _ = _dataset(conn, root, dataset_id)
    formats = ('hikinggis-dem-grid-v1', 'hikinggis-dem-grid-chunk-v1')
    products = [p for p in list_products(conn) if p['dataset_id'] == dataset_id and p['format'] in formats]
    if products:
        # An invalid registered product requires inspection, not automatic regeneration.
        candidate = next((p for p in products if p['status'] == 'ready'), None)
        if candidate is None:
            raise ValueError('已有未完成的网格产品；请检查并明确重试，未重新生成')
        verify_product(conn, root, candidate['product_id'])
        return {'reused': True, 'product_id': candidate['product_id'], 'job_id': None, 'format': candidate['format']}
    if conn.execute('''SELECT 1 FROM terrain_products p JOIN dem_datasets d ON d.dataset_id=p.dataset_id
                       WHERE d.sha256=? AND p.format IN ('hikinggis-dem-grid-v1','hikinggis-dem-grid-chunk-v1') ''', (row[0],)).fetchone():
        raise ValueError('已有同源数据集的网格产品，请检查目录并复用，未重新生成')
    for (encoded,) in conn.execute('SELECT parameters_json FROM processing_jobs'):
        try:
            previous = json.loads(encoded)
            if previous.get('kind') != 'build_dem_grid' or previous.get('source_sha256') != row[0]:
                continue
            product_id = previous.get('product_id', '')
            if not isinstance(product_id, str) or not product_id.startswith('grid-') or not product_id[5:].isalnum():
                continue
            if resolve_relative(root, f'data/terrain/products/{product_id}/mesh.json').exists():
                raise ValueError('发现此前任务遗留的同源网格文件，请先检查恢复，未重新生成')
        except json.JSONDecodeError:
            continue
    known = {r[0] for r in conn.execute('SELECT relative_path FROM terrain_products WHERE relative_path IS NOT NULL')}
    if _unregistered_grid_exists(root, row[0], known):
        raise ValueError('发现同源未登记网格，请先检查并按恢复流程登记，未重新生成')
    with rasterio.open(resolve_relative(root, row[1])) as raster:
        mode = 'chunked' if raster.width * raster.height > _MAX_PIXELS else 'whole'
    job_id, product_id = f'grid-{uuid4().hex}', f'grid-{uuid4().hex}'
    params = {'kind': 'build_dem_grid', 'dataset_id': dataset_id, 'source_sha256': row[0],
              'product_id': product_id, 'stride_pixels': 1, 'algorithm_version': 'v1', 'grid_mode': mode}
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute("SELECT 1 FROM terrain_products WHERE dataset_id=? AND format IN ('hikinggis-dem-grid-v1','hikinggis-dem-grid-chunk-v1')", (dataset_id,)).fetchone():
            raise ValueError('数据集已有网格产品，请刷新目录后复用')
        pending = conn.execute("SELECT parameters_json FROM processing_jobs WHERE status IN ('pending','running')").fetchall()
        for (encoded,) in pending:
            try:
                item = json.loads(encoded)
                if item.get('kind') == 'build_dem_grid' and item.get('dataset_id') == dataset_id:
                    raise ValueError('此 DEM 的网格任务正在处理，请查看任务状态')
            except json.JSONDecodeError:
                continue
        conn.execute("INSERT INTO processing_jobs(job_id,status,parameters_json,progress) VALUES(?,'pending',?,0)",
                     (job_id, json.dumps(params, ensure_ascii=False, sort_keys=True)))
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES('create','job',?)", (job_id,))
    return {'reused': False, 'product_id': product_id, 'job_id': job_id,
            'format': 'hikinggis-dem-grid-chunk-v1' if mode == 'chunked' else 'hikinggis-dem-grid-v1'}


def retry_chunked_grid(conn: sqlite3.Connection, root: Path, original_job_id: str, *, confirmed: bool) -> dict:
    """Create a new attempt only after a failed job, never mutate its history.

    Running/pending jobs cannot be retried without a reliable process lease;
    a failed job has exited its executor and verified chunks can be reused.
    """
    if confirmed is not True:
        raise ValueError('重试前需要明确确认')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        old = conn.execute('SELECT status,parameters_json FROM processing_jobs WHERE job_id=?', (original_job_id,)).fetchone()
        if not old or old[0] != 'failed':
            raise ValueError('仅可重试已失败的分块任务；运行或待处理任务须先检查')
        try:
            previous = json.loads(old[1])
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError('原任务参数无效') from exc
        if previous.get('kind') != 'build_dem_grid' or previous.get('grid_mode') != 'chunked':
            raise ValueError('原任务不是分块网格任务')
        dataset_id = previous.get('dataset_id')
        row, _ = _dataset(conn, root, dataset_id)
        if row[0] != previous.get('source_sha256'):
            raise ValueError('源 DEM 已改变，不能重试原任务')
        if conn.execute("SELECT 1 FROM terrain_products WHERE dataset_id=? AND status='ready'", (dataset_id,)).fetchone():
            raise ValueError('已有可用地形产品，请复用')
        for (encoded,) in conn.execute("SELECT parameters_json FROM processing_jobs WHERE status IN ('pending','running')"):
            try:
                active = json.loads(encoded)
                if active.get('kind') == 'build_dem_grid' and active.get('dataset_id') == dataset_id:
                    raise ValueError('同一数据集已有任务在运行或等待')
            except json.JSONDecodeError:
                continue
        job_id, product_id = f'grid-{uuid4().hex}', f'grid-{uuid4().hex}'
        params = {**previous, 'product_id': product_id, 'retry_of': original_job_id}
        conn.execute("INSERT INTO processing_jobs(job_id,status,parameters_json,progress) VALUES(?,'pending',?,0)",
                     (job_id, json.dumps(params, ensure_ascii=False, sort_keys=True)))
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES('create','job',?)", (job_id,))
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES('retry','job',?)", (job_id,))
    return {'reused': False, 'product_id': product_id, 'job_id': job_id, 'format': 'hikinggis-dem-grid-chunk-v1'}


def execute_grid(catalog_path: Path, root: Path, job_id: str) -> None:
    """Execute after scheduling; interruption leaves a visible pending/running job."""
    conn = connect_catalog(catalog_path)
    published = False
    try:
        row = conn.execute('SELECT status,parameters_json FROM processing_jobs WHERE job_id=?', (job_id,)).fetchone()
        if not row or row[0] != 'pending':
            return
        params = json.loads(row[1])
        transition_job(conn, job_id, status='running')
        try:
            if params.get('kind') != 'build_dem_grid':
                raise ValueError('任务类型无效')
            source_info, source = _dataset(conn, root, params['dataset_id'])
            if source_info[0] != params['source_sha256']:
                raise ValueError('源 DEM 版本已变化，未生成产品')
            if params.get('grid_mode', 'whole') == 'chunked':
                previous_progress = -1
                def report_progress(done, total):
                    nonlocal previous_progress
                    progress = int(done * 95 / total)
                    if progress >= previous_progress + 5 or done == total:
                        transition_job(conn, job_id, status='running', progress=progress)
                        previous_progress = progress
                result = build_chunked_surface(root, source, dataset_id=params['dataset_id'],
                    source_sha256=params['source_sha256'], vertical_datum=_DATUM,
                    output_relative=f"data/terrain/products/{params['product_id']}", progress=report_progress)
                published = True
                register_chunked(conn, root, product_id=params['product_id'], dataset_id=params['dataset_id'],
                                 relative_path=result['manifest_relative_path'], sha256=result['manifest_sha256'], product_version='v1')
                if result['status'] != 'complete':
                    transition_job(conn, job_id, status='failed', error_message='部分分块未通过核验；已保留文件，可检查后明确重试。')
                else:
                    transition_job(conn, job_id, status='succeeded', output_product_id=params['product_id'])
                return
            grid = build_surface(source, vertical_datum=_DATUM)
            if grid['source_sha256'] != params['source_sha256']:
                raise ValueError('源 DEM 哈希不一致')
            _dataset(conn, root, params['dataset_id'])
            payload = json.dumps(grid, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
            if len(payload) > 64 * 1024 * 1024 or not grid['triangles']:
                raise ValueError('生成的网格为空或超过产品大小预算')
            relative = f"data/terrain/products/{params['product_id']}/mesh.json"
            artifact = publish_bytes(root, relative, payload)
            published = True
            manifest = {key: grid[key] for key in ('format', 'horizontal_crs', 'vertical_datum', 'source_sha256',
                                                    'stride_pixels', 'nodata', 'valid_pixels', 'sampling')}
            manifest.update(artifact='mesh.json', sha256=artifact['sha256'], size_bytes=len(payload),
                            vertices=len(grid['vertices']), triangles=len(grid['triangles']), generator_version='v1')
            publish_bytes(root, relative + '.manifest.json', json.dumps(manifest, ensure_ascii=False,
                          sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8'))
            register_mesh(conn, root, product_id=params['product_id'], dataset_id=params['dataset_id'],
                          relative_path=relative, product_version='v1')
            transition_job(conn, job_id, status='succeeded', output_product_id=params['product_id'])
        except Exception:
            message = '地形生成失败；已发布文件保留供检查与恢复。' if published else '地形生成失败，请检查源 DEM、基准与目录。'
            transition_job(conn, job_id, status='failed', error_message=message)
    finally:
        conn.close()
