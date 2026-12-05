"""Synthetic HTTP and TLS traffic over Windows loopback, with application counters."""
import os
from pathlib import Path
import socket
import ssl
import subprocess
from tempfile import TemporaryDirectory
from time import sleep

import pytest

from g4_readiness_worker import LOOPBACK
from scripts.earth_search_g4_live_transport import AnonymousTransport, Deadline, Receipt
from scripts.earth_search_g4_probe import CATALOGUE_HOST, ITEM_URL, ProbeError, Target, asset_target
from scripts.earth_search_g4_readiness_meter import byte_observation
from test_earth_search_g4_readiness_windows import evidence, local_server

ASSET = asset_target('https://e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com/synthetic.tif')
VALID_HEADERS = b'Content-Range: bytes 0-3/20\r\nContent-Length: 4\r\n'


class Channel:
    def __init__(self, raw, *, close_error=False):
        self.raw = raw
        self.close_error = close_error

    def __getattr__(self, name):
        return getattr(self.raw, name)

    def pending(self):
        return self.raw.pending() if isinstance(self.raw, ssl.SSLSocket) else None

    def close(self):
        self.raw.close()
        if self.close_error:
            raise OSError('synthetic close error after actual close')


def connect_to(port, *, tls=None, server_name=LOOPBACK, close_error=False):
    channels = []

    def connect(host, deadline, timeout):
        assert host in (ASSET.host, CATALOGUE_HOST)
        raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            raw.settimeout(deadline.remaining(timeout))
            raw.connect((LOOPBACK, port))
            if tls:
                raw = tls.wrap_socket(raw, server_hostname=server_name, do_handshake_on_connect=False)
                raw.do_handshake()
            channel = Channel(raw, close_error=close_error)
            channels.append(channel)
            return channel
        except BaseException:
            raw.close()
            raise

    return connect, channels


def serve_bytes(response, *, stall=False, disconnect=False, tls=None):
    def send(peer):
        if tls:
            try:
                peer = tls.wrap_socket(peer, server_side=True)
            except (ssl.SSLError, ConnectionResetError):
                return 'handshake_rejected'
        with peer:
            request = bytearray()
            while not request.endswith(b'\r\n\r\n'):
                byte = peer.recv(1)
                if not byte:
                    return 'peer_closed'
                request.extend(byte)
                assert len(request) < 4096
            assert not any(header in request.lower() for header in (b'cookie:', b'authorization:', b'proxy-'))
            try:
                peer.sendall(response)
                if not disconnect:
                    if stall:
                        sleep(0.22)
                    assert peer.recv(1) == b''
            except (ConnectionResetError, BrokenPipeError, ssl.SSLEOFError):
                pass
        return 'peer_closed'

    return send


def exchange_case(name, response, *, operation='range', budget=4, stall=False, disconnect=False, close_error=False,
                  client_tls=None, server_tls=None, server_name=LOOPBACK, expected_pending=None):
    receipt = Receipt(requested_body=budget)
    result = 'SUCCESS'
    interval = (0, 3) if operation == 'range' else None
    with local_server(serve_bytes(response, stall=stall, disconnect=disconnect, tls=server_tls)) as (port, outcomes):
        connect, channels = connect_to(port, tls=client_tls, server_name=server_name, close_error=close_error)
        transport = AnonymousTransport(connect, Deadline(2), read_timeout=0.15)
        try:
            target = Target(CATALOGUE_HOST, ITEM_URL) if operation == 'item' else ASSET
            transport.exchange(operation, target, receipt, requested=interval)
        except ProbeError as error:
            result = error.code
    assert all(channel.raw.fileno() == -1 for channel in channels)
    if expected_pending is not None:
        assert receipt.tls_pending_at_headers == expected_pending
    evidence(f'transport-{name}', status=result, sockets_closed=True, loopback_accepted=1, peer=outcomes[0],
             **byte_observation(receipt, interval=interval))
    return result, receipt.body_reads, receipt.received_body


@pytest.mark.parametrize('name,status,headers,expected', [
    ('http200', 200, b'Content-Length: 8192\r\n', 'FAIL_RANGE'),
    ('missing-range', 206, b'Content-Length: 4\r\n', 'FAIL_RANGE'),
    ('shifted-range', 206, VALID_HEADERS.replace(b'0-3', b'1-4'), 'FAIL_RANGE'),
    ('out-of-bounds', 206, VALID_HEADERS.replace(b'/20', b'/3'), 'FAIL_RANGE'),
    ('length', 206, VALID_HEADERS.replace(b': 4', b': 5'), 'FAIL_LENGTH'),
    ('encoding', 206, VALID_HEADERS + b'Content-Encoding: gzip\r\n', 'FAIL_ENCODING'),
    ('chunked', 206, VALID_HEADERS + b'Transfer-Encoding: chunked\r\n', 'FAIL_FRAMING'),
    ('redirect', 302, b'Location: /must-not-follow\r\n', 'BLOCKED_REDIRECT'),
    ('unauthenticated', 401, b'', 'BLOCKED_AUTH'), ('forbidden', 403, b'', 'BLOCKED_AUTH'),
    ('missing', 404, b'', 'FAIL_RANGE'), ('unsatisfiable', 416, b'', 'FAIL_RANGE'),
    ('rate-limit', 429, b'Retry-After: 7\r\n', 'FAIL_RATE_LIMIT'),
    ('upstream', 503, b'', 'FAIL_UPSTREAM'),
    ('header-line-limit', 206, b'X: ' + b'Z' * 4500 + b'\r\n', 'FAIL_FRAMING'),
    ('header-total-limit', 206, (b'X: ' + b'Z' * 3800 + b'\r\n') * 10, 'FAIL_FRAMING'),
], ids=lambda value: 'fixture-bytes' if isinstance(value, bytes) else None)
def test_bad_http_closes_without_body_or_retry(name, status, headers, expected):
    reply = f'HTTP/1.1 {status} Fixture\r\n'.encode() + headers + b'\r\n' + b'x' * 8192
    assert exchange_case(name, reply) == (expected, 0, 0)


