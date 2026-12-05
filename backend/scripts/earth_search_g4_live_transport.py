"""Direct HTTPS and bounded HTTP/1.1 exchanges for the isolated G4 runner."""
from dataclasses import dataclass, field
from hashlib import sha256
from ipaddress import ip_address
import re
import socket
import ssl
import subprocess
import sys
from time import monotonic
from urllib.parse import urlsplit

import certifi

from scripts.earth_search_g4_probe import CATALOGUE_HOST, ITEM_URL, ProbeError, Target, asset_target

READ_BLOCK = 16 * 1024
MAX_HEADERS = 32 * 1024
MAX_LINE = 4096
CONNECT_MAX = 5
READ_MAX = 10
DNS_PROGRAM = ('import socket,sys\n'
               'print(socket.getaddrinfo(sys.argv[1],443,socket.AF_INET,socket.SOCK_STREAM)[0][4][0])')


class Deadline:
    def __init__(self, seconds, *, clock=monotonic, cancelled=lambda: False):
        self.clock = clock
        self.cancelled = cancelled
        self.end = clock() + seconds

    def remaining(self, cap=90, *, until=None):
        if self.cancelled():
            raise ProbeError('BLOCKED_NOT_AUTHORIZED')
        now = self.clock()
        if now >= self.end:
            raise ProbeError('FAIL_TIME_BUDGET')
        if until is not None and now >= until:
            raise ProbeError('FAIL_TIMEOUT')
        return min(cap, self.end - now, until - now if until is not None else cap)


def tls_context():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=certifi.where())
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_alpn_protocols(['http/1.1'])
    return context


def resolve_host(host, timeout):
    # Resolve in an isolated child so a blocked platform DNS call does not hang the runner.
    result = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', DNS_PROGRAM, host],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                            timeout=timeout, check=True)
    return result.stdout.decode('ascii').strip()


class DirectTls:
    def __init__(self, *, resolve=resolve_host, socket_factory=socket.socket, context_factory=tls_context):
        self._resolve = resolve
        self._socket = socket_factory
        self._context = context_factory()
        if self._context.verify_mode != ssl.CERT_REQUIRED or not self._context.check_hostname:
            raise ProbeError('FAIL_TLS_CONFIGURATION')

    def __call__(self, host, deadline, connect_timeout):
        connect_end = deadline.clock() + deadline.remaining(connect_timeout)
        raw = channel = None
        ready = False
        try:
            address = ip_address(self._resolve(host, deadline.remaining(until=connect_end)))
            if not address.is_global or address.version != 4:
                raise ProbeError('BLOCKED_HOST')
            raw = self._socket(socket.AF_INET, socket.SOCK_STREAM)
            raw.settimeout(deadline.remaining(until=connect_end))
            raw.connect((str(address), 443))
            channel = self._context.wrap_socket(raw, server_hostname=host, do_handshake_on_connect=False)
            channel.settimeout(deadline.remaining(until=connect_end))
            channel.do_handshake()
            deadline.remaining(until=connect_end)
            if channel.selected_alpn_protocol() not in (None, 'http/1.1'):
                raise ProbeError('FAIL_FRAMING')
            ready = True
            return channel
        except (subprocess.TimeoutExpired, TimeoutError):
            deadline.remaining(until=connect_end)
            raise ProbeError('FAIL_TIMEOUT') from None
        except (OSError, ValueError, subprocess.SubprocessError):
            raise ProbeError('FAIL_NETWORK') from None
        finally:
            if not ready:
                close_channel(channel if channel is not None else raw)


def close_channel(channel):
    if channel is not None:
        try:
            channel.close()
        except OSError:
            raise ProbeError('FAIL_CLOSE') from None


@dataclass
class Receipt:
    status: int | None = None
    requested_body: int = 0
    received_body: int = 0
    accepted_body: int = 0
    rejected_chunk: int = 0
    body_reads: int = 0
    tls_pending_at_headers: int | None = None
    tls_pending_at_end: int | None = None
    length: int | None = None
    interval: tuple | None = None
    retry_after: int | None = None
    versions: dict = field(default_factory=dict, repr=False)
    body: bytearray = field(default_factory=bytearray, repr=False)


