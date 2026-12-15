import io
import json
from dataclasses import replace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.cog_entry import CHUNK, CogEntry, MockBody, QualifiedBand
from app.cog_triplet import publish_triplet
from app.sentinel_api import make_router
from test_cog_triplet import scene  # noqa: F401


ROUTE = '/api/sentinel/earth-search/cog'


def put_app(store, index, entry):
    app = FastAPI()
    app.include_router(make_router({}, store=store, imagery=index, cog_entry=entry))
    return TestClient(app)


def make_case(scene, fault=None, clock=None):  # noqa: F811
    _, store, index, args = scene
    pins = tuple(QualifiedBand(a.item_id, b, a.size_bytes, f'"fixture-{b}"', a.sha256)
                 for b, a in args['assets'].items())
    seen = []

    def mock(request):
        band = request.url.path.rsplit('/', 1)[1][:3]
        pin = next(p for p in pins if p.band == band)
        assert request.url.host == 'cog-fixture.invalid'
        assert request.headers['If-Match'] == pin.etag
        assert not {'authorization', 'cookie', 'proxy-authorization', 'range'} & set(request.headers)
        assert request.headers['Accept-Encoding'] == 'identity'
        seen.append(band)
        data = args['assets'][band].path.read_bytes()
        headers = {'Content-Length': str(pin.size_bytes), 'ETag': pin.etag}
        status = 200
        if fault == 'redirect':
            status, headers['Location'] = 302, 'https://example.invalid/'
        if fault in ('404', '412'):
            status = int(fault)
        if fault == 'length':
            headers['Content-Length'] = str(len(data) + 1)
        if fault == 'extra-body':
            data += b'x'
        if fault == 'weak-version':
            headers['ETag'] = 'W/' + pin.etag
        if fault == 'short':
            data = data[:-1]
        if fault == 'digest':
            data = bytes([data[0] ^ 1]) + data[1:]
        if fault == 'encoded':
            headers['Content-Encoding'] = 'gzip'
        if fault == 'cancel':
            assert entry.cancel(entry.active[0])['cancelled'] is True
        return httpx.Response(status, headers=headers, stream=MockBody(io.BytesIO(data)))

    def publisher(**confirmed):
        if fault == 'publish':
            raise ValueError('pin mismatch')
        return publish_triplet(store, index, rgb=args['rgb'], source=args['source'], **confirmed)

    kw = {'clock': clock} if clock else {}
    entry = CogEntry(store, catalogue=[pins], transport=httpx.MockTransport(mock), publish=publisher, **kw)
    return put_app(store, index, entry), entry, index, pins, seen


def approval(api, item='synthetic'):
    response = api.post(ROUTE + '/plan', json={'item_id': item})
    assert response.status_code == 200, response.text
    plan = response.json()
    return dict(confirmed=True, **{k: plan[k] for k in ('plan_id', 'plan_sha256', 'purpose', 'budget_bytes')})


def test_default_disabled_and_rejects_explicit_url(scene):  # noqa: F811
    _, store, index, _ = scene
    for entry in (None, CogEntry(store, transport=httpx.HTTPTransport(), publish=lambda **_: None)):
        api = put_app(store, index, entry)
        assert api.get(ROUTE + '/status').json()['mode'] == 'disabled'
        assert api.post(ROUTE + '/plan', json={'item_id': 'synthetic'}).status_code == 503
        assert api.post(ROUTE + '/plan', json={'item_id': 'synthetic', 'url': 'https://example.invalid'}).status_code == 422
        assert api.get('/api/sentinel/status').json()['download_configured'] is False


