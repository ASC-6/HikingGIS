"""File-backed Sentinel-2 jobs for the single-process local workstation."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
from secrets import token_bytes
import shutil
from tempfile import TemporaryDirectory
from threading import RLock
from time import monotonic
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

import httpx
from fastapi import HTTPException
from rasterio.errors import RasterioError

from .sentinel_auth import VAULT_PATH, TokenService, WindowsVault
from .sentinel_catalog import DOWNLOAD, LICENSE_URL, WUGONGSHAN_AOI_ID, allowed_download_redirect, check_response, fail
from .sentinel_processing import MAX_ARCHIVE, process_rgb, verify_safe_archive

ROOT = Path(__file__).resolve().parents[2] / 'data/remote_sensing/sentinel-l2a'
ACTIVE = {'queued', 'downloading', 'verifying', 'processing'}
ID = re.compile(r'[0-9a-f]{32}')
PROCESS_BUDGET = 3 * 1024**3


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    with path.open('rb') as data:
        return hashlib.file_digest(data, 'sha256').hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def atomic_json(path, value):
    tmp = path.with_name('.' + path.name + '.' + uuid4().hex + '.tmp')
    try:
        with tmp.open('x', encoding='utf-8') as fp:
            json.dump(value, fp, ensure_ascii=False, allow_nan=False, indent=2)
            fp.flush()
            os.fsync(fp.fileno())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class Cancelled(Exception):
    pass


class Store:
    def __init__(self, root=ROOT, *, transport=None, processor=process_rgb, auth=None):
        self.root = root
        self.transport = transport
        self.processor = processor
        self.auth = auth if auth is not None else TokenService(
            WindowsVault(VAULT_PATH if root == ROOT and transport is None else root / 'refresh.dpapi'))
        self.lock = RLock()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='sentinel')
        self.running = set()
        self.cancelled = set()
        self.plan_key = token_bytes(32)

    def reserve(self):
        try:
            return max(128, int(os.getenv('HIKINGGIS_SENTINEL_RESERVE_MIB', '1024'))) * 1024**2
        except ValueError:
            return 1024**3

    def disk(self):
        path = self.root
        while not path.exists():
            path = path.parent
        return shutil.disk_usage(path).free

    def check_disk(self, required):
        if self.disk() < self.reserve() + required:
            raise fail(507, 'DISK_SPACE', '本机剩余空间低于任务预计占用与保留阈值')

    def job_path(self, job_id):
        if not ID.fullmatch(job_id):
            raise fail(404, 'JOB_MISSING', '任务不存在')
        return self.root / 'jobs' / f'{job_id}.json'

    def job(self, job_id):
        try:
            return read_json(self.job_path(job_id))
        except FileNotFoundError as exc:
            raise fail(404, 'JOB_MISSING', '任务不存在') from exc

    @staticmethod
    def summary(job):
        return {k: v for k, v in job.items() if k not in {'aoi', 'recipe'}}

    def list_jobs(self):
        with self.lock:
            result = []
            for path in (self.root / 'jobs').glob('*.json'):
                if not ID.fullmatch(path.stem):
                    continue
                job = self.job(path.stem)
                if job['status'] in ACTIVE and job['id'] not in self.running:
                    job = self.update(job['id'], status='interrupted', message='后端已重启，请手动重试')
                result.append(self.summary(job))
            return sorted(result, key=lambda job: job['created'], reverse=True)

    def update(self, job_id, **changes):
        with self.lock:
            job = self.job(job_id)
            job.update(changes, updated=now())
            atomic_json(self.job_path(job_id), job)
            return job

    def schedule(self, kind, products, aoi, track_id, *, mask_clouds=False, binding=None):
        recipe = {'kind': kind, 'product_ids': sorted(row['id'] for row in products),
                  'track_id': track_id, 'aoi_id': aoi['aoi_id'], 'mask_scl': mask_clouds}
        with self.lock:
            required = PROCESS_BUDGET
            if kind == 'download':
                plan = self.download_plan(products)
                required = self.check_download_plan(plan, track_id, binding)
            for job_id in self.running:
                job = self.job(job_id)
                if job['recipe'] == recipe and not job.get('cancel_requested'):
                    return self.summary(job)
            if len(self.running) >= 8:
                raise fail(429, 'QUEUE_FULL', '影像任务队列已满，请等待已有任务完成')
            self.check_disk(required)
            job_id = uuid4().hex
            job = {'id': job_id, 'kind': kind, 'status': 'queued', 'created': now(),
                   'updated': now(), 'track_id': track_id, 'products': products, 'aoi': aoi,
                   'recipe': recipe, 'mask_scl': mask_clouds, 'cancel_requested': False,
                   'message': '已排队', 'bytes_done': 0,
                   'bytes_total': (sum(row['size_bytes'] for row in products)
                                   if all(row.get('size_bytes') for row in products) else None),
                   'output_id': None}
            self.job_path(job_id).parent.mkdir(parents=True, exist_ok=True)
            atomic_json(self.job_path(job_id), job)
            self.running.add(job_id)
            self.pool.submit(self.execute, job_id)
            return self.summary(job)

    def cancel(self, job_id):
        with self.lock:
            job = self.job(job_id)
            if job_id in self.running and job['status'] in ACTIVE:
                self.cancelled.add(job_id)
                if job['status'] == 'queued':
                    job = self.update(job_id, cancel_requested=True, status='cancelled', message='已取消')
                else:
                    job = self.update(job_id, cancel_requested=True, message='正在取消…')
            return self.summary(job)

    def retry(self, job_id):
        with self.lock:
            job = self.job(job_id)
            if job_id in self.running or job['status'] not in {'failed', 'interrupted', 'cancelled'}:
                raise fail(409, 'RETRY_STATE', '任务当前不可重试')
            if job['kind'] == 'download' and job['track_id'] == WUGONGSHAN_AOI_ID:
                raise fail(403, 'DOWNLOAD_RECONFIRM', '请重新选择该产品、核对下载计划并明确确认')
            return self.schedule(job['kind'], job['products'], job['aoi'], job['track_id'],
                                 mask_clouds=job['mask_scl'])

    def checkpoint(self, job_id):
        with self.lock:
            if job_id in self.cancelled:
                raise Cancelled()

    def raw(self, product, *, verify=False):
        path = self.root / 'raw' / product['id'] / 'product.zip'
        if not path.is_file():
            raise fail(404, 'RAW_MISSING', '本地原始 ZIP 不存在，请先下载')
        meta = read_json(path.with_name('manifest.json'))
        if verify and (path.stat().st_size != meta['size_bytes'] or digest(path) != meta['sha256']):
            raise fail(409, 'RAW_CHECKSUM', '本地原始 ZIP 校验失败，已保留文件')
        return path, meta

    def can_download(self, auth=None):
        auth = auth if auth is not None else self.auth.status()
        return (type(self.transport) is httpx.MockTransport
                and auth['state'] not in {'unconfigured', 'reauth_required', 'config_error'})

    def require_asset_transport(self):
        if type(self.transport) is not httpx.MockTransport:
            raise fail(503, 'ASSET_AUTHORITY_UNAVAILABLE', '远端下载等待授权服务，可继续使用本机影像')

    def download_plan(self, products):
        items = []
        required = 0
        for product in products:
            relative = f"raw/{product['id']}/product.zip"
            archive = self.root / relative
            present = archive.is_file() and archive.with_name('manifest.json').is_file()
            occupied = archive.parent.exists() and not present
            size = product['size_bytes']
            if not present:
                required += size or MAX_ARCHIVE
            items.append({'id': product['id'], 'zip_path': relative, 'present': present,
                          'occupied': occupied, 'over_limit': not present and size is not None and size > MAX_ARCHIVE})
        free, reserve = self.disk(), self.reserve()
        return {'products': items, 'required_bytes': required, 'storage_free_bytes': free,
                'storage_reserve_bytes': reserve, 'storage_root': str(self.root), 'download_source': DOWNLOAD,
                'process_required_bytes': PROCESS_BUDGET, 'peak_required_bytes': required + PROCESS_BUDGET,
                'available_after_peak_bytes': free - required - PROCESS_BUDGET,
                'outputs': ['display.png', 'display.tif', 'manifest.json']}

    def download_binding(self, search_id, plan):
        stable = {key: value for key, value in plan.items() if key not in {
            'storage_free_bytes', 'available_after_peak_bytes', 'plan_id'}}
        return hmac.digest(self.plan_key, json.dumps([search_id, stable], sort_keys=True).encode(), 'sha256').hex()

    def check_download_plan(self, plan, track_id, binding):
        if track_id == WUGONGSHAN_AOI_ID:
            if not binding or not binding[1] or not hmac.compare_digest(
                binding[1].encode(), self.download_binding(binding[0], plan).encode()
            ):
                raise fail(409, 'DOWNLOAD_PLAN_CHANGED', '请重新查看并确认所选 UUID 与下载预算')
        if any(row['occupied'] for row in plan['products']):
            raise fail(409, 'RAW_OCCUPIED', '本机存在未完整登记的同标识产品，已保留原目录')
        if any(row['over_limit'] for row in plan['products']):
            raise fail(422, 'DOWNLOAD_TOO_LARGE', '所选源产品超过单景下载上限')
        if any(not row['present'] for row in plan['products']):
            self.require_asset_transport()
            if not self.can_download():
                raise fail(503, 'CDSE_UNCONFIGURED', '请先在本机配置或重新授权 CDSE')
        return plan['peak_required_bytes'] if track_id == WUGONGSHAN_AOI_ID else plan['required_bytes']

    def download(self, product, job, stage, prior_bytes):
        job_id = job['id']
        try:
            _, meta = self.raw(product, verify=True)
            return meta
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
        if (self.root / 'raw' / product['id']).exists():
            raise fail(409, 'RAW_OCCUPIED', '本机存在未完整登记的同标识产品，已保留原目录')
        self.require_asset_transport()
        wugongshan = job['track_id'] == WUGONGSHAN_AOI_ID
        budget = product['size_bytes'] or MAX_ARCHIVE
        self.check_disk(budget + PROCESS_BUDGET if wugongshan else budget)
        current = f"{DOWNLOAD}/Products({product['id']})/$value"
        token = self.auth.token()
        approved_checksums = {}
        expected = {'md5': 32, 'sha1': 40, 'sha256': 64}
        for entry in product['checksums']:
            if not isinstance(entry, dict):
                continue
            algo = str(entry.get('Algorithm', '')).lower().replace('-', '')
            value = str(entry.get('Value', '')).lower()
            if algo in expected and re.fullmatch(f'[0-9a-f]{{{expected[algo]}}}', value):
                approved_checksums[algo] = value
        hashes = {algo: hashlib.new(algo, usedforsecurity=False) for algo in {*approved_checksums, 'sha256'}}
        count = 0
        last_status = 0.
        transfer_started = monotonic()
        retried_auth = False
        with httpx.Client(timeout=httpx.Timeout(15, connect=5), transport=self.transport, trust_env=False) as client:
            for _ in range(6):
                self.checkpoint(job_id)
                with client.stream('GET', current, headers={'Authorization': f'Bearer {token}',
                                                            'Accept-Encoding': 'identity'}) as response:
                    if response.is_redirect and 'Location' in response.headers:
                        current = allowed_download_redirect(current, response.headers['Location'])
                        continue
                    if response.status_code == 401:
                        if retried_auth:
                            self.auth.rejected(token)
                        retried_auth = True
                        token = self.auth.token(rejected=token)
                        continue
                    check_response(response)
                    transfer = {'http_status': response.status_code,
                                'range_advertised': response.headers.get('Accept-Ranges', '').lower() == 'bytes'}
                    claimed = response.headers.get('Content-Length', '')
                    length = int(claimed) if claimed.isascii() and claimed.isdecimal() else None
                    if length is not None and not 0 < length <= MAX_ARCHIVE:
                        raise ValueError('下载文件超过存储限制或为空')
                    if wugongshan and length is not None and length > budget:
                        raise fail(409, 'DOWNLOAD_BUDGET_CHANGED', '远端文件超出已确认的下载预算')
                    target = stage / 'product.zip'
                    self.update(job_id, status='downloading', message='正在下载原始 SAFE ZIP')
                    with target.open('xb') as output:
                        for chunk in response.iter_raw(1024**2):
                            self.checkpoint(job_id)
                            count += len(chunk)
                            if count > MAX_ARCHIVE:
                                raise ValueError('下载大小超过本机限制')
                            if wugongshan and count > budget:
                                raise fail(409, 'DOWNLOAD_BUDGET_CHANGED', '远端文件超出已确认的下载预算')
                            if monotonic() - last_status >= .6:
                                self.check_disk(len(chunk))
                                last_status = monotonic()
                                self.update(job_id, bytes_done=prior_bytes + count)
                            output.write(chunk)
                            for hashed in hashes.values():
                                hashed.update(chunk)
                    if not count or (length is not None and count != length) or (
                        product['size_bytes'] and count != product['size_bytes']
                    ):
                        raise ValueError('下载文件大小与服务记录不一致')
                    transfer.update(seconds=round(monotonic() - transfer_started, 3), http_length_bytes=length)
                    break
            else:
                raise ValueError('下载重定向次数超过限制')
        self.update(job_id, status='verifying', bytes_done=prior_bytes + count, message='正在校验 ZIP 结构和完整性')
        for algorithm, expected_hash in approved_checksums.items():
            if hashes[algorithm].hexdigest() != expected_hash:
                raise ValueError('下载文件与官方 checksum 不一致')
        with ZipFile(target) as archive:
            safe = verify_safe_archive(archive, lambda: self.checkpoint(job_id),
                                       product=product if wugongshan else None, stage=stage)
        self.checkpoint(job_id)
        meta = {'schema': 1, 'status': 'verified', 'product': product,
                'downloaded': now(), 'license_url': LICENSE_URL, 'size_bytes': count,
                'sha256': hashes['sha256'].hexdigest(), 'checksums_verified': sorted(approved_checksums),
                'safe': safe, 'transfer': transfer,
                'path': f"raw/{product['id']}/product.zip"}
        atomic_json(stage / 'manifest.json', meta)
        destination = self.root / 'raw' / product['id']
        destination.parent.mkdir(parents=True, exist_ok=True)
        with self.lock:
            self.checkpoint(job_id)
            if destination.exists():
                raise ValueError('同名本地产品已存在，请检查现有文件')
            stage.rename(destination)
        return meta

    def process(self, job, stage):
        products = sorted(job['products'], key=lambda row: (row['cloud_pct'] is None, row['cloud_pct'] or 0, row['id']))
        if len({(p['acquired'][:10], p['baseline'], p['platform']) for p in products}) != 1:
            raise ValueError('拼接要求相同 UTC 成像日期、平台和处理基线，请分开处理')
        selected = []
        raw_meta = []
        for row in products:
            path, meta = self.raw(row, verify=True)
            selected.append((row, path))
            raw_meta.append(meta)
        directory = stage / 'result'
        directory.mkdir()
        job_id = job['id']
        details = self.processor(selected, job['aoi'], directory, stage, mask_clouds=job['mask_scl'],
                                 checkpoint=lambda: self.checkpoint(job_id))
        manifest = {
            **details, 'schema': 1, 'id': job_id, 'status': 'ready', 'created': now(), 'track_id': job['track_id'],
            'aoi': job['aoi'], 'sources': raw_meta, 'acquired': products[0]['acquired'],
            'license_url': LICENSE_URL, 'attribution': f"Contains modified Copernicus Sentinel data ({products[0]['acquired'][:4]})",
            'image_url': f'/api/sentinel/library/{job_id}/image',
            'files': {name: {'sha256': digest(directory / name), 'size_bytes': (directory / name).stat().st_size}
                      for name in ('display.png', 'display.tif')},
        }
        atomic_json(directory / 'manifest.json', manifest)
        destination = self.root / 'products' / job_id
        destination.parent.mkdir(parents=True, exist_ok=True)
        with self.lock:
            self.checkpoint(job_id)
            directory.rename(destination)
            self.update(job_id, status='succeeded', output_id=job_id, message='真彩色产品可用')

    def execute(self, job_id):
        job = self.job(job_id)
        try:
            self.checkpoint(job_id)
            scratch = self.root / '.staging'
            scratch.mkdir(exist_ok=True)
            with TemporaryDirectory(prefix=job_id + '-', dir=scratch) as temp:
                stage = Path(temp)
                if job['kind'] == 'download':
                    count = 0
                    for item in job['products']:
                        product_stage = stage / item['id']
                        product_stage.mkdir()
                        record = self.download(item, job, product_stage, count)
                        count += record['size_bytes']
                    with self.lock:
                        self.checkpoint(job_id)
                        self.update(job_id, status='verified', bytes_done=count, message='下载并验证完成，可生成真彩色')
                else:
                    self.update(job_id, status='processing', message='正在裁剪和生成真彩色')
                    self.process(job, stage)
        except Cancelled:
            self.update(job_id, status='cancelled', message='已取消；已验证的源产品可继续使用')
        except HTTPException as exc:
            self.update(job_id, status='failed', message=exc.detail['message'], code=exc.detail['code'])
        except (httpx.HTTPError, OSError, RasterioError, BadZipFile, ValueError, KeyError, RuntimeError) as exc:
            if self.job(job_id)['cancel_requested']:
                self.update(job_id, status='cancelled', message='已取消')
            else:
                message = (str(exc) if type(exc) is ValueError else
                           '本机文件、栅格或下载流读取失败，请检查空间与服务后重试')
                self.update(job_id, status='failed', message=message, code='JOB_FAILED')
        finally:
            with self.lock:
                self.running.discard(job_id)
                self.cancelled.discard(job_id)

    def library(self):
        imagery = []
        originals = []
        for path in (self.root / 'products').glob('*/manifest.json'):
            try:
                item = read_json(path)
                item['local_directory'] = f'products/{path.parent.name}'
                item['files_present'] = all((path.parent / name).is_file() for name in ('display.png', 'display.tif'))
                imagery.append(item)
            except (OSError, ValueError, TypeError):
                continue
        for path in (self.root / 'raw').glob('*/manifest.json'):
            try:
                item = read_json(path)
                item['file_present'] = path.with_name('product.zip').is_file()
                originals.append(item)
            except (OSError, ValueError, TypeError):
                continue
        return {'products': sorted(imagery, key=lambda m: m['created'], reverse=True), 'originals': originals}

    def image(self, product_id):
        if not ID.fullmatch(product_id):
            raise fail(404, 'PRODUCT_MISSING', '本地影像产品不存在')
        path = self.root / 'products' / product_id / 'display.png'
        try:
            meta = read_json(path.with_name('manifest.json'))
            if not path.is_file() or digest(path) != meta['files']['display.png']['sha256']:
                raise fail(409, 'IMAGE_CHECKSUM', '本地 PNG 校验失败')
            return path, meta
        except (OSError, ValueError, KeyError) as exc:
            raise fail(404, 'PRODUCT_MISSING', '本地影像或清单不可用') from exc
