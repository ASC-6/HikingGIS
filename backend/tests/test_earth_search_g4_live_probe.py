"""Offline acceptance exercises the real HTTP reader through an instrumented byte boundary."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import socket
import ssl
from struct import pack_into
import subprocess
from time import monotonic

import pytest

from scripts import earth_search_g4_live_transport as transport_module
from scripts.earth_search_g4_live_probe import (
    Batch, LocalState, Plan, Review, guarded_structure, launch, main, tool_hash,
)
from scripts.earth_search_g4_live_transport import AnonymousTransport, Deadline, DirectTls, Receipt, tls_context
from scripts.earth_search_g4_probe import ASSETS, BUCKET, CATALOGUE_HOST, ITEM_URL, KIB, MIB, Limits, ProbeError, Target, asset_target
from test_earth_search_g4_probe import item_document, tiff_metadata

NOW = datetime(2026, 11, 23, tzinfo=timezone.utc)
RUN = 'a' * 32
SECRET = 'private-object-secret'
HOST = f'{BUCKET}.s3.us-west-2.amazonaws.com'
URL = f'https://{HOST}/{SECRET}.tif'
ALLOWED = ('允许',) * 6


@pytest.fixture(autouse=True)
def forbid_live_network(monkeypatch):
    def denied(*args, **kwargs):
        pytest.fail('unexpected live socket/DNS in a Phase A test')

    for method in ('connect', 'connect_ex'):
        monkeypatch.setattr(socket.socket, method, denied)
    for method in ('getaddrinfo', 'gethostbyname', 'gethostbyname_ex', 'create_connection'):
        monkeypatch.setattr(socket, method, denied)


class Wire:
    def __init__(self, response, *, on_read=None, pending=0, extra_chunk=False):
        self.response = response
        self.cursor = 0
        self.body_at = response.index(b'\r\n\r\n') + 4
        self.on_read = on_read
        self.extra_chunk = extra_chunk
        self.pending_bytes = pending
        self.reads = []
        self.timeouts = []
        self.sent = bytearray()
        self.closed = False

    def pending(self):
        return self.pending_bytes

    def settimeout(self, timeout):
        assert timeout > 0
        self.timeouts.append(timeout)

    def send(self, data):
        self.sent.extend(data)
        return len(data)

    def recv(self, size):
        assert not self.closed
        body = self.cursor >= self.body_at
        self.reads.append((body, size))
        if self.on_read:
            self.on_read(body)
        actual = size + int(body and self.extra_chunk)
        result = self.response[self.cursor:self.cursor + actual]
        self.cursor += len(result)
        return result

    def close(self):
        self.closed = True

    @property
    def body_calls(self):
        return [size for body, size in self.reads if body]


def reply(status, headers=(), body=b''):
    lines = [f'HTTP/1.1 {status} Synthetic', *[f'{key}: {value}' for key, value in headers]]
    return ('\r\n'.join(lines) + '\r\n\r\n').encode('ascii') + body


def synthetic_item():
    result = item_document()
    for key in ASSETS:
        result['assets'][key]['href'] = f'https://{HOST}/{SECRET}-{key}.tif'
    return result


def item_wire(item=None):
    body = json.dumps(synthetic_item() if item is None else item).encode()
    return Wire(reply(200, [('Content-Type', 'application/geo+json'), ('Content-Length', len(body)),
                            ('Set-Cookie', f'ignored={SECRET}')], body))


def make_plan(**changes):
    return replace(Plan(RUN, tool_hash(), NOW + timedelta(hours=1), ('blue', 'green')), **changes)


def make_review(plan, **changes):
    return replace(Review(plan.digest(), plan.run_id, ALLOWED, NOW, 'synthetic-user-approval',
                          'synthetic-phase-b-launch', synthetic=True), **changes)


def run(tmp_path, plan, wires, *, review=None, confirm=lambda record, current: True, revoked=lambda _: False, **changes):
    hosts = []
    pending = iter(wires)

    def connect(host, deadline, timeout):
        hosts.append(host)
        deadline.remaining(timeout)
        return next(pending)

    options = dict(live=True, confirm=confirm, revoked=revoked, synthetic=True, wall=lambda: NOW,
                   store=LocalState(tmp_path, ignored=lambda path: True), connector_factory=lambda: connect)
    options.update(changes)
    outcome = launch(plan, make_review(plan) if review is None else review, **options)
    return outcome, hosts


def test_default_cli_and_untrusted_flags_construct_no_transport(capsys, monkeypatch):
    monkeypatch.setenv('HTTPS_PROXY', 'http://not-allowed.invalid/')
    monkeypatch.setenv('HIKINGGIS_CDSE_ACCESS_TOKEN', SECRET)
    assert main([]) == 0 and json.loads(capsys.readouterr().out)['remote_requests'] == 0
    assert main(['--live']) == 2 and 'BLOCKED_NOT_AUTHORIZED' in capsys.readouterr().out
    with pytest.raises(SystemExit) as err:
        main(['--approval-file', f'https://test.invalid/{SECRET}'])
    assert err.value.code == 2 and capsys.readouterr().err == 'FAIL_ARGUMENTS\n'


@pytest.mark.parametrize('condition', ['not-live', 'no-reviewer', 'unverified', 'expired', 'withdrawn', 'revoked',
                                       'wrong-run', 'bad-tool', 'wrong-digest', 'test-shaped', 'partial-c', 'partial-d',
                                       'missing-a', 'missing-b', 'missing-f', 'bad-key', 'oversized', 'no-runtime-proof'])
def test_invalid_approval_or_plan_stops_before_claim_and_factory(condition, tmp_path):
    plan = make_plan(head_keys=('blue',), range_keys=('blue',), persist=True)
    review = make_review(plan)
    options = {}
    if condition == 'not-live':
        options['live'] = False
    elif condition == 'no-reviewer':
        options['confirm'] = None
    elif condition == 'unverified':
        options['confirm'] = lambda record, current: False
    elif condition == 'expired':
        options['wall'] = lambda: NOW + timedelta(hours=2)
    elif condition == 'withdrawn':
        review = replace(review, withdrawn=True)
    elif condition == 'revoked':
        options['revoked'] = lambda _: True
    elif condition == 'wrong-run':
        review = replace(review, run_id='b' * 32)
    elif condition == 'bad-tool':
        plan = replace(plan, tool_sha256='1' * 64)
        review = make_review(plan)
    elif condition == 'wrong-digest':
        plan = replace(plan, connect_seconds=4)
    elif condition == 'test-shaped':
        options.update(synthetic=False, connector_factory=None)
    elif condition in ('partial-c', 'partial-d', 'missing-a', 'missing-b', 'missing-f'):
        decisions = list(ALLOWED)
        decisions[{'missing-a': 0, 'missing-b': 1, 'partial-c': 2, 'partial-d': 3, 'missing-f': 5}[condition]] = '未决定'
        review = replace(review, decisions=tuple(decisions))
    elif condition == 'bad-key':
        plan = replace(plan, keys=('thumbnail',))
        review = make_review(plan)
    elif condition == 'oversized':
        plan = replace(plan, requests=27)
        review = make_review(plan)
    elif condition == 'no-runtime-proof':
        options.update(synthetic=False, connector_factory=None)
        review = replace(review, synthetic=False)
    with pytest.raises(ProbeError) as err:
        run(tmp_path, plan, [], review=review, **options)
    expected = {'oversized': 'FAIL_BUDGET', 'no-runtime-proof': 'BLOCKED_TRANSPORT_UNPROVEN'}
    assert err.value.code == expected.get(condition, 'BLOCKED_NOT_AUTHORIZED')
    assert not list(tmp_path.iterdir())


def test_optional_window_remains_blocked_before_transport(tmp_path):
    plan = make_plan(range_keys=('blue',), window_keys=('blue',))
    with pytest.raises(ProbeError, match='WINDOW_BLOCKED'):
        run(tmp_path, plan, [])
    assert not list(tmp_path.iterdir())


def test_replay_denied_after_success_and_claim_across_competing_instances(tmp_path):
    plan = make_plan()
    first, hosts = run(tmp_path, plan, [item_wire()])
    assert first['status'] == 'SCOPE_COMPLETED' and len(hosts) == 1
    with pytest.raises(ProbeError, match='BLOCKED_REPLAY'):
        run(tmp_path, plan, [])
    competing = replace(plan, run_id='1' * 32)

    def attempt(_):
        try:
            LocalState(tmp_path, ignored=lambda _: True).claim(competing)
            return 'admitted'
        except ProbeError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=3) as group:
        assert list(group.map(attempt, range(3))).count('admitted') == 1
    assert not list(tmp_path.rglob('evidence.json'))


def test_b_only_on_approved_subset_and_unknown_href_left_untouched(tmp_path, monkeypatch):
    plan = make_plan(keys=('blue',))
    item = synthetic_item()
    item['assets']['red']['href'] = f'https://not-allowed.invalid/{SECRET}'
    wire = item_wire(item)
    monkeypatch.setenv('HTTPS_PROXY', 'http://not-allowed.invalid/')
    monkeypatch.setenv('NETRC', f'/some/{SECRET}')
    result, hosts = run(tmp_path, plan, [wire], review=make_review(plan, decisions=('允许', '允许', '不允许', '未决定', '不允许', '不允许')))
    assert wire.closed and hosts == ['earth-search.aws.element84.com']
    assert result['requests'] == 1 and result['status'] == 'SCOPE_COMPLETED' and result['assets'] == {'blue': 'NOT_EXECUTED'}
    emitted = bytes(wire.sent)
    assert emitted.startswith(b'GET /v1/collections/') and b'Connection: close\r\n' in emitted
    assert not any(value in emitted.lower() for value in (b'cookie:', b'authorization:', b'proxy-', b'file:'))
    assert SECRET not in json.dumps(result)


@pytest.mark.parametrize('kind', ['http', 'suffix', 'ip', 'port', 'signature', 'userinfo', 'fragment', 'walk',
                                 'unknown-bucket', 'requester-pays', 'duplicate', 'mislabel', 'grid'])
def test_target_validation_halts_before_asset_request(kind, tmp_path):
    plan = make_plan(head_keys=('blue',))
    item = synthetic_item()
    asset = item['assets']['blue']
    bad_urls = {'http': URL.replace('https:', 'http:'), 'suffix': URL.replace('.com', '.com.invalid'),
                'ip': URL.replace(HOST, '192.0.2.1'), 'port': URL.replace(HOST, HOST + ':443'),
                'signature': URL + '?X-Amz-Signature=secret', 'userinfo': URL.replace('https://', 'https://private@'),
                'fragment': URL + '#secret', 'walk': URL.replace(SECRET, '../secret'),
                'unknown-bucket': URL.replace(BUCKET, 'fake-bucket')}
    if kind in bad_urls:
        asset['href'] = bad_urls[kind]
    elif kind == 'requester-pays':
        asset['storage:requester_pays'] = True
    elif kind == 'duplicate':
        asset['href'] = item['assets']['green']['href'].replace(HOST + '/', f's3.amazonaws.com/{BUCKET}/')
    elif kind == 'mislabel':
        asset['eo:bands'] = [{'name': 'B08'}]
    else:
        asset['proj:epsg'] = 4326
    wire = item_wire(item)
    result, hosts = run(tmp_path, plan, [wire])
    assert wire.closed and len(hosts) == 1 and SECRET not in json.dumps(result)
    assert result['status'] in ('BLOCKED_HOST', 'BLOCKED_AUTH', 'FAIL_ITEM_METADATA')


def test_offline_tls_context_uses_bundle_not_environment_and_enforces_sni(monkeypatch):
    monkeypatch.setenv('SSL_CERT_FILE', 'untrusted-nonexistent.pem')
    monkeypatch.setenv('HTTPS_PROXY', 'http://unexpected.invalid/')
    context = tls_context()
    assert context.minimum_version == ssl.TLSVersion.TLSv1_2
    assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED and context.cert_store_stats()['x509_ca'] > 0
    observed = []

    class Raw:
        def settimeout(self, timeout):
            observed.append(('timeout', timeout))

        def connect(self, address):
            observed.append(('address', address))

        def do_handshake(self):
            observed.append(('tls', True))

        def selected_alpn_protocol(self):
            return 'http/1.1'

    class Context:
        check_hostname = True
        verify_mode = ssl.CERT_REQUIRED

        def wrap_socket(self, sock, *, server_hostname, do_handshake_on_connect):
            observed.append(('sni', server_hostname, do_handshake_on_connect))
            return sock

    channel = Raw()
    connect = DirectTls(resolve=lambda host, timeout: '1.1.1.1', socket_factory=lambda *args: channel, context_factory=Context)
    assert connect(HOST, Deadline(3, clock=lambda: 0), 5) is channel
    assert ('sni', HOST, False) in observed and ('address', ('1.1.1.1', 443)) in observed and ('tls', True) in observed
    assert all(event[1] <= 3 for event in observed if event[0] == 'timeout')
    Context.check_hostname = False
    with pytest.raises(ProbeError, match='FAIL_TLS_CONFIGURATION'):
        DirectTls(context_factory=Context)


def test_dns_worker_timeout_is_bounded_and_private_addresses_are_rejected(monkeypatch):
    def timeout(args, **kwargs):
        assert args[-1] == HOST and kwargs['timeout'] == 2 and kwargs['stdin'] == subprocess.DEVNULL
        raise subprocess.TimeoutExpired('hidden context', 2)

    monkeypatch.setattr(transport_module.subprocess, 'run', timeout)
    with pytest.raises(ProbeError, match='FAIL_TIMEOUT'):
        DirectTls()(HOST, Deadline(2, clock=lambda: 0), 5)
    with pytest.raises(ProbeError, match='BLOCKED_HOST'):
        DirectTls(resolve=lambda host, time: '127.0.0.1')(HOST, Deadline(2, clock=lambda: 0), 5)


def test_local_sleeping_resolver_substitute_is_stopped_without_dns(monkeypatch):
    monkeypatch.setattr(transport_module, 'DNS_PROGRAM', 'from time import sleep\nsleep(20)')
    started = monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        transport_module.resolve_host(HOST, 0.15)
    assert monotonic() - started < 5


def test_tls_handshake_failure_closes_channel_and_hides_exception():
    wire = Wire(reply(200))

    def fail_tls():
        raise ssl.SSLCertVerificationError(f'certificate mismatch {SECRET}')

    wire.do_handshake = fail_tls
    wire.connect = lambda address: None

    class Context:
        verify_mode = ssl.CERT_REQUIRED
        check_hostname = True

        def wrap_socket(self, raw, **kwargs):
            return raw

    connect = DirectTls(resolve=lambda host, timeout: '1.1.1.1', socket_factory=lambda *args: wire, context_factory=Context)
    with pytest.raises(ProbeError, match='^FAIL_NETWORK$') as failure:
        connect(HOST, Deadline(5), 5)
    assert failure.value.__suppress_context__ and wire.closed and not wire.sent and not wire.reads


@pytest.mark.parametrize('status,expected', [(200, 'FAIL_RANGE'), (302, 'BLOCKED_REDIRECT'), (307, 'BLOCKED_REDIRECT'),
    (401, 'BLOCKED_AUTH'), (403, 'BLOCKED_AUTH'), (407, 'BLOCKED_AUTH'), (404, 'FAIL_RANGE'), (416, 'FAIL_RANGE'),
    (429, 'FAIL_RATE_LIMIT'), (500, 'FAIL_UPSTREAM'), (503, 'FAIL_UPSTREAM')])
def test_refused_range_closes_before_body_without_draining_or_followup(tmp_path, status, expected):
    wire = Wire(reply(status, [('Content-Length', 4096), ('Location', f'https://invalid/{SECRET}'), ('Retry-After', 36)],
                      b'x' * 4096), pending=77)
    result, hosts = run(tmp_path, make_plan(range_keys=('blue', 'green')), [item_wire(), wire])
    ignored = result['events'][-1]
    assert result['status'] == expected and len(hosts) == 2 and wire.closed
    assert wire.body_calls == [] and ignored['body_reads'] == ignored['received_body'] == 0
    assert ignored['tls_pending_at_headers'] == 77 and result['wire_bytes'] is None
    assert SECRET not in json.dumps(result) and result['assets']['green'] == 'NOT_EXECUTED'


@pytest.mark.parametrize('headers,code', [
    ([('Content-Range', 'bytes 1-8/100'), ('Content-Length', 8)], 'FAIL_RANGE'),
    ([('Content-Range', 'bytes 0-7/7'), ('Content-Length', 8)], 'FAIL_RANGE'),
    ([('Content-Range', 'bytes 0-7/100')] * 2 + [('Content-Length', 8)], 'FAIL_RANGE'),
    ([('Content-Range', 'bytes 0-7/100'), ('Content-Length', 8), ('Content-Length', 8)], 'FAIL_LENGTH'),
    ([('Content-Range', 'bytes 0-7/100'), ('Content-Length', 9)], 'FAIL_LENGTH'),
    ([('Content-Range', 'bytes 0-7/100'), ('Transfer-Encoding', 'chunked')], 'FAIL_FRAMING'),
    ([('Content-Range', 'bytes 0-7/100'), ('Content-Length', 8), ('Transfer-Encoding', 'chunked')], 'FAIL_FRAMING'),
    ([('Content-Range', 'bytes 0-7/100'), ('Content-Length', 8), ('Content-Encoding', 'gzip')], 'FAIL_ENCODING'),
])
def test_bad_206_headers_are_rejected_at_socket_boundary(headers, code, tmp_path):
    wire = Wire(reply(206, headers, b'a' * 9))
    out, _ = run(tmp_path, make_plan(range_keys=('blue',)), [item_wire(), wire])
    assert out['status'] == code and wire.closed and wire.body_calls == []


def test_first_range_stops_for_too_short_or_overdelivered_recv(tmp_path):
    for extra, body, status in ((False, b'12', 'FAIL_LENGTH'), (True, b'123456789', 'FAIL_BUDGET')):
        subdir = tmp_path / str(extra)
        wire = Wire(reply(206, [('Content-Range', 'bytes 0-7/100'), ('Content-Length', 8)], body), extra_chunk=extra)
        out, _ = run(subdir, make_plan(range_keys=('blue',)), [item_wire(), wire])
        assert out['status'] == status and wire.closed
        event = out['events'][-1]
        assert event['received_body'] == len(body)
        assert event['accepted_body'] == (0 if extra else len(body))
        assert out['asset_body_bytes'] == len(body)


def test_head_unsupported_then_approved_ranges_and_version_consistency(tmp_path):
    plan = make_plan(head_keys=('blue',), range_keys=('blue',))
    head = Wire(reply(405, [('Content-Length', 9)], b'unwanted'))
    data = tiff_metadata()
    wires = tiff_wires(data)
    out, hosts = run(tmp_path, plan, [item_wire(), head, *wires])
    assert head.closed and not head.body_calls and b'HEAD ' in head.sent
    assert out['assets']['blue'] == 'BASE_TILED_IFD_OK' and len(hosts) == 6
    assert out['events'][1]['status'] == 'HEAD_UNSUPPORTED'
    assert all(w.closed and w.body_calls == [e['accepted_body']] for w, e in zip(wires, out['events'][2:], strict=True))

    head = Wire(reply(200, [('Content-Type', 'image/tiff'), ('Content-Length', len(data)), ('ETag', '"stable"')]))
    changed = Wire(reply(206, [('Content-Range', f'bytes 0-7/{len(data)}'), ('Content-Length', 8), ('ETag', '"different"')], data[:8]))
    out, _ = run(tmp_path / 'different', plan, [item_wire(), head, changed])
    assert out['status'] == 'FAIL_RANGE' and not changed.body_calls and changed.closed


def test_head_only_never_reads_body_or_starts_unapproved_ranges(tmp_path):
    plan = make_plan(head_keys=('blue',))
    scope = ('允许', '允许', '允许', '不允许', '未决定', '未决定')
    head = Wire(reply(200, [('Content-Type', 'image/tiff'), ('Content-Length', 100), ('Accept-Ranges', 'bytes')], b'123'))
    result, hosts = run(tmp_path, plan, [item_wire(), head], review=make_review(plan, decisions=scope))
    assert result['assets'] == {'blue': 'HEAD_OK', 'green': 'NOT_EXECUTED'} and len(hosts) == 2
    assert head.closed and not head.body_calls and b'Range:' not in head.sent
    assert result['events'][1]['object_bytes'] == 100


def test_tls_buffered_tail_is_not_drained_and_already_read_body_is_charged(tmp_path):
    wire = Wire(reply(206, [('Content-Range', 'bytes 0-7/100'), ('Content-Length', 8)], b'12345678surplus'), pending=7)
    result, _ = run(tmp_path, make_plan(range_keys=('blue',)), [item_wire(), wire])
    assert result['status'] == 'FAIL_FRAMING' and result['asset_body_bytes'] == 8
    assert wire.closed and wire.body_calls == [8] and result['events'][-1]['tls_pending_at_end'] == 7


def tiff_wires(data):
    spans = []

    def local(offset, size):
        spans.append((offset, size))
        return data[offset:offset + size]

    assert guarded_structure(local, lambda: len(data), 'blue')['result'] == 'BASE_TILED_IFD_OK'
    return [Wire(reply(206, [('Content-Type', 'image/tiff'), ('Content-Length', size),
                             ('Content-Range', f'bytes {offset}-{offset+size-1}/{len(data)}')], data[offset:offset+size]))
            for offset, size in spans]


@pytest.mark.parametrize('limits,requests', [(Limits(range_bytes=7), 26), (Limits(asset_bytes=7), 26),
                                             (Limits(all_bytes=7), 26), (Limits(), 1)])
def test_pre_request_budget_failure_preserves_socket_count(limits, requests, tmp_path):
    out, hosts = run(tmp_path, make_plan(range_keys=('blue',), limits=limits, requests=requests), [item_wire()])
    assert out['status'] == 'STRUCTURE_NOT_VERIFIED' and out['requests'] == len(hosts) == 1


def test_asset_count_and_global_bytes_across_keys_with_real_reader(tmp_path):
    plan = make_plan(range_keys=('blue', 'green'), limits=Limits(all_bytes=6, range_bytes=4))
    deadline = Deadline(10)
    wire = Wire(reply(206, [('Content-Range', 'bytes 0-3/20'), ('Content-Length', 4)], b'1234'))
    session = Batch(plan, AnonymousTransport(lambda *args: wire, deadline), deadline, True)
    assert session.exchange('range', asset_target(URL), 'blue', (0, 3)) == b'1234'
    with pytest.raises(ProbeError, match='FAIL_BUDGET'):
        session.exchange('range', asset_target(URL), 'green', (0, 3))
    assert session.ledger.requests == 1 and wire.body_calls == [4]


def test_full_26_request_and_10_mib_budget_through_low_level_boundary():
    plan = make_plan(keys=ASSETS, head_keys=ASSETS, range_keys=ASSETS)
    data = b'x' * (512 * KIB)
    deadline = Deadline(25)
    wires = [item_wire()]
    for _ in ASSETS:
        wires.append(Wire(reply(200, [('Content-Length', 16 * MIB)])))
        for part in range(4):
            lo, hi = part * len(data), (part + 1) * len(data) - 1
            wires.append(Wire(reply(206, [('Content-Range', f'bytes {lo}-{hi}/{16 * MIB}'), ('Content-Length', len(data))], data)))
    responses = iter(wires)
    batch = Batch(plan, AnonymousTransport(lambda *args: next(responses), deadline), deadline, True)
    batch.exchange('item', Target(CATALOGUE_HOST, ITEM_URL))
    for key in ASSETS:
        batch.exchange('head', asset_target(URL), key)
        for part in range(4):
            lo = part * len(data)
            batch.exchange('range', asset_target(URL), key, (lo, lo + len(data) - 1))
        assert batch.ledger.received[key] == 2 * MIB
    assert batch.ledger.requests == len(wires) == 26 and all(wire.closed for wire in wires)
    assert sum(batch.ledger.received[key] for key in ASSETS) == 10 * MIB
    assert all(max(wire.body_calls, default=0) <= transport_module.READ_BLOCK for wire in wires[1:])
    with pytest.raises(ProbeError, match='FAIL_BUDGET'):
        batch.exchange('range', asset_target(URL), 'scl', (0, 0))


def test_socket_body_chunks_are_bounded_by_block_and_exact_residual():
    size = transport_module.READ_BLOCK + 7
    wire = Wire(reply(206, [('Content-Range', f'bytes 0-{size-1}/100000'), ('Content-Length', size)], b'a' * size))
    receipt = Receipt(requested_body=size)
    AnonymousTransport(lambda *args: wire, Deadline(10)).exchange('range', asset_target(URL), receipt, requested=(0, size-1))
    assert wire.body_calls == [transport_module.READ_BLOCK, 7]
    assert receipt.accepted_body == receipt.received_body == size and wire.closed


def test_slow_drip_and_withdrawal_close_before_next_request(tmp_path):
    now = [0.0]
    plan = make_plan(range_keys=('blue', 'green'), limits=Limits(seconds=1))

    def drip(body):
        if body:
            now[0] += 1.1

    slow = Wire(reply(206, [('Content-Range', 'bytes 0-7/100'), ('Content-Length', 8)], b'12345678'), on_read=drip)
    out, hosts = run(tmp_path, plan, [item_wire(), slow], clock=lambda: now[0])
    assert out['status'] == 'FAIL_TIME_BUDGET' and len(hosts) == 2 and slow.closed
    assert out['events'][-1]['received_body'] == 8 and out['events'][-1]['accepted_body'] == 0
    assert max(slow.timeouts) <= 1
    revoked = [False]

    def revoke(body):
        if body:
            revoked[0] = True

    wire = Wire(item_wire().response, on_read=revoke)
    out, hosts = run(tmp_path / 'revoke', replace(plan, persist=True), [wire], revoked=lambda _: revoked[0])
    assert out['status'] == 'BLOCKED_NOT_AUTHORIZED' and len(hosts) == 1 and wire.closed
    assert not list(tmp_path.rglob('evidence.json'))


def test_guarded_tiff_rejects_unproven_metadata_gap_before_reading_coalesced_region():
    data = bytearray(tiff_metadata())
    # Shift the final GeoKey value region by one byte while keeping the old IFD parseable.
    count = int.from_bytes(data[8:10], 'little')
    position = 8 + 2 + (count - 1) * 12 + 8
    original = int.from_bytes(data[position:position+4], 'little')
    pack_into('<I', data, position, original + 1)
    observed = []

    def read(offset, size):
        observed.append((offset, size))
        return data[offset:offset+size]

    with pytest.raises(ProbeError, match='STRUCTURE_NOT_VERIFIED'):
        guarded_structure(read, lambda: len(data), 'blue')
    assert len(observed) == 3 and observed[0] == (0, 8)


def test_bigtiff_valid_offline_but_production_range_budget_never_expands(tmp_path):
    data = tiff_metadata(big=True)
    wires = tiff_wires(data)
    assert len(wires) == 5
    result, hosts = run(tmp_path, make_plan(range_keys=('blue',)), [item_wire(), *wires])
    assert result['status'] == 'STRUCTURE_NOT_VERIFIED' and len(hosts) == 5
    assert not wires[-1].reads and all(w.closed for w in wires[:-1])


def test_evidence_requires_f_ignores_raw_objects_and_limits_persistence(tmp_path, capsys, caplog):
    plan = make_plan(persist=True, range_keys=('blue',))
    wire = Wire(reply(200, [('Location', URL), ('ETag', f'"{SECRET}"'), ('Content-Length', 10)], b'secretdata'))
    result, _ = run(tmp_path, plan, [item_wire(), wire])
    store = LocalState(tmp_path, ignored=lambda path: True)
    file = store.folder / RUN / 'evidence.json'
    assert file.is_file() and result['status'] == 'FAIL_RANGE'
    assert SECRET not in file.read_text() + capsys.readouterr().out + caplog.text
    assert not list(tmp_path.rglob('*.tif'))
    request = dict(result, raw=SECRET, path=URL)
    request['events'][0]['response_body'] = SECRET
    with pytest.raises(ProbeError, match='BLOCKED_EVIDENCE'):
        store.evidence(plan, request)
    other = replace(plan, run_id='b'*32, evidence_bytes=1)
    with pytest.raises(ProbeError, match='FAIL_BUDGET'):
        store.evidence(other, request)
    assert not (store.folder / other.run_id).exists()
    LocalState(tmp_path, ignored=lambda path: False).evidence(replace(plan, persist=False), request)