def test_exact_approval_and_one_use_registered_product(scene):  # noqa: F811
    api, entry, index, pins, seen = make_case(scene)
    assert api.get(ROUTE + '/status').json()['mode'] == 'mock'
    assert api.post(ROUTE + '/plan', json={'item_id': 'unqualified'}).status_code == 404
    assert api.post(ROUTE + '/plan', json={'item_id': 'synthetic', 'assets': []}).status_code == 422
    body = approval(api)
    for changes, code in [({'confirmed': False}, 403), ({'budget_bytes': body['budget_bytes'] - 1}, 409),
                          ({'plan_sha256': 'a' * 64}, 409), ({'purpose': 'other'}, 409)]:
        assert api.post(ROUTE + '/confirm', json={**body, **changes}).status_code == code
    assert not seen
    answer = api.post(ROUTE + '/confirm', json=body)
    assert answer.status_code == 201, answer.text
    assert seen == ['B04', 'B03', 'B02']
    row = answer.json()
    assert row['body_bytes'] == row['byte_budget'] == sum(p.size_bytes for p in pins)
    assert api.post(ROUTE + '/confirm', json=body).status_code == 409
    assert api.get(ROUTE + '/' + body['plan_id']).json()['phase'] == 'registered'
    assert api.get(ROUTE + '/' + body['plan_id']).json()['pending'] == 0
    [product] = api.get('/api/sentinel/library').json()['products']
    assert product['id'] == row['product_id'] and product['item_id'] == 'synthetic' and product['schema'] == 2
    assert product['availability'] == 'ready' and len(product['files']) == 6
    assert api.get(product['image_url']).status_code == 200
    [ledger] = (entry.store.root / 'mock-cog-ledgers').glob('*.jsonl')
    events = [json.loads(line) for line in ledger.read_text().splitlines()]
    assert events[-1]['event'] == 'REGISTERED'
    assert sum(row.get('received', 0) for row in events) == body['budget_bytes']
    assert all(0 <= row['written'] <= row['used'] <= row['used'] + row['pending'] <= row['budget']
               and row['pending'] <= CHUNK for row in events)
    assert not list((entry.store.root / '.staging').glob('cog-entry-*'))
    assert index.list()[0]['id'] == row['product_id']


@pytest.mark.parametrize(('fault', 'reason'), [
    ('404', 'HTTP_404'), ('412', 'HTTP_412'), ('length', 'LENGTH'), ('weak-version', 'VERSION'),
    ('short', 'SHORT_READ'), ('digest', 'CHECKSUM'), ('encoded', 'UNSUPPORTED_HEADERS'),
    ('cancel', 'CANCELLED'), ('redirect', 'HTTP_302'), ('extra-body', 'FIXTURE_OVERDELIVERY'),
    ('publish', None),
])
def test_stops_without_registration(scene, fault, reason):  # noqa: F811
    api, entry, index, _, seen = make_case(scene, fault)
    body = approval(api)
    response = api.post(ROUTE + '/confirm', json=body)
    assert response.status_code == 409, response.text
    detail = response.json()['detail']
    if reason is not None:
        assert detail['details']['reason'] == reason
    assert len(seen) == (3 if fault == 'publish' else 1)
    assert not index.list()
    assert api.post(ROUTE + '/confirm', json=body).status_code == 409
    assert not list((entry.store.root / '.staging').glob('cog-entry-*'))


def test_cancel_before_open_and_expiry(scene):  # noqa: F811
    time = [0]
    api, _, _, _, seen = make_case(scene, clock=lambda: time[0])
    cancelled = approval(api)
    assert api.post(f"{ROUTE}/{cancelled['plan_id']}/cancel").json()['cancelled']
    assert api.post(ROUTE + '/confirm', json=cancelled).status_code == 409
    expired = approval(api)
    time[0] = 900
    assert api.post(ROUTE + '/confirm', json=expired).status_code == 409
    assert not seen


def test_rejects_unsafe_pin_sets(scene):  # noqa: F811
    _, entry, _, pins, _ = make_case(scene)
    for invalid in (pins[1:] + pins[:1], (replace(pins[0], etag='W/"fixture"'), *pins[1:]),
                    (replace(pins[0], item_id='https://example.invalid'), *pins[1:]),
                    (replace(pins[0], sha256=pins[1].sha256), *pins[1:])):
        with pytest.raises(ValueError):
            CogEntry(entry.store, catalogue=[invalid])

