"""All Earth Search G4 requests here are synthetic; the fixture denies network sockets."""
from copy import deepcopy
import json
import re
import socket
from struct import pack

import httpx
import pytest

from scripts.earth_search_g4_probe import (
    ASSETS, BUCKET, COLLECTION, ITEM, ITEM_URL, KIB, MIB, Limits, MockPermissions, MockProbe,
    ProbeError, asset_target, declared_grid, inspect_tiff, main,
)

HOST = f'{BUCKET}.s3.us-west-2.amazonaws.com'
PRIVATE_KEY = 'synthetic-private-key'
URL = f'https://{HOST}/{PRIVATE_KEY}/B02.tif'
AUTH = MockPermissions(item=True, head=True, range=True)


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail('socket or DNS reached in Phase A')

    for name in ('connect', 'connect_ex'):
        monkeypatch.setattr(socket.socket, name, blocked)
    for name in ('getaddrinfo', 'gethostbyname', 'gethostbyname_ex', 'create_connection'):
        monkeypatch.setattr(socket, name, blocked)


class Stream(httpx.SyncByteStream):
    def __init__(self, chunks=(), tick=None, failure=None):
        self.chunks = chunks
        self.tick = tick
        self.failure = failure
        self.opened = False
        self.closed = False

    def __iter__(self):
        self.opened = True
        for chunk in self.chunks:
            if self.tick is not None:
                self.tick()
            yield chunk
        if self.failure is not None:
            raise self.failure

    def close(self):
        self.closed = True


def item_document():
    assets = {}
    for key in ASSETS:
        shape, transform = declared_grid(key)
        assets[key] = {'href': URL, 'roles': ['data'], 'type': 'image/tiff; application=geotiff; profile=cloud-optimized',
                       'proj:epsg': 32650, 'proj:shape': shape, 'proj:transform': transform}
    assets['preview'] = {'href': 'https://example.invalid/must-not-be-used.jpg'}
    return {'type': 'Feature', 'collection': COLLECTION, 'id': ITEM, 'properties': {}, 'assets': assets}


def run_fixture(handler=None, *, permissions=AUTH, limits=Limits(), item=None, **kwargs):
    calls = []
    item_stream = Stream([json.dumps(item if item is not None else item_document()).encode()])

    def dispatch(request):
        assert not {'authorization', 'cookie', 'proxy-authorization', 'x-amz-request-payer'}.intersection(request.headers)
        assert not request.url.query
        calls.append(request)
        if str(request.url) == ITEM_URL:
            assert request.method == 'GET' and 'range' not in request.headers
            return httpx.Response(200, headers={'Content-Type': 'application/geo+json', 'Set-Cookie': 'never=persist'}, stream=item_stream)
        assert handler is not None and str(request.url) == URL
        return handler(request)

    probe = MockProbe(httpx.MockTransport(dispatch), permissions=permissions, limits=limits, **kwargs)
    return probe, calls, item_stream


def range_response(request, total, stream=None, *, chunked=False):
    start, end = map(int, re.fullmatch(r'bytes=(\d+)-(\d+)', request.headers['range']).groups())
    size = end - start + 1
    framing = {'Transfer-Encoding': 'chunked'} if chunked else {'Content-Length': str(size)}
    return httpx.Response(206, headers={'Content-Range': f'bytes {start}-{end}/{total}', **framing},
                          stream=stream if stream is not None else Stream([b'x' * size]))