class AnonymousTransport:
    def __init__(self, connect, deadline, *, connect_timeout=CONNECT_MAX, read_timeout=READ_MAX, body_meter=None):
        self._connect = connect
        self._deadline = deadline
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._body_meter = body_meter

    def exchange(self, operation, target, receipt, *, requested=None, length=None, versions=None):
        request = request_bytes(operation, target, requested)
        channel = None
        try:
            channel = self._connect(target.host, self._deadline, self._connect_timeout)
            self._send(channel, request)
            status, headers = self._headers(channel)
            receipt.status = status
            receipt.tls_pending_at_headers = channel.pending()
            reject_status(operation, status, headers, receipt)
            if operation == 'head' and status in (405, 501):
                return
            expected = inspect_headers(operation, headers, receipt, requested, length, versions or {})
            if operation != 'head':
                self._body(channel, receipt, expected)
                receipt.tls_pending_at_end = channel.pending()
                if receipt.tls_pending_at_end:
                    raise ProbeError('FAIL_FRAMING')
            self._deadline.remaining()
        except TimeoutError:
            self._deadline.remaining()
            raise ProbeError('FAIL_TIMEOUT') from None
        except OSError:
            raise ProbeError('FAIL_NETWORK') from None
        finally:
            close_channel(channel)

    def _send(self, channel, message):
        pending = memoryview(message)
        while pending:
            channel.settimeout(self._deadline.remaining(self._read_timeout))
            size = channel.send(pending)
            if not 0 < size <= len(pending):
                raise ProbeError('FAIL_NETWORK')
            pending = pending[size:]
        self._deadline.remaining()

    def _headers(self, channel):
        # One decrypted byte at a time so the application never pulls body bytes while examining headers.
        lines, line, total = [], bytearray(), 0
        while total < MAX_HEADERS:
            channel.settimeout(self._deadline.remaining(self._read_timeout))
            byte = channel.recv(1)
            self._deadline.remaining()
            if len(byte) != 1 or len(line) == MAX_LINE:
                raise ProbeError('FAIL_FRAMING')
            total += 1
            line.extend(byte)
            if byte == b'\n':
                if not line.endswith(b'\r\n'):
                    raise ProbeError('FAIL_FRAMING')
                if line == b'\r\n':
                    return parse_headers(lines)
                lines.append(bytes(line[:-2]))
                line.clear()
        raise ProbeError('FAIL_FRAMING')

    def _body(self, channel, receipt, expected):
        while receipt.received_body < expected:
            size = min(READ_BLOCK, expected - receipt.received_body)
            channel.settimeout(self._deadline.remaining(self._read_timeout))
            receipt.body_reads += 1
            chunk = (channel.recv(size) if self._body_meter is None
                     else self._body_meter.receive(channel, size))
            receipt.received_body += len(chunk)
            if len(chunk) > size:
                receipt.rejected_chunk = len(chunk)
                raise ProbeError('FAIL_BUDGET')
            self._deadline.remaining()
            if not chunk:
                raise ProbeError('FAIL_LENGTH')
            receipt.body.extend(chunk)
            receipt.accepted_body += len(chunk)


def request_bytes(operation, target, interval):
    if operation == 'item':
        if target != Target(CATALOGUE_HOST, ITEM_URL) or interval is not None:
            raise ProbeError('BLOCKED_HOST')
    elif operation in ('head', 'range') and asset_target(target.href) == target:
        if (operation == 'range') != (interval is not None):
            raise ProbeError('FAIL_RANGE')
    else:
        raise ProbeError('BLOCKED_HOST')
    request = [f"{'HEAD' if operation == 'head' else 'GET'} {urlsplit(target.href).path} HTTP/1.1",
               f'Host: {target.host}', 'Connection: close', 'Accept-Encoding: identity']
    if interval is not None:
        first, last = interval
        if type(first) is not int or type(last) is not int or not 0 <= first <= last < 2**63:
            raise ProbeError('FAIL_RANGE')
        request.append(f'Range: bytes={first}-{last}')
    return ('\r\n'.join(request) + '\r\n\r\n').encode('ascii')


