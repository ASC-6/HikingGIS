"""Read-only, conservative recovery assessment for unfinished catalog jobs.

This is not a process liveness detector. In particular, a running worker may
still be publishing its output, so inspection never changes status or retries a
build; recovery needs an explicit action and an ownership/lock mechanism.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

from .files import resolve_relative
from .products import list_jobs, verify_product

_PRODUCT = re.compile(r'^grid-[0-9a-f]{32}$')


def assess_unfinished_jobs(conn: sqlite3.Connection, root: Path) -> list[dict]:
    """Inspect evidence without altering jobs, files, or historical audit rows."""
    assessments = []
    for job in list_jobs(conn):
        if job['status'] not in ('pending', 'running'):
            continue
        entry = {'job_id': job['job_id'], 'assessment': 'needs_review',
                 'message': '任务可能仍在运行；当前无法证明工作进程已退出，请人工检查。',
                 'retry_verification': False}
        try:
            params = json.loads(job['parameters_json'])
            if not isinstance(params, dict):
                raise ValueError('invalid parameters')
            kind = params.get('kind')
            if kind == 'verify_existing_mesh' and isinstance(params.get('product_id'), str):
                try:
                    verify_product(conn, root, params['product_id'])
                    entry['message'] = '产品当前核验通过；旧任务状态未改变，可明确确认后创建新核验任务。'
                except (ValueError, KeyError, OSError):
                    entry['message'] = '产品当前核验未通过或不可读；可明确确认后创建新核验任务，旧记录保留。'
                entry['assessment'] = 'verification_retry_available'
                entry['retry_verification'] = True
            elif kind == 'build_dem_grid':
                product_id = params.get('product_id')
                if not isinstance(product_id, str) or not _PRODUCT.fullmatch(product_id):
                    raise ValueError('invalid product id')
                registered = conn.execute('SELECT 1 FROM terrain_products WHERE product_id=?', (product_id,)).fetchone()
                if registered:
                    try:
                        verify_product(conn, root, product_id)
                        entry['message'] = '输出产品已登记且当前校验通过；旧任务未自动改写，请核查任务与产品。'
                    except (ValueError, KeyError, OSError):
                        entry['message'] = '输出产品已登记但校验失败，请检查数据与清单；旧任务未自动改写。'
                else:
                    relative = f'data/terrain/products/{product_id}/mesh.json'
                    mesh = resolve_relative(root, relative)
                    manifest = resolve_relative(root, relative + '.manifest.json')
                    if mesh.is_file() and manifest.is_file():
                        try:
                            if mesh.stat().st_size > 64 * 1024 * 1024 or manifest.stat().st_size > 1_000_000:
                                raise ValueError('artifact exceeds inspection limit')
                            info = json.loads(manifest.read_text(encoding='utf-8'))
                            with mesh.open('rb') as stream:
                                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
                            intact = (isinstance(info, dict) and info.get('sha256') == digest
                                      and info.get('source_sha256') == params.get('source_sha256'))
                        except (OSError, UnicodeDecodeError, ValueError):
                            intact = False
                        entry['message'] = ('发现同源文件及哈希匹配清单，尚未登记；请在工作进程停止后检查并按恢复流程登记。'
                                            if intact else '发现未登记输出，但文件或清单异常；请人工检查，文件未删除。')
                    elif mesh.exists() or manifest.exists():
                        entry['message'] = '发现部分输出，工作进程可能仍在发布；请人工检查，文件未删除。'
                    else:
                        entry['message'] = '尚未发现输出；无法确认工作进程是否仍在运行，不能自动重试。'
        except (ValueError, TypeError, json.JSONDecodeError, OSError):
            entry['message'] = '任务参数或本地文件无法安全检查；请人工检查，未修改任务或文件。'
        assessments.append(entry)
    return assessments
