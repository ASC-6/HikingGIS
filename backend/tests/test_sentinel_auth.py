from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import date
import os
from threading import Event
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.sentinel_api import make_router
from app.sentinel_auth import IDENTITY, TokenService, WindowsVault
from app.sentinel_catalog import PUBLIC_AOI_ID, PUBLIC_BOUNDS
from app.sentinel_jobs import Store
from test_sentinel_workbench import TRACK, job_result, safe_zip, setup_fixture
from app.sentinel_catalog import route_aoi

FIXTURE_REFRESH = 'fixture-refresh-value'
FIXTURE_ACCESS = 'fixture-access-value'
ROTATED = 'fixture-next-refresh'


class Vault:
    def __init__(self, token=None, expires=None):
        self.value = (token, expires)
        self.revision = 1 if token else None

    def version(self):
        return self.revision

    def transaction(self):
        return nullcontext()

    def read(self):
        return self.value

    def write(self, token, expires=None):
        self.value = (token, expires)
        self.revision = (self.revision or 0) + 1


def response(successor=ROTATED):
    return httpx.Response(200, json={'access_token': FIXTURE_ACCESS, 'expires_in': 100,
                                     'refresh_token': successor, 'refresh_expires_in': 500})


def test_cdse_lifecycle_rotation_expiry_and_restart(monkeypatch):
    monkeypatch.delenv('HIKINGGIS_CDSE_ACCESS_TOKEN', raising=False)
    clock = [0]
    requests = []
    vault = Vault()

    def handler(request):
        assert str(request.url) == IDENTITY + '/token'
        data = parse_qs(request.content.decode())
        assert data['client_id'] == ['cdse-public'] and data['grant_type'] == ['refresh_token']
        requests.append(data['refresh_token'][0])
        return response()

    transport = httpx.MockTransport(handler)
    service = TokenService(vault, transport=transport, clock=lambda: clock[0], utc=lambda: clock[0])
    assert service.status()['state'] == 'unconfigured'
    vault.write(FIXTURE_REFRESH)
    assert service.status()['state'] == 'unauthenticated'
    assert service.token() == service.token() == FIXTURE_ACCESS
    assert service.status()['state'] == 'authenticated'
    first_refresh = service.status()['last_refresh_at']
    assert first_refresh and service.status()['access_usable_seconds'] == 90
    assert requests == [FIXTURE_REFRESH] and vault.value == (ROTATED, 500)
    clock[0] = 92
    assert service.status()['state'] == 'unauthenticated'
    assert service.token() == FIXTURE_ACCESS and requests[-1] == ROTATED
    assert service.status()['last_refresh_at'] != first_refresh
    restarted = TokenService(vault, transport=transport, clock=lambda: clock[0], utc=lambda: clock[0])
    assert restarted.token() == FIXTURE_ACCESS and requests == [FIXTURE_REFRESH, ROTATED, ROTATED]
    clock[0] = 1000
    with pytest.raises(HTTPException) as failure:
        restarted.token()
    assert failure.value.detail['code'] == 'CDSE_REAUTH'
    assert len(requests) == 3


def test_one_refresh_in_flight(monkeypatch):
    monkeypatch.delenv('HIKINGGIS_CDSE_ACCESS_TOKEN', raising=False)
    entered, release = Event(), Event()
    requests = []

    def handler(request):
        requests.append(request.method)
        entered.set()
        assert release.wait(3)
        return response()

    service = TokenService(Vault(FIXTURE_REFRESH), transport=httpx.MockTransport(handler))
    with ThreadPoolExecutor(6) as pool:
        futures = [pool.submit(service.token) for _ in range(6)]
        assert entered.wait(3)
        assert service.status()['state'] == 'refreshing'
        release.set()
        assert all(future.result(3) == FIXTURE_ACCESS for future in futures)
    assert requests == ['POST']


@pytest.mark.parametrize('http_status,error,state', [(400, 'invalid_grant', 'reauth_required'),
                                                     (403, 'denied', 'config_error'),
                                                     (429, 'rate', 'unavailable'), (503, 'offline', 'unavailable')])
def test_auth_failure_is_safe_and_retry_bounded(monkeypatch, caplog, http_status, error, state):
    monkeypatch.delenv('HIKINGGIS_CDSE_ACCESS_TOKEN', raising=False)
    vault = Vault(FIXTURE_REFRESH)
    calls = []

    def handler(request):
        calls.append(request.method)
        return httpx.Response(http_status, json={'error': error, 'error_description': FIXTURE_REFRESH})

    service = TokenService(vault, transport=httpx.MockTransport(handler))
    for _ in range(2):
        with pytest.raises(HTTPException) as failure:
            service.token()
        assert FIXTURE_REFRESH not in str(failure.value.detail)
        assert service.status()['state'] == state
    assert calls == ['POST'] and FIXTURE_REFRESH not in caplog.text
    if state == 'reauth_required':
        with pytest.raises(HTTPException):
            TokenService(vault, transport=service.transport).token()
        assert calls == ['POST']
        vault.write(FIXTURE_REFRESH)
        assert service.status()['state'] == 'unauthenticated'