def parse_headers(lines):
    if not lines or not (status := re.fullmatch(rb'HTTP/1\.[01] ([1-5][0-9]{2})(?: [\x20-\x7e]*)?', lines[0])):
        raise ProbeError('FAIL_FRAMING')
    headers = {}
    for line in lines[1:]:
        match = re.fullmatch(rb"([!#$%&'*+.^_`|~0-9A-Za-z-]+):([\t\x20-\x7e\x80-\xff]*)", line)
        if not match:
            raise ProbeError('FAIL_FRAMING')
        name = match[1].decode('ascii').lower()
        headers.setdefault(name, []).append(match[2].decode('latin1').strip(' \t'))
    return int(status[1]), headers


def single(headers, name, error='FAIL_FRAMING'):
    values = headers.get(name, [])
    if len(values) > 1:
        raise ProbeError(error)
    return values[0] if values else None


def reject_status(operation, status, headers, receipt):
    if status in (401, 403, 407) or {'www-authenticate', 'proxy-authenticate', 'x-amz-request-charged'} & headers.keys():
        raise ProbeError('BLOCKED_AUTH')
    if 300 <= status < 400:
        raise ProbeError('BLOCKED_REDIRECT')
    if status == 429:
        retry = headers.get('retry-after', [])
        if len(retry) == 1 and re.fullmatch(r'[0-9]{1,8}', retry[0]):
            receipt.retry_after = int(retry[0])
        raise ProbeError('FAIL_RATE_LIMIT')
    if operation == 'head' and status in (405, 501):
        return
    if status >= 500:
        raise ProbeError('FAIL_UPSTREAM')
    if status != (206 if operation == 'range' else 200):
        raise ProbeError('FAIL_RANGE' if operation == 'range' else 'FAIL_HTTP')


def inspect_headers(operation, headers, receipt, requested, old_length, versions):
    if 'transfer-encoding' in headers or 'trailer' in headers:
        raise ProbeError('FAIL_FRAMING')
    if (single(headers, 'content-encoding') or '').lower() not in ('', 'identity'):
        raise ProbeError('FAIL_ENCODING')
    content_length = single(headers, 'content-length', 'FAIL_LENGTH')
    if content_length is not None and not re.fullmatch(r'[0-9]{1,19}', content_length):
        raise ProbeError('FAIL_LENGTH')
    size = int(content_length) if content_length is not None else None
    mime = (single(headers, 'content-type') or '').split(';', 1)[0].strip().lower()
    content_range = single(headers, 'content-range', 'FAIL_RANGE')
    if operation == 'item':
        if mime not in ('application/json', 'application/geo+json') or content_range is not None:
            raise ProbeError('FAIL_ITEM_METADATA')
        if size is None or not 0 < size <= receipt.requested_body:
            raise ProbeError('FAIL_LENGTH')
        return size
    if mime and mime not in ('image/tiff', 'image/geotiff', 'application/octet-stream'):
        raise ProbeError('FAIL_FRAMING')
    if operation == 'head':
        if content_range is not None or (size is not None and not 0 < size < 2**63):
            raise ProbeError('FAIL_LENGTH')
        receipt.length = size
    else:
        match = re.fullmatch(r'bytes ([0-9]{1,19})-([0-9]{1,19})/([0-9]{1,19})', content_range or '')
        if not match:
            raise ProbeError('FAIL_RANGE')
        lo, hi, total = map(int, match.groups())
        if (lo, hi) != requested or not hi < total < 2**63:
            raise ProbeError('FAIL_RANGE')
        if size != hi - lo + 1 or size > receipt.requested_body:
            raise ProbeError('FAIL_LENGTH')
        receipt.interval, receipt.length = (lo, hi), total
    if old_length is not None and receipt.length != old_length:
        raise ProbeError('FAIL_RANGE')
    for name in ('etag', 'x-amz-version-id'):
        value = single(headers, name)
        if value is not None and value != 'null':
            if len(value) > 256 or (name == 'etag' and not re.fullmatch(r'"[\x21\x23-\x7e]+"', value)):
                raise ProbeError('FAIL_FRAMING')
            receipt.versions[name] = sha256(value.encode('latin1')).hexdigest()
        if name in versions and receipt.versions.get(name) != versions[name]:
            raise ProbeError('FAIL_RANGE')
    return size
