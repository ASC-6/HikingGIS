"""One-shot entry for a server-qualified Earth Search COG triplet."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from http.client import HTTPException as TransportHTTPError
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Event, Lock
from time import monotonic
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .cog_triplet import CogAsset
from .earth_search import error as fail

ROLES = ('B04', 'B03', 'B02')
CHUNK = 1024 * 1024
MAX_BYTES = 600 * CHUNK
PLAN_TTL_S = 900
TRANSFER_TTL_S = 300
PURPOSE = 'isolated_mock_rgb_product'
WORD = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,159}\Z')
ETAG = re.compile(r'"[A-Za-z0-9_.-]{1,159}"\Z')
DIGEST = re.compile(r'[0-9a-f]{64}\Z')


class Stop(Exception):
    pass


@dataclass(frozen=True)
class QualifiedBand:
    item_id: str
    band: str
    size_bytes: int
    etag: str
    sha256: str


class MockBody(httpx.SyncByteStream):
    """Fixture reader. Transport-generated bodies aren't accepted as verified streams."""

    def __init__(self, stream):
        self.stream = stream
        start = stream.tell()
        self.length = stream.seek(0, os.SEEK_END) - start
        stream.seek(start)

    def readinto(self, buffer):
        return self.stream.readinto(buffer)

    def __iter__(self):
        raise RuntimeError('Use the bounded MockBody.readinto API')

    def close(self):
        self.stream.close()


