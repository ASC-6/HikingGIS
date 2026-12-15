from contextlib import ExitStack
from dataclasses import asdict
from datetime import datetime, timezone
from email.message import Message
from hashlib import sha256
import http.client
import json
import ssl
import sqlite3

import pytest

from app import cog_https as live
from app.cog_entry import ROLES, ConfirmCog, QualifiedBand, Stop

ITEM = 'S2A_T10SEG_20300102T110000_L2A'
NOW = datetime(2030, 1, 2, 11, tzinfo=timezone.utc)
BYTES = (b'one', b'two!', b'three')


@pytest.fixture(autouse=True)
def block_socket(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('unexpected real network attempt')

    monkeypatch.setattr('socket.create_connection', forbidden)


def grant(tmp_path):
    assets = [QualifiedBand(ITEM, band, len(data), f'"{band}"', sha256(data).hexdigest())
              for band, data in zip(ROLES, BYTES, strict=True)]
    rows = [asdict(a) for a in assets]
    cap = sum(a.size_bytes for a in assets)
    path = tmp_path / 'operator.json'
    path.write_text(json.dumps(dict(grant_id='1' * 32, item_id=ITEM, assets=rows, purpose=live.PURPOSE,
                                    budget_bytes=cap, not_before='2030-01-02T10:58:00Z',
                                    expires='2030-01-02T11:02:00Z')), encoding='utf-8')
    digest = sha256(path.read_bytes()).hexdigest()
    plan = dict(mode='authorized_https', provider_id='earth-search', public_download=True, assets=rows,
                grant_sha256=digest, item_id=ITEM, budget_bytes=cap, purpose=live.PURPOSE, plan_id='2' * 32)
    plan['plan_sha256'] = sha256(json.dumps(plan, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    confirmation = ConfirmCog(confirmed=True, **{k: plan[k] for k in
                                                 ('plan_id', 'plan_sha256', 'purpose', 'budget_bytes')})
    db = tmp_path / 'grants.sqlite'
    conn = sqlite3.connect(db)
    try:
        conn.execute(live.STATE_DDL)
    finally:
        conn.close()
    return assets, dict(grant_file=path, expected_sha256=digest, state_db=db,
                        plan=plan, confirmation=confirmation, now=lambda: NOW)


class Response:
    def __init__(self, asset, data, fault=None):
        self.data = data
        self.status = 302 if fault == 'redirect' else 200
        self.closed = False
        self.calls = 0
        self.headers = Message()
        self.headers['Content-Type'] = live.CONTENT_TYPE
        self.headers['Content-Length'] = str(len(data))
        self.headers['ETag'] = asset.etag
        if fault == 'duplicate_length':
            self.headers['Content-Length'] = str(len(data))
        if fault == 'version':
            self.headers.replace_header('ETag', '"changed"')
        if fault == 'compressed':
            self.headers['Content-Encoding'] = 'gzip'
        self.fault = fault

    def readinto(self, buf):
        self.calls += 1
        if self.fault == 'short':
            return 0
        buf[:] = b'x' * len(buf) if self.fault == 'hash' else self.data[:len(buf)]
        self.data = self.data[len(buf):]
        return len(buf)

    def close(self):
        self.closed = True


def fake_https(monkeypatch, assets, fault=None):
    responses = [Response(a, b, fault) for a, b in zip(assets, BYTES, strict=True)]
    calls = []
    closed = []

    class Connection:
        def __init__(self, host, port, *, timeout, context):
            assert host == live.HOST and port == 443 and timeout == 8
            assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname

        def request(self, method, path, headers):
            idx = len(calls)
            calls.append(path)
            assert method == 'GET' and path == f'/sentinel-2-c1-l2a/10/S/EG/2030/1/{ITEM}/{ROLES[idx]}.tif'
            assert headers == {'If-Match': assets[idx].etag, 'Accept-Encoding': 'identity',
                               'Connection': 'close', 'User-Agent': 'HikingGIS-Qualified-Earth-Search/1'}

        def getresponse(self):
            return responses[len(calls) - 1]

        def close(self):
            closed.append(True)

    monkeypatch.setattr(http.client, 'HTTPSConnection', Connection)
    return responses, calls, closed


def test_transport_exact_body_and_restart_replay(tmp_path, monkeypatch):
    assets, args = grant(tmp_path)
    responses, calls, closed = fake_https(monkeypatch, assets)
    session = live.load_operator_grant(**args)
    for a, expected in zip(assets, BYTES, strict=True):
        with session.open(a) as read:
            buf = bytearray(a.size_bytes)
            assert read(buf) == len(expected) and buf == expected
    assert len(calls) == len(closed) == 3 and all(r.closed and r.calls == 1 for r in responses)
    with pytest.raises(Stop, match='GRANT_ALREADY_CONSUMED'):
        live.load_operator_grant(**args)
    with pytest.raises(Stop, match='ASSET_ORDER'), session.open(assets[0]):
        pytest.fail('fourth GET')


@pytest.mark.parametrize(('fault', 'reason'), [
    ('redirect', 'HTTP_302'), ('duplicate_length', 'LENGTH'), ('version', 'VERSION'),
    ('compressed', 'UNSUPPORTED_HEADERS'), ('short', 'SHORT_READ'), ('hash', 'CHECKSUM_OR_INCOMPLETE'),
])
def test_fails_closed_no_further_band(fault, reason, tmp_path, monkeypatch):
    assets, args = grant(tmp_path)
    responses, calls, closed = fake_https(monkeypatch, assets, fault)
    session = live.load_operator_grant(**args)
    with pytest.raises(Stop, match=reason), session.open(assets[0]) as read:
        read(bytearray(assets[0].size_bytes))
    with pytest.raises(Stop, match='SESSION_STOPPED'), session.open(assets[1]):
        pytest.fail('second request')
    assert len(calls) == len(closed) == 1 and responses[0].closed
    assert responses[0].calls == int(fault in ('short', 'hash'))


@pytest.mark.parametrize('fault', ['grant_digest', 'expired', 'no_confirmation', 'plan_mutated'])
def test_grant_rejected_without_consumption_or_get(fault, tmp_path):
    _, args = grant(tmp_path)
    options = dict(args)
    expected = {'grant_digest': 'GRANT_DIGEST', 'expired': 'GRANT_TIME',
                'no_confirmation': 'EXPLICIT_CONFIRMATION', 'plan_mutated': 'CONFIRMATION_DIGEST'}
    if fault == 'grant_digest':
        options['expected_sha256'] = '0' * 64
    elif fault == 'expired':
        options['now'] = lambda: datetime(2030, 1, 2, 11, 2, tzinfo=timezone.utc)
    elif fault == 'no_confirmation':
        options['confirmation'] = args['confirmation'].model_copy(update={'confirmed': False})
    else:
        options['plan'] = {**args['plan'], 'unexpected': True}
    with pytest.raises(Stop, match=expected[fault]):
        live.load_operator_grant(**options)
    conn = sqlite3.connect(args['state_db'])
    try:
        assert conn.execute('SELECT count(*) FROM cog_https_grants').fetchone() == (0,)
    finally:
        conn.close()


def test_missing_durable_state_fails_closed(tmp_path):
    _, args = grant(tmp_path)
    args['state_db'] = tmp_path / 'missing.sqlite'
    with pytest.raises(Stop, match='GRANT_STATE_UNAVAILABLE'):
        live.load_operator_grant(**args)
    assert not args['state_db'].exists()


def test_malformed_durable_state_fails_closed(tmp_path):
    _, args = grant(tmp_path)
    conn = sqlite3.connect(args['state_db'])
    try:
        conn.execute('DROP TABLE cog_https_grants')
        conn.execute('CREATE TABLE cog_https_grants (id TEXT, digest TEXT)')
    finally:
        conn.close()
    with pytest.raises(Stop, match='GRANT_STATE_SCHEMA'):
        live.load_operator_grant(**args)


def test_reservation_overread_stopped_before_response_read(tmp_path, monkeypatch):
    assets, args = grant(tmp_path)
    responses, _, _ = fake_https(monkeypatch, assets)
    with pytest.raises(Stop, match='READ_BUDGET'), ExitStack() as stack:
        session = live.load_operator_grant(**args)
        read = stack.enter_context(session.open(assets[0]))
        read(bytearray(1 + assets[0].size_bytes))
    assert responses[0].calls == 0


@pytest.mark.parametrize('item', ['a/../b', 'https://example.invalid/a', ITEM + '?q=x', ITEM.lower()])
def test_paths_are_derived_only(item):
    with pytest.raises(Stop, match='ASSET_SCOPE'):
        live.canonical_path(item, 'B04')




@pytest.mark.parametrize('fault', [None, 'short', 'hash'])
def test_real_adapter_uses_common_api_and_ledger(fault, tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.cog_entry import CogEntry, cog_entry_router

    assets, args = grant(tmp_path)
    # Fixture times are independent of the system calendar.
    original = live.load_operator_grant
    monkeypatch.setattr(live, 'load_operator_grant', lambda **kw: original(**kw, now=lambda: NOW))
    responses, calls, _ = fake_https(monkeypatch, assets, fault)

    class Store:
        root = tmp_path

        def check_disk(self, required):
            assert required > sum(a.size_bytes for a in assets)

    publications = []

    def publish(**kw):
        publications.append(kw['item_id'])
        assert [kw['assets'][a.band].path.read_bytes() for a in assets] == list(BYTES)
        return {'id': 'registered-fixture'}

    grant_option = live.OperatorGrant(args['grant_file'], args['expected_sha256'], args['state_db'])
    store = Store()
    assert CogEntry(store, catalogue=[assets], publish=publish).status()['mode'] == 'disabled'
    app = FastAPI()
    entry = CogEntry(store, catalogue=[assets], publish=publish, operator_grant=grant_option)
    app.include_router(cog_entry_router(store, entry))
    api = TestClient(app)
    base = '/earth-search/cog'
    assert api.get(base + '/status').json()['mode'] == 'authorized_https'

    def confirm():
        preview = api.post(base + '/plan', json={'item_id': ITEM})
        assert preview.status_code == 200, preview.text
        plan = preview.json()
        data = {k: plan[k] for k in ('plan_id', 'plan_sha256', 'purpose', 'budget_bytes')}
        assert api.post(base + '/confirm', json={**data, 'confirmed': False}).status_code == 403
        return plan, api.post(base + '/confirm', json={**data, 'confirmed': True})

    plan, receipt = confirm()
    runtime_ledger = tmp_path / 'https-cog-ledgers' / (plan['plan_id'] + '.jsonl')
    entries = [json.loads(line) for line in runtime_ledger.read_text(encoding='ascii').splitlines()]
    assert all(0 <= e['written'] <= e['used'] <= e['used'] + e['pending'] <= e['budget'] for e in entries)
    assert [e['event'] for e in entries[:5]] == ['APPROVED', 'OPEN', 'RESERVE', 'READ', *(
        ['CLOSE'] if fault == 'short' else ['STAGED'])]
    assert not any((tmp_path / '.staging').iterdir())
    if fault is None:
        assert receipt.status_code == 201, receipt.text
        assert receipt.json()['body_bytes'] == sum(map(len, BYTES))
        assert entries[-1]['event'] == 'REGISTERED' and publications == [ITEM]
    else:
        assert receipt.status_code == 409 and publications == []
        assert entries[-1]['event'] == 'STOP'
        assert entries[-1]['pending'] == 0
    assert len(calls) == (3 if fault is None else 1)
    assert all(r.closed for r in responses[:len(calls)])
    _, replay = confirm()
    assert replay.status_code == 409 and 'GRANT_ALREADY_CONSUMED' in replay.text
    assert len(calls) == (3 if fault is None else 1)