def test_cli_has_no_live_transport_or_arbitrary_url(capsys):
    assert main([]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output['mode'] == 'dry-run' and output['live_requests'] == output['image_files_written'] == 0
    assert main(['--live']) == 2
    assert json.loads(capsys.readouterr().out)['status'] == 'BLOCKED_NOT_AUTHORIZED'
    with pytest.raises(SystemExit) as exc:
        main(['--url', f'{URL}?X-Amz-Signature=private'])
    assert exc.value.code == 2 and capsys.readouterr().err == 'FAIL_ARGUMENTS\n'
    with pytest.raises(ProbeError, match='BLOCKED_NETWORK'):
        MockProbe(None)


@pytest.mark.parametrize('allowed,method', [(MockPermissions(), 'item'), (MockPermissions(item=True), 'head'),
                                           (MockPermissions(item=True, head=True), 'range')])
def test_permissions_are_independent_in_mock(allowed, method):
    probe, calls, item_stream = run_fixture(permissions=allowed)
    if allowed.item:
        probe.fetch_item()
        assert item_stream.closed
    with pytest.raises(ProbeError, match='BLOCKED_NOT_AUTHORIZED'):
        if method == 'item':
            probe.fetch_item()
        elif method == 'head':
            probe.head('blue')
        else:
            probe.read_range('blue', 0, 1)
    assert len(calls) == int(allowed.item)


@pytest.mark.parametrize('url,host', [(URL, HOST), (f'https://s3.amazonaws.com/{BUCKET}/B02.tif', 's3.amazonaws.com'),
                                     (f'https://{BUCKET}.s3.amazonaws.com/dir/B02.tiff', f'{BUCKET}.s3.amazonaws.com')])
def test_bucket_is_verified_for_both_official_s3_url_forms(url, host):
    target = asset_target(url)
    assert target.host == host and url not in repr(target) and PRIVATE_KEY not in repr(target)


@pytest.mark.parametrize('url,code', [
    (URL.replace('https:', 'http:'), 'BLOCKED_HOST'), (URL + '#fragment', 'BLOCKED_HOST'),
    (URL + '?X-Amz-Signature=fixture', 'BLOCKED_AUTH'), (URL + '?', 'BLOCKED_AUTH'),
    (URL.replace('https://', 'https://user:fixture@'), 'BLOCKED_AUTH'),
    (URL.replace('amazonaws.com', 'amazonaws.com.example.invalid'), 'BLOCKED_HOST'),
    (URL.replace(BUCKET, 'other-bucket'), 'BLOCKED_HOST'),
    ('https://s3.us-west-2.amazonaws.com/other-bucket/B02.tif', 'BLOCKED_HOST'),
    (URL.replace('/B02.tif', '/../B02.tif'), 'BLOCKED_HOST'),
    (URL.replace('/B02.tif', '/%2e%2e/B02.tif'), 'BLOCKED_HOST'),
    (URL.replace(HOST, f'{HOST}:443'), 'BLOCKED_HOST'), (URL.replace('/B02.tif', '/\nB02.tif'), 'BLOCKED_HOST'),
])
def test_bad_item_href_is_rejected_before_any_mock_asset_exchange(url, code):
    item = item_document()
    item['assets']['red']['href'] = url
    probe, calls, stream = run_fixture(item=item)
    with pytest.raises(ProbeError, match=code):
        probe.fetch_item()
    assert stream.closed and len(calls) == 1
    assert url not in json.dumps(probe.summary())


@pytest.mark.parametrize('change', ['item', 'collection', 'key', 'shape', 'transform', 'type', 'crs'])
def test_catalogue_requires_exact_candidate_and_all_five_descriptors(change):
    item = item_document()
    match change:
        case 'item':
            item['id'] += '_other'
        case 'collection':
            item['collection'] += '-other'
        case 'key':
            del item['assets']['scl']
        case 'shape':
            item['assets']['scl']['proj:shape'] = [10980, 10980]
        case 'transform':
            item['assets']['scl']['proj:transform'] = [5, 0, 0, 0, -5, 5]
        case 'type':
            item['assets']['red']['type'] = 'image/jp2'
        case 'crs':
            item['assets']['scl']['proj:epsg'] = 4326
    probe, calls, stream = run_fixture(item=item)
    with pytest.raises(ProbeError, match='FAIL_ITEM_METADATA'):
        probe.fetch_item()
    assert len(calls) == 1 and stream.closed


def test_requester_pays_metadata_blocks_before_asset_exchange():
    item = item_document()
    item['assets']['scl']['storage:requester_pays'] = True
    probe, calls, stream = run_fixture(item=item)
    with pytest.raises(ProbeError, match='BLOCKED_AUTH'):
        probe.fetch_item()
    assert len(calls) == 1 and stream.closed


def test_head_headers_only_and_correct_206_without_secret_output(caplog, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    head_stream = Stream([b'body-is-not-needed'])
    data_stream = Stream([b'1234'])

    def handler(request):
        if request.method == 'HEAD':
            return httpx.Response(200, headers={'Content-Length': '100', 'Content-Type': 'image/tiff',
                                                'Accept-Ranges': 'bytes', 'ETag': '"fixture-secret"'}, stream=head_stream)
        return range_response(request, 100, data_stream)

    caplog.set_level('DEBUG')
    probe, calls, item_stream = run_fixture(handler)
    assert probe.fetch_item() == dict.fromkeys(ASSETS, HOST)
    assert probe.head('blue') == 'HEAD_OK'
    assert probe.read_range('blue', 0, 3) == b'1234'
    assert item_stream.closed and head_stream.closed and not head_stream.opened and data_stream.closed
    assert [c.method for c in calls] == ['GET', 'HEAD', 'GET']
    assert probe.events[-1]['content_range'] == [0, 3, 100]
    assert probe.summary()['asset_body_bytes'] == 4
    saved = json.dumps(probe.summary()) + caplog.text
    assert not any(value in saved for value in (PRIVATE_KEY, 'fixture-secret', 'never=persist', 'X-Amz-Signature', URL))
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('status', [405, 501])
def test_head_unsupported_allows_independently_approved_range(status):
    stream = Stream([b'no head body'])

    def handler(req):
        if req.method == 'HEAD':
            return httpx.Response(status, stream=stream)
        return range_response(req, 100)

    probe, calls, _ = run_fixture(handler)
    probe.fetch_item()
    assert probe.head('blue') == 'HEAD_UNSUPPORTED'
    assert not stream.opened and stream.closed
    assert len(probe.read_range('blue', 0, 3)) == 4 and len(calls) == 3


@pytest.mark.parametrize('status,code', [
    (200, 'FAIL_RANGE'), (301, 'BLOCKED_REDIRECT'), (307, 'BLOCKED_REDIRECT'),
    (401, 'BLOCKED_AUTH'), (403, 'BLOCKED_AUTH'), (407, 'BLOCKED_AUTH'), (404, 'FAIL_RANGE'), (416, 'FAIL_RANGE'),
    (429, 'FAIL_RATE_LIMIT'), (502, 'FAIL_UPSTREAM'), (503, 'FAIL_UPSTREAM'),
])
def test_status_failures_close_without_reading_or_retrying(status, code, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    stream = Stream([b'x' * 4096])
    probes, calls, _ = run_fixture(lambda req: httpx.Response(status, headers={
        'Location': 'https://elsewhere.invalid/?token=fixture', 'Retry-After': '30',
    }, stream=stream))
    probes.fetch_item()
    with pytest.raises(ProbeError, match=code):
        probes.read_range('blue', 0, 1)
    assert stream.closed and not stream.opened and probes.events[-1]['bytes_read'] == 0
    with pytest.raises(ProbeError, match='BLOCKED_STOPPED'):
        probes.head('green')
    assert len(calls) == 2 and not list(tmp_path.iterdir())
    assert 'elsewhere.invalid' not in json.dumps(probes.summary())
    if status == 429:
        assert probes.events[-1]['retry_after_seconds'] == 30


@pytest.mark.parametrize('headers,chunks,code,opened', [
    ({'Content-Range': 'bytes 1-4/100'}, [b'1234'], 'FAIL_RANGE', False),
    ({'Content-Range': 'bytes 0-3/3'}, [b'1234'], 'FAIL_RANGE', False),
    ({'Content-Range': 'bytes 0-3/*'}, [b'1234'], 'FAIL_RANGE', False),
    ({'Content-Length': '5'}, [b'12345'], 'FAIL_LENGTH', False),
    ({'Content-Length': '3'}, [b'123'], 'FAIL_LENGTH', False),
    ({'Content-Length': '4', 'Transfer-Encoding': 'chunked'}, [b'1234'], 'FAIL_LENGTH', False),
    ({'Content-Encoding': 'gzip'}, [b'1234'], 'FAIL_ENCODING', False),
    ({'Transfer-Encoding': 'chunked'}, [b'1234', b'5'], 'FAIL_BUDGET', True),
    ({}, [b'12'], 'FAIL_LENGTH', True),
])
def test_bad_range_or_framing_fails_and_releases_response(headers, chunks, code, opened):
    stream = Stream(chunks)
    probe, calls, _ = run_fixture(lambda req: httpx.Response(206, headers={
        'Content-Range': 'bytes 0-3/100', **headers,
    }, stream=stream))
    probe.fetch_item()
    with pytest.raises(ProbeError, match=code):
        probe.read_range('blue', 0, 3)
    assert stream.closed and stream.opened == opened and len(calls) == 2
    assert probe.events[-1]['bytes_read'] <= 4


def test_correct_chunked_range_and_changed_object_length():
    streams = []

    def handler(req):
        stream = Stream([b'12', b'34'])
        streams.append(stream)
        return range_response(req, 100 if len(streams) == 1 else 101, stream, chunked=True)

    probe, _, _ = run_fixture(handler)
    probe.fetch_item()
    assert probe.read_range('blue', 0, 3) == b'1234'
    with pytest.raises(ProbeError, match='FAIL_RANGE'):
        probe.read_range('blue', 4, 7)
    assert all(stream.closed for stream in streams) and not streams[-1].opened


def test_head_object_length_is_pinned_and_head_cannot_repeat():
    def handler(req):
        if req.method == 'HEAD':
            return httpx.Response(200, headers={'Content-Length': '100'}, stream=Stream())
        return range_response(req, 101)

    probe, _, _ = run_fixture(handler)
    probe.fetch_item()
    probe.head('blue')
    with pytest.raises(ProbeError, match='FAIL_RANGE'):
        probe.read_range('blue', 0, 3)
    probe, calls, _ = run_fixture(handler)
    probe.fetch_item()
    probe.head('blue')
    with pytest.raises(ProbeError, match='FAIL_BUDGET'):
        probe.head('blue')
    assert len(calls) == 2


def test_global_head_limit_is_checked_before_transport():
    probe, calls, _ = run_fixture(lambda req: httpx.Response(200, headers={'Content-Length': '100'}, stream=Stream()),
                                 limits=Limits(heads_total=1))
    probe.fetch_item()
    probe.head('blue')
    with pytest.raises(ProbeError, match='FAIL_BUDGET'):
        probe.head('green')
    assert len(calls) == 2


def test_prebuffered_range_is_rejected_and_no_buffer_is_returned():
    probe, calls, _ = run_fixture(lambda req: httpx.Response(206, headers={'Content-Range': 'bytes 0-1/100'}, content=b'12'))
    probe.fetch_item()
    with pytest.raises(ProbeError, match='FAIL_FRAMING'):
        probe.read_range('blue', 0, 1)
    assert len(calls) == 2 and probe.events[-1]['bytes_read'] == 0


def test_real_default_caps_2mib_per_asset_and_10mib_global_are_exercised_offline():
    probe, calls, _ = run_fixture(lambda req: range_response(req, 32 * MIB))
    probe.fetch_item()
    for key in ASSETS:
        for index in range(4):
            start = index * 512 * KIB
            assert len(probe.read_range(key, start, start + 512 * KIB - 1)) == 512 * KIB
        assert probe._asset_bytes[key] == 2 * MIB
    assert probe.summary()['asset_body_bytes'] == 10 * MIB and len(calls) == 21
    with pytest.raises(ProbeError, match='FAIL_BUDGET'):
        probe.read_range('scl', 0, 0)
    assert len(calls) == 21


@pytest.mark.parametrize('limits,keys', [(Limits(asset_bytes=5), ('blue', 'blue')),
                                        (Limits(all_bytes=5), ('blue', 'green')),
                                        (Limits(ranges_total=1), ('blue', 'green')),
                                        (Limits(ranges_per_asset=1), ('blue', 'blue'))])
def test_byte_and_request_counters_each_stop_before_transport(limits, keys):
    probe, calls, _ = run_fixture(lambda req: range_response(req, 100), limits=limits)
    probe.fetch_item()
    probe.read_range(keys[0], 0, 3)
    with pytest.raises(ProbeError, match='FAIL_BUDGET'):
        probe.read_range(keys[1], 4, 7)
    assert len(calls) == 2


def test_unapproved_budget_and_oversized_request_blocked():
    for limit in (dict(range_bytes=512 * KIB + 1), dict(item_bytes=128 * KIB + 1), dict(seconds=91)):
        with pytest.raises(ProbeError, match='FAIL_BUDGET'):
            Limits(**limit)
    probe, calls, _ = run_fixture()
    probe.fetch_item()
    with pytest.raises(ProbeError, match='FAIL_BUDGET'):
        probe.read_range('blue', 0, 512 * KIB)
    assert len(calls) == 1


def test_metadata_body_cap_and_one_request_only():
    probe, calls, item_stream = run_fixture(limits=Limits(item_bytes=100))
    with pytest.raises(ProbeError, match='FAIL_BUDGET'):
        probe.fetch_item()
    assert len(calls) == 1 and item_stream.closed and probe.events[-1]['bytes_read'] <= 100
    probe, calls, _ = run_fixture()
    probe.fetch_item()
    with pytest.raises(ProbeError, match='FAIL_BUDGET'):
        probe.fetch_item()
    assert len(calls) == 1


@pytest.mark.parametrize('failure,code', [(httpx.ReadTimeout('secret'), 'FAIL_TIMEOUT'),
                                          (httpx.ConnectError('TLS fixture secret'), 'FAIL_NETWORK')])
def test_timeouts_and_mock_tls_errors_are_closed_with_fixed_error(failure, code):
    stream = Stream(failure=failure)
    probe, calls, _ = run_fixture(lambda req: range_response(req, 100, stream))
    probe.fetch_item()
    with pytest.raises(ProbeError, match=code) as exc:
        probe.read_range('blue', 0, 1)
    assert exc.value.__suppress_context__ and stream.closed and len(calls) == 2
    assert 'secret' not in json.dumps(probe.summary())


def test_time_budget_is_checked_before_and_during_response():
    now = [0]

    def tick():
        now[0] += 91

    slow = Stream([b'1'], tick=tick)
    probe, calls, _ = run_fixture(lambda req: range_response(req, 100, slow), clock=lambda: now[0])
    probe.fetch_item()
    with pytest.raises(ProbeError, match='FAIL_TIME_BUDGET'):
        probe.read_range('blue', 0, 0)
    assert slow.closed and len(calls) == 2
    probe, calls, _ = run_fixture(clock=lambda: now[0])
    tick()
    with pytest.raises(ProbeError, match='FAIL_TIME_BUDGET'):
        probe.fetch_item()
    assert calls == []


def test_connect_timeout_has_no_retry_and_checks_explicit_timeout_configuration():
    def handler(req):
        assert req.extensions['timeout'] == dict(connect=5, read=10, write=10, pool=5)
        raise httpx.ConnectTimeout(f'secret {URL}', request=req)

    probe, calls, _ = run_fixture(handler)
    probe.fetch_item()
    with pytest.raises(ProbeError, match='^FAIL_TIMEOUT$'):
        probe.read_range('blue', 0, 1)
    assert len(calls) == 2 and PRIVATE_KEY not in json.dumps(probe.summary())


def tiff_metadata(endian='<', big=False, *, tag_override=None, bad_index=False):
    width = 10980
    block_count = ((width + 511) // 512)**2
    long_kind, long_fmt, slot = (16, 'Q', 8) if big else (4, 'I', 4)
    entries = {256: (4, 'I', [width]), 257: (4, 'I', [width]), 258: (3, 'H', [16]), 277: (3, 'H', [1]),
               322: (4, 'I', [512]), 323: (4, 'I', [512]),
               324: (long_kind, long_fmt, [16000 + 4 * i for i in range(block_count)]),
               325: (long_kind, long_fmt, [4] * block_count), 33550: (12, 'd', [10, 10, 0]),
               33922: (12, 'd', [0, 0, 0, 199980, 3100020, 0]), 34735: (3, 'H', [1, 1, 0, 1, 3072, 0, 1, 32650])}
    if tag_override:
        entries.update(deepcopy(tag_override))
    if bad_index:
        entries[324][2][1] = entries[324][2][0]
    marker = b'II' if endian == '<' else b'MM'
    prefix = marker + (pack(endian + 'HHHQ', 43, 8, 0, 16) if big else pack(endian + 'HI', 42, 8))
    count_fmt = 'Q' if big else 'H'
    directory = pack(endian + count_fmt, len(entries))
    extras = b''
    end = len(prefix) + len(directory) + len(entries) * (20 if big else 12) + slot
    for tag, (kind, fmt, vals) in sorted(entries.items()):
        data = pack(endian + fmt * len(vals), *vals)
        directory += pack(endian + ('HHQ' if big else 'HHI'), tag, kind, len(vals))
        if len(data) > slot:
            directory += pack(endian + long_fmt, end + len(extras))
            extras += data
        else:
            directory += data.ljust(slot, b'\x00')
    return (prefix + directory + bytes(slot) + extras).ljust(20000, b'\x00')


@pytest.mark.parametrize('endian,big', [('<', False), ('>', False), ('<', True)])
def test_four_mock_ranges_parse_base_tiff_or_bigtiff_without_requesting_tiles(endian, big):
    artifact = tiff_metadata(endian, big)

    def handler(req):
        start, end = map(int, req.headers['range'].removeprefix('bytes=').split('-'))
        assert end < 16000
        return range_response(req, len(artifact), Stream([artifact[start:end+1]]))

    probe, calls, _ = run_fixture(handler)
    probe.fetch_item()
    result = inspect_tiff(lambda offset, size: probe.read_range('blue', offset, offset + size - 1), len(artifact), 'blue')
    assert len(calls) == 5
    assert result['result'] == 'BASE_TILED_IFD_OK' and result['epsg'] == 32650 and result['tile_count'] == 484
    assert result['format'] == ('BigTIFF' if big else 'TIFF') and not result['overview_ifds_verified']


@pytest.mark.parametrize('change', [b'xx', 'index', 'geokey', 'shape'])
def test_invalid_tiff_signature_index_proj_or_shape_fails_closed(change):
    overrides = {'geokey': {34735: (3, 'H', [1, 1, 0, 1, 3072, 0, 1, 4326])}, 'shape': {256: (4, 'I', [7])}}
    artifact = tiff_metadata(tag_override=overrides.get(change), bad_index=change == 'index')
    if isinstance(change, bytes):
        artifact = change + artifact[2:]
    with pytest.raises(ProbeError, match='FAIL_COG'):
        inspect_tiff(lambda offset, size: artifact[offset:offset+size], len(artifact), 'blue')