def test_connection_requires_consent_and_does_not_return_identity(tmp_path):
    requests = []

    def handler(request):
        requests.append(request.url.path)
        if request.method == 'POST':
            return response()
        assert request.headers['authorization'] == 'Bearer ' + FIXTURE_ACCESS
        return httpx.Response(200, json={'sub': 'fixture-user', 'extra': FIXTURE_ACCESS})

    service = TokenService(Vault(FIXTURE_REFRESH), transport=httpx.MockTransport(handler))
    store = Store(tmp_path, auth=service)
    app = FastAPI()
    app.include_router(make_router({}, store=store))
    with TestClient(app) as client:
        assert client.get('/api/sentinel/status').json()['auth']['state'] == 'unauthenticated'
        assert client.post('/api/sentinel/auth/test', json={}).status_code == 403
        assert requests == []
        result = client.post('/api/sentinel/auth/test', json={'confirmed': True})
        assert result.json()['state'] == 'authenticated' and result.json()['last_success_at']
        assert 'fixture-' not in result.text and len(requests) == 2


@pytest.mark.skipif(os.name != 'nt', reason='Windows CurrentUser DPAPI')
def test_dpapi_ciphertext_and_new_service_read(tmp_path):
    vault = WindowsVault(tmp_path / 'test.dpapi')
    with vault.transaction():
        vault.write(FIXTURE_REFRESH)
    assert FIXTURE_REFRESH.encode() not in vault.path.read_bytes()
    assert WindowsVault(vault.path).read() == (FIXTURE_REFRESH, None)
    vault.path.write_bytes(b'invalid ciphertext')
    with pytest.raises(HTTPException) as failure:
        TokenService(vault).token()
    assert failure.value.detail['code'] == 'CDSE_AUTH_CONFIG'


def test_public_scope_does_not_need_or_send_track(tmp_path):
    received = []

    def provider(area, *_):
        received.extend(area['external_bounds'])
        return [], False, 0

    app = FastAPI()
    app.include_router(make_router({}, store=Store(tmp_path), search_products=provider))
    with TestClient(app) as client:
        body = {'track_id': PUBLIC_AOI_ID, 'start': '2026-10-01', 'end': '2026-10-31'}
        area = client.post('/api/sentinel/aoi', json=body).json()
        assert area['external_bounds'] == [list(PUBLIC_BOUNDS)]
        body['aoi_id'] = area['aoi_id']
        assert client.post('/api/sentinel/search', json=body).status_code == 403
        assert received == []
        result = client.post('/api/sentinel/search', json={**body, 'authorized': True}).json()
        assert result['products'] == [] and received == [PUBLIC_BOUNDS]


@pytest.mark.parametrize('status,expected', [(401, 'verified'), (403, 'failed')])
def test_download_401_refreshes_before_transfer_and_403_does_not(tmp_path, status, expected):
    archive = safe_zip()
    store, provider, _ = setup_fixture(tmp_path, archive=archive)
    attempts = []
    identity_calls = []

    def identity(_):
        identity_calls.append(1)
        payload = response().json()
        payload['access_token'] = f'{FIXTURE_ACCESS}-{len(identity_calls)}'
        return httpx.Response(200, json=payload)

    def download(request):
        attempts.append(request.headers['authorization'].split('-')[-1])
        if len(attempts) == 1:
            return httpx.Response(status)
        return httpx.Response(200, stream=httpx.ByteStream(archive),
                              headers={'Content-Length': str(len(archive))})

    store.auth = TokenService(Vault(FIXTURE_REFRESH), transport=httpx.MockTransport(identity))
    store.transport = httpx.MockTransport(download)
    area = route_aoi(TRACK, 120)
    items, _, _ = provider(area, date(2025, 1, 1), date(2025, 1, 31), 100, 0)
    try:
        job = store.schedule('download', items, area, 'test')
        result = job_result(store, job['id'])
        assert result['status'] == expected
        assert len(identity_calls) == len(attempts) == (2 if status == 401 else 1)
        if status == 401:
            assert attempts == ['1', '2'] and result['bytes_done'] == len(archive)
            before = store.raw(items[0], verify=True)[1]['sha256']
            job = store.schedule('download', items, area, 'test')
            assert job_result(store, job['id'])['status'] == 'verified'
            assert store.raw(items[0], verify=True)[1]['sha256'] == before and len(attempts) == 2
        else:
            assert result['code'] == 'CDSE_FORBIDDEN'
    finally:
        store.pool.shutdown()


def test_download_plan_disk_and_occupied_paths_fail_without_transport(monkeypatch, tmp_path):
    store, provider, _ = setup_fixture(tmp_path)
    area = route_aoi(TRACK, 120)
    items, _, _ = provider(area, date(2025, 1, 1), date(2025, 1, 31), 100, 0)
    monkeypatch.setenv('HIKINGGIS_CDSE_ACCESS_TOKEN', 'test-only')
    monkeypatch.setattr(store, 'disk', store.reserve)
    assert store.download_plan(items)['required_bytes'] == items[0]['size_bytes']
    with pytest.raises(HTTPException) as failure:
        store.schedule('download', items, area, 'test')
    assert failure.value.detail['code'] == 'DISK_SPACE'
    preexisting = tmp_path / 'raw' / items[0]['id'] / 'keep.txt'
    preexisting.parent.mkdir(parents=True)
    preexisting.write_text('historical local evidence', encoding='utf-8')
    assert store.download_plan(items)['products'][0]['occupied']
    with pytest.raises(HTTPException) as failure:
        store.schedule('download', items, area, 'test')
    assert failure.value.detail['code'] == 'RAW_OCCUPIED' and preexisting.is_file()
    assert not store.list_jobs()