class SelectCog(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    item_id: str = Field(min_length=1, max_length=160)


class ConfirmCog(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    confirmed: StrictBool
    plan_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    plan_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    purpose: str = Field(max_length=64)
    budget_bytes: int = Field(ge=1, le=MAX_BYTES)


class CogEntry:
    """No browser-supplied assets, URLs, credentials, transport overrides or resumes."""

    def __init__(self, store, *, catalogue=(), transport=None, publish=None, clock=monotonic, operator_grant=None):
        self.store, self.clock = store, clock
        self.transport = transport if type(transport) is httpx.MockTransport else None
        from .cog_https import OperatorGrant

        if operator_grant is not None and (type(operator_grant) is not OperatorGrant or self.transport is not None):
            raise ValueError('Conflicting or invalid COG transport')
        self.operator_grant = operator_grant
        self.publish = publish
        self.qualified = {}
        self.plans = {}
        self.observations = {}
        self.active = None
        self.lock = Lock()
        for original in catalogue:
            assets = tuple(original)
            if (len(assets) != 3 or any(type(a) is not QualifiedBand for a in assets)
                    or tuple(a.band for a in assets) != ROLES):
                raise ValueError('Invalid qualified band roles')
            item = assets[0].item_id
            if (not isinstance(item, str) or not WORD.fullmatch(item) or item in self.qualified
                    or any(a.item_id != item or type(a.size_bytes) is not int or a.size_bytes <= 0
                           or not isinstance(a.etag, str) or not ETAG.fullmatch(a.etag)
                           or not isinstance(a.sha256, str) or not DIGEST.fullmatch(a.sha256) for a in assets)
                    or len({a.sha256 for a in assets}) != 3
                    or sum(a.size_bytes for a in assets) > MAX_BYTES):
                raise ValueError('Invalid qualified object identity, length, version or digest')
            self.qualified[item] = assets

    def status(self):
        mode = 'disabled'
        if callable(self.publish):
            if self.transport is not None:
                mode = 'mock'
            elif self.operator_grant is not None:
                mode = 'authorized_https'
        return {'mode': mode, 'public_download': mode == 'authorized_https',
                'qualified_items': sorted(self.qualified) if mode != 'disabled' else [], 'max_band_reads': 3,
                'resume': False, 'automatic_retry': False}

    def require_enabled(self):
        if self.status()['mode'] == 'disabled':
            raise fail(503, 'COG_ROUTE_DISABLED', '当前未启用 COG Mock 下载入口；不会访问外部资产。')

    def plan(self, item_id):
        self.require_enabled()
        assets = self.qualified.get(item_id)
        if assets is None:
            raise fail(404, 'COG_ITEM_UNQUALIFIED', '此 Item 未在本机授权目录中完成资格核验。')
        plan_id = uuid4().hex
        body = {'item_id': item_id, 'provider_id': 'earth-search', 'mode': self.status()['mode'],
                'purpose': PURPOSE, 'budget_bytes': sum(a.size_bytes for a in assets),
                'plan_id': plan_id, 'approval_ttl_s': PLAN_TTL_S, 'transfer_ttl_s': TRANSFER_TTL_S,
                'assets': [asdict(a) for a in assets], 'public_download': False}
        if self.operator_grant is not None:
            from .cog_https import PURPOSE as HTTPS_PURPOSE

            body.update(grant_sha256=self.operator_grant.expected_sha256, public_download=True,
                        purpose=HTTPS_PURPOSE)
        body['plan_sha256'] = sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        with self.lock:
            for key in list(self.plans):
                if self.plans[key][1] <= self.clock():
                    del self.plans[key]
            if len(self.plans) >= 16:
                raise fail(429, 'COG_PLANS_BUSY', '待确认计划已满，请取消旧计划或等待过期。')
            self.plans[plan_id] = (body, self.clock() + PLAN_TTL_S)
        return body

    def cancel(self, plan_id):
        with self.lock:
            if self.plans.pop(plan_id, None) is not None:
                return {'cancelled': True}
            if (self.active and self.active[0] == plan_id
                    and self.observations[plan_id]['phase'] not in ('registering', 'registered')):
                self.active[1].set()
                return {'cancelled': True}
        return {'cancelled': False}

    def offline_observation(self, plan_id):
        """Recover a read-only status. Ledger data never authorizes a retry."""
        if re.fullmatch(r'[0-9a-f]{32}', plan_id) is None:
            return None
        root = Path(self.store.root).resolve()
        paths = [root / folder / (plan_id + '.jsonl') for folder in ('mock-cog-ledgers', 'https-cog-ledgers')]
        existing = [p for p in paths if p.is_file() and p.resolve() == p]
        if len(existing) != 1:
            return None
        try:
            with existing[0].open('rb') as f:
                raw = f.read(2 * CHUNK + 1)
            if len(raw) > 2 * CHUNK:
                return None
            rows = raw.split(b'\n')
            has_tail = bool(rows.pop())
            if not rows or len(rows) > 5000:
                return None
            last = None
            for i, line in enumerate(rows):
                row = json.loads(line)
                if not isinstance(row, dict):
                    return None
                action = row.get('event')
                used, pending, written, budget, attempts = (
                    row.get(k) for k in ('used', 'pending', 'written', 'budget', 'attempts')
                )
                if (any(type(n) is not int for n in (used, pending, written, budget, attempts))
                        or not (0 <= written <= used <= used + pending <= budget <= MAX_BYTES and 0 <= attempts <= 3)):
                    return None
                if i == 0 and (action != 'APPROVED' or used != 0 or attempts != 0 or budget == 0):
                    return None
                if last is not None and (last['event'] in ('REGISTERED', 'STOP') or budget != last['budget']
                                         or used < last['used'] or written < last['written'] or attempts < last['attempts']):
                    return None
                last = row
        except (OSError, ValueError, RuntimeError):
            return None
        result = {'phase': 'unconfirmed', 'body_bytes': used, 'pending': pending, 'attempts': attempts,
                  'recovered': True}
        if not has_tail and action == 'REGISTERED' and attempts == 3 and used == written and pending == 0:
            product_id = last.get('product_id')
            if isinstance(product_id, str) and WORD.fullmatch(product_id):
                result.update(phase='registered', product_id=product_id)
        elif not has_tail and action == 'STOP':
            reason = last.get('reason')
            if isinstance(reason, str) and re.fullmatch(r'[A-Z0-9_]{1,50}', reason):
                result.update(phase='cancelled' if reason == 'CANCELLED' else 'failed', reason=reason)
        return result

    def observe(self, plan_id):
        with self.lock:
            observation = self.observations.get(plan_id)
            if observation is not None:
                return dict(observation)
            if plan_id in self.plans and self.plans[plan_id][1] > self.clock():
                return {'phase': 'awaiting_confirmation', 'body_bytes': 0, 'pending': 0}
        recovered = self.offline_observation(plan_id)
        if recovered is not None:
            return recovered
        self.require_enabled()
        raise fail(404, 'COG_JOB_UNKNOWN', '没有该本机读取计划或运行状态。')

    def confirm(self, body):
        self.require_enabled()
        if body.confirmed is not True:
            raise fail(403, 'COG_CONFIRMATION', '需要显式确认本次读取范围、预算和用途。')
        with self.lock:
            candidate = self.plans.get(body.plan_id)
            if candidate is None or candidate[1] <= self.clock():
                self.plans.pop(body.plan_id, None)
                raise fail(409, 'COG_PLAN_STALE', '此计划已过期、取消或使用。')
            plan = candidate[0]
            if any(getattr(body, key) != plan[key] for key in ('plan_sha256', 'purpose', 'budget_bytes')):
                raise fail(409, 'COG_PLAN_MISMATCH', '确认内容与有界计划不一致。')
            if self.active:
                raise fail(409, 'COG_JOB_ACTIVE', '已有一项 COG 读取正在运行。')
            del self.plans[body.plan_id]
            cancel = Event()
            self.active = (body.plan_id, cancel)
            if len(self.observations) >= 32:
                del self.observations[next(iter(self.observations))]
            self.observations[body.plan_id] = {'phase': 'reading', 'body_bytes': 0, 'pending': 0}
        try:
            return self.execute(plan, self.qualified[plan['item_id']], cancel, confirmation=body)
        except OSError as exc:
            raise fail(409, 'COG_LEDGER_UNAVAILABLE', '读取记录写入失败，授权已用；请先核对本机目录。') from exc
        finally:
            with self.lock:
                if self.observations[body.plan_id]['phase'] in ('reading', 'registering'):
                    self.observations[body.plan_id]['phase'] = 'unconfirmed'
                self.active = None

    @contextmanager
    def open_mock(self, asset):
        # The fixed non-resolving origin is dispatched directly to MockTransport.
        request = httpx.Request('GET', f'https://cog-fixture.invalid/{asset.item_id}/{asset.band}.tif',
                                headers={'If-Match': asset.etag, 'Accept-Encoding': 'identity'})
        response = self.transport.handle_request(request)
        try:
            headers = response.headers
            if response.status_code != 200:
                raise Stop('HTTP_' + str(response.status_code))
            if (any(k in headers for k in ('location', 'content-range', 'transfer-encoding'))
                    or headers.get_list('content-encoding') not in ([], ['identity'])):
                raise Stop('UNSUPPORTED_HEADERS')
            if headers.get_list('content-length') != [str(asset.size_bytes)]:
                raise Stop('LENGTH')
            if headers.get_list('etag') != [asset.etag]:
                raise Stop('VERSION')
            if type(response.stream) is not MockBody:
                raise Stop('UNBOUNDED_FIXTURE')
            if response.stream.length > asset.size_bytes:
                raise Stop('FIXTURE_OVERDELIVERY')
            yield response.stream.readinto
        finally:
            response.close()

    def execute(self, plan, assets, cancel, *, confirmation=None):
        cap = plan['budget_bytes']
        used = pending = written = attempts = 0
        started = self.clock()
        ledger_root = Path(self.store.root) / ('mock-cog-ledgers' if self.operator_grant is None else 'https-cog-ledgers')
        stage_root = Path(self.store.root) / '.staging'
        try:
            self.store.check_disk(2 * cap + 80 * CHUNK)
            ledger_root.mkdir(parents=True, exist_ok=True)
            stage_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise fail(409, 'COG_PRECHECK', '暂存目录或空间不可用；授权已使用，未发起读取。') from exc
        ledger_path = ledger_root / (plan['plan_id'] + '.jsonl')
        with ledger_path.open('x', encoding='ascii') as ledger:
            def event(action, **extra):
                if not 0 <= written <= used <= used + pending <= cap:
                    raise Stop('ACCOUNTING')
                row = {'event': action, 'used': used, 'pending': pending, 'written': written,
                       'budget': cap, 'attempts': attempts, **extra}
                ledger.write(json.dumps(row, separators=(',', ':'), allow_nan=False) + '\n')
                ledger.flush()
                os.fsync(ledger.fileno())
                with self.lock:
                    observed = self.observations[plan['plan_id']]
                    observed.update(body_bytes=used, pending=pending, attempts=attempts)
                    if action == 'REGISTERED':
                        observed.update(phase='registered', product_id=extra['product_id'])
                    if action == 'STOP':
                        observed.update(phase='cancelled' if extra['reason'] == 'CANCELLED' else 'failed', reason=extra['reason'])

            def check():
                if cancel.is_set():
                    raise Stop('CANCELLED')
                if self.clock() >= started + TRANSFER_TTL_S:
                    raise Stop('TIME_LIMIT')

            event('APPROVED', plan_sha256=plan['plan_sha256'], item_id=plan['item_id'],
                  purpose=plan['purpose'], mode=plan['mode'])
            try:
                with TemporaryDirectory(prefix='cog-entry-', dir=stage_root) as directory:
                    check()
                    session = (self.operator_grant.consume(plan, confirmation)
                               if self.operator_grant is not None else None)
                    verified = {}
                    for asset in assets:
                        check()
                        path = Path(directory) / (asset.band + '.tif')
                        h = sha256()
                        attempts += 1
                        event('OPEN', band=asset.band, expected=asset.size_bytes)
                        reader = (self.open_mock(asset) if session is None else session.open(
                            asset, checkpoint=check, remaining=lambda: started + TRANSFER_TTL_S - self.clock()))
                        try:
                            with reader as readinto:
                                left = asset.size_bytes
                                with path.open('xb') as target:
                                    while left:
                                        check()
                                        pending = min(left, CHUNK, cap - used)
                                        if pending <= 0:
                                            raise Stop('BUDGET')
                                        event('RESERVE', band=asset.band)
                                        buf = bytearray(pending)
                                        count = readinto(buf)
                                        if type(count) is not int or not 0 <= count <= pending:
                                            raise Stop('UNKNOWN_READ')
                                        used += count
                                        pending = 0
                                        event('READ', band=asset.band, received=count)
                                        check()
                                        if count != len(buf):
                                            raise Stop('SHORT_READ')
                                        if target.write(buf) != count:
                                            raise Stop('SHORT_WRITE')
                                        written += count
                                        left -= count
                                        h.update(buf)
                                        event('STAGED', band=asset.band)
                                    target.flush()
                                    os.fsync(target.fileno())
                                if path.stat().st_size != asset.size_bytes or h.hexdigest() != asset.sha256:
                                    raise Stop('CHECKSUM')
                            verified[asset.band] = CogAsset(path, asset.item_id, asset.band, asset.etag,
                                                           asset.size_bytes, asset.sha256)
                            event('VERIFIED', band=asset.band)
                        finally:
                            event('CLOSE', band=asset.band)
                    with self.lock:
                        check()
                        self.observations[plan['plan_id']]['phase'] = 'registering'
                    # _publish_ owns provenance, per-file re-verification and catalogue transaction.
                    event('REGISTERING')
                    product = self.publish(item_id=plan['item_id'], assets=verified)
                    event('REGISTERED', product_id=product['id'])
                    return {'status': 'registered', 'product_id': product['id'], 'attempts': attempts,
                            'body_bytes': used, 'byte_budget': cap, 'public_download': plan['public_download']}
            except Stop as exc:
                event('STOP', reason=str(exc))
                raise fail(409, 'COG_TRANSFER_STOPPED', 'COG 读取已安全停止；不会重试或登记未核验文件。',
                           reason=str(exc), attempts=attempts, body_bytes=used, pending=pending) from exc
            except HTTPException as exc:
                event('STOP', reason='PUBLICATION_REJECTED')
                raise exc
            except (OSError, ValueError, RuntimeError, httpx.HTTPError, TransportHTTPError) as exc:
                event('STOP', reason='IO_OR_PUBLICATION')
                raise fail(409, 'COG_TRANSFER_STOPPED', 'COG 暂存或登记失败；未确认读取不会继续。',
                           attempts=attempts, body_bytes=used, pending=pending) from exc


def cog_entry_router(store, entry=None):
    router = APIRouter(prefix='/earth-search/cog', tags=['earth-search-cog'])
    entry = entry if entry is not None else CogEntry(store)
    router.add_api_route('/status', entry.status, methods=['GET'])
    router.add_api_route('/{plan_id}', entry.observe, methods=['GET'])
    router.add_api_route('/{plan_id}/cancel', entry.cancel, methods=['POST'])

    @router.post('/plan')
    def preview(body: SelectCog):
        return entry.plan(body.item_id)

    @router.post('/confirm', status_code=201)
    def confirm(body: ConfirmCog):
        return entry.confirm(body)

    return router