@pytest.mark.parametrize('status', [200, 405, 501])
def test_head_never_reads_body(status):
    reply = f'HTTP/1.1 {status} Fixture\r\nContent-Length: 20\r\n\r\n'.encode() + b'ignored'
    assert exchange_case(f'head-{status}', reply, operation='head', budget=0) == ('SUCCESS', 0, 0)


def test_local_range_caps_item_budget_and_clean_close():
    reply = b'HTTP/1.1 206 Fixture\r\n' + VALID_HEADERS + b'\r\nfour'
    assert exchange_case('partial', reply) == ('SUCCESS', 1, 4)
    assert exchange_case('response-budget', reply, budget=3) == ('FAIL_LENGTH', 0, 0)
    assert exchange_case('close-error', reply, close_error=True) == ('FAIL_CLOSE', 1, 4)
    item = b'HTTP/1.1 200 Fixture\r\nContent-Type: application/json\r\nContent-Length: 5\r\n\r\n{"x"}'
    assert exchange_case('item-budget', item, operation='item', budget=4) == ('FAIL_LENGTH', 0, 0)


def test_remote_loopback_timeout_and_eof():
    assert exchange_case('header-timeout', b'', stall=True) == ('FAIL_TIMEOUT', 0, 0)
    reply = b'HTTP/1.1 206 Fixture\r\n' + VALID_HEADERS + b'\r\n'
    assert exchange_case('body-timeout', reply, stall=True) == ('FAIL_TIMEOUT', 1, 0)
    assert exchange_case('body-eof', reply + b'xx', disconnect=True) == ('FAIL_LENGTH', 2, 2)


def test_connect_timeout_fault_stops_without_retry():
    attempts = []

    def timed_out(host, deadline, timeout):
        attempts.append(deadline.remaining(timeout))
        raise TimeoutError

    receipt = Receipt(requested_body=4)
    with pytest.raises(ProbeError, match='FAIL_TIMEOUT'):
        AnonymousTransport(timed_out, Deadline(2)).exchange('range', ASSET, receipt, requested=(0, 3))
    assert len(attempts) == 1 and receipt.body_reads == 0
    evidence('transport-connect-timeout-fault', loopback_accepted=0, attempts=1, status='FAIL_TIMEOUT')


@pytest.fixture(scope='module')
def tls_contexts():
    executable = os.environ.get('HIKINGGIS_G4_OPENSSL')
    assert executable and Path(executable).is_file(), 'Point HIKINGGIS_G4_OPENSSL at an already installed OpenSSL'
    with TemporaryDirectory(prefix='hikinggis-loopback-tls-') as folder:
        cert = str(Path(folder, 'cert.pem'))
        key = str(Path(folder, 'key.pem'))
        subprocess.run([executable, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', key, '-out', cert,
                        '-subj', '/CN=localhost', '-addext', 'subjectAltName=IP:127.0.0.1,DNS:localhost', '-days', '1'],
                       check=True, cwd=folder, capture_output=True, timeout=10)
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.minimum_version = ssl.TLSVersion.TLSv1_2
        server.load_cert_chain(cert, key)
        trusted = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        trusted.minimum_version = ssl.TLSVersion.TLSv1_2
        trusted.load_verify_locations(cert)
        untrusted = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        untrusted.minimum_version = ssl.TLSVersion.TLSv1_2
        assert trusted.check_hostname and trusted.verify_mode == ssl.CERT_REQUIRED
        yield server, trusted, untrusted


def test_tls_verification_and_prebuffered_body(tls_contexts):
    server, trusted, untrusted = tls_contexts
    reply = b'HTTP/1.1 206 Fixture\r\n' + VALID_HEADERS + b'\r\nfour'
    assert exchange_case('tls-valid', reply, client_tls=trusted, server_tls=server) == ('SUCCESS', 1, 4)
    assert exchange_case('tls-untrusted', reply, client_tls=untrusted, server_tls=server) == ('FAIL_NETWORK', 0, 0)
    assert exchange_case('tls-name', reply, client_tls=trusted, server_tls=server, server_name='wrong.invalid') == (
        'FAIL_NETWORK', 0, 0)
    whole = b'HTTP/1.1 200 Fixture\r\nContent-Length: 2048\r\n\r\n' + b'x' * 2048
    assert exchange_case('tls-http200', whole, client_tls=trusted, server_tls=server, expected_pending=2048) == (
        'FAIL_RANGE', 0, 0)