@pytest.mark.parametrize(('fault', 'reason', 'used', 'pending'), [
    ('uncertain', 'IO_OR_PUBLICATION', CHUNK, 17),
    ('cancel-between', 'CANCELLED', CHUNK, 0),
])
def test_multi_chunk_shared_reservation(tmp_path, fault, reason, used, pending):
    from hashlib import sha256
    from types import SimpleNamespace

    body_data = {band: band.encode()[:2] + bytes(CHUNK + 15) for band in ('B04', 'B03', 'B02')}
    # Distinct fixture payloads without invoking raster parsing after any failure.
    body_data['B03'] = b'3' + body_data['B03'][1:]
    body_data['B02'] = b'2' + body_data['B02'][1:]
    pins = tuple(QualifiedBand('multi-chunk', band, len(data), f'"fixture-{band}"', sha256(data).hexdigest())
                 for band, data in body_data.items())
    calls = []

    class FaultReader(io.BytesIO):
        def readinto(self, buffer):
            got = super().readinto(buffer)
            if fault == 'cancel-between':
                entry.cancel(entry.active[0])
                # The acknowledged count is still charged, even when cancellation arrives during a read.
            elif len(buffer) < CHUNK:
                raise OSError('unconfirmed body count')
            return got

    def mock(req):
        calls.append(req.url.path)
        data = body_data['B04']
        return httpx.Response(200, headers={'Content-Length': str(len(data)), 'ETag': pins[0].etag},
                              stream=MockBody(FaultReader(data)))

    store = SimpleNamespace(root=tmp_path, check_disk=lambda _: None)
    entry = CogEntry(store, catalogue=[pins], transport=httpx.MockTransport(mock),
                     publish=lambda **_: pytest.fail('must not register'))
    client = FastAPI()
    from app.cog_entry import cog_entry_router
    client.include_router(cog_entry_router(store, entry), prefix='/api/sentinel')
    api = TestClient(client)
    confirmation = approval(api, 'multi-chunk')
    response = api.post(ROUTE + '/confirm', json=confirmation)
    assert response.status_code == 409
    details = response.json()['detail']['details']
    if fault == 'cancel-between':
        assert details['reason'] == reason
    assert details['body_bytes'] == used and details['pending'] == pending
    assert len(calls) == 1
    [ledger] = (tmp_path / 'mock-cog-ledgers').glob('*.jsonl')
    records = [json.loads(row) for row in ledger.read_text().splitlines()]
    assert records[-1]['reason'] == reason
    assert all(x['pending'] <= CHUNK and x['used'] + x['pending'] <= confirmation['budget_bytes'] for x in records)
    assert not list((tmp_path / '.staging').iterdir())


def test_read_history_after_restart_does_not_enable_download(scene):  # noqa: F811
    api, entry, index, _, seen = make_case(scene)
    body = approval(api)
    response = api.post(ROUTE + '/confirm', json=body)
    assert response.status_code == 201
    assert len(seen) == 3
    restarted = put_app(entry.store, index, CogEntry(entry.store))
    still = restarted.get(ROUTE + '/' + body['plan_id'])
    assert still.status_code == 200
    assert still.json() == {'phase': 'registered', 'body_bytes': response.json()['body_bytes'],
                            'pending': 0, 'attempts': 3, 'recovered': True,
                            'product_id': response.json()['product_id']}
    assert restarted.get(ROUTE + '/status').json()['public_download'] is False
    assert restarted.post(ROUTE + '/confirm', json=body).status_code == 503
    assert len(seen) == 3


def test_restart_does_not_promote_partial_or_broken_ledger(scene):  # noqa: F811
    _, store, index, _ = scene
    folder = store.root / 'https-cog-ledgers'
    folder.mkdir()
    plan = 'a' * 32
    target = folder / (plan + '.jsonl')
    start = dict(event='APPROVED', used=0, written=0, pending=0, budget=50, attempts=0)
    progress = dict(event='RESERVE', used=10, written=10, pending=20, budget=50, attempts=1)
    target.write_bytes((json.dumps(start) + '\n' + json.dumps(progress) + '\n{').encode())
    api = put_app(store, index, CogEntry(store))
    assert api.get(ROUTE + '/' + plan).json() == {
        'phase': 'unconfirmed', 'body_bytes': 10, 'pending': 20, 'attempts': 1, 'recovered': True,
    }
    progress['used'] = 60
    target.write_bytes((json.dumps(start) + '\n' + json.dumps(progress) + '\n').encode())
    assert api.get(ROUTE + '/' + plan).status_code == 503
