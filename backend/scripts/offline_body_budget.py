"""Offline exercise only. No production transport, URL, resolver, or HTTP client entry point."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from http.client import HTTPException, HTTPResponse
from io import BytesIO
import json
import os
from pathlib import Path
import re
import socket


BANDS = ('B04', 'B03', 'B02')
ITEM = 'DOWNLOAD-02-SYNTHETIC'
BLOCKED = 'BLOCKED_BYTE_ACCOUNTING'
CHUNK = 128


def digest(data):
    return sha256(data).hexdigest()


def encode(data):
    return (json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode()


class Stop(Exception):
    pass


@dataclass(frozen=True)
class Asset:
    band: str
    length: int
    version: str
    sha256: str
    item: str = ITEM


def describe(blobs):
    return {b: Asset(b, len(blobs[b]), f'"synthetic-{b}-1"', digest(blobs[b])) for b in BANDS}


@dataclass(frozen=True)
class Reply:
    body: bytes
    status: int
    headers: tuple
    loopback: bool = False


def response(asset, payload, offset=0, *, loopback=False):
    headers = [('Content-Length', str(asset.length - offset)), ('ETag', asset.version)]
    if offset:
        headers.append(('Content-Range', f'bytes {offset}-{asset.length - 1}/{asset.length}'))
    return Reply(payload[offset:], 206 if offset else 200, tuple(headers), loopback)


class MemoryPeer:
    def __init__(self, wire):
        self.stream = BytesIO(wire)

    def makefile(self, mode):
        assert mode == 'rb'
        return self.stream


@contextmanager
def fixture(reply):
    """Serve one prebuilt response locally. Never take an address from the caller."""
    lines = [f'HTTP/1.1 {reply.status} Fixture', 'Connection: close']
    lines.extend(f'{key}: {value}' for key, value in reply.headers)
    data = ('\r\n'.join(lines) + '\r\n\r\n').encode('ascii') + reply.body
    if not reply.loopback:
        with HTTPResponse(MemoryPeer(data)) as stream:
            stream.begin()
            yield stream
        return
    if len(data) > 8192:
        raise Stop('FIXTURE_TOO_LARGE')
    with socket.socket(socket.AF_INET) as server, socket.socket(socket.AF_INET) as client:
        server.bind(('127.0.0.1', 0))
        server.listen(1)
        server.settimeout(3)
        client.settimeout(3)
        client.connect(server.getsockname())
        peer, _ = server.accept()
        with peer:
            peer.settimeout(3)
            peer.sendall(data)
            peer.shutdown(socket.SHUT_WR)
            with HTTPResponse(client) as stream:
                stream.begin()
                yield stream


def check_headers(stream, asset, offset, fixture_size):
    h = stream.headers
    expected_range = [f'bytes {offset}-{asset.length - 1}/{asset.length}'] if offset else []
    if stream.status != (206 if offset else 200):
        return 'UNEXPECTED_STATUS'
    if h.get_all('Content-Range', []) != expected_range:
        return 'UNSAFE_RANGE'
    if h.get_all('ETag') != [asset.version]:
        return 'VERSION_MISMATCH'
    if ('Location' in h or 'Transfer-Encoding' in h
            or h.get_all('Content-Encoding', ['identity']) != ['identity']):
        return 'UNSAFE_ENCODING_OR_REDIRECT'
    if h.get_all('Content-Length') != [str(asset.length - offset)]:
        return 'INVALID_LENGTH'
    # The fixture knows its own framing. A real client cannot rely on this oracle.
    if fixture_size > asset.length - offset:
        return 'FIXTURE_OVERDELIVERY'
    return None


def plan_for(assets):
    if set(assets) != set(BANDS):
        raise Stop('WRONG_ROLES')
    for band, a in assets.items():
        if (a.item != ITEM or a.band != band or type(a.length) is not int or a.length <= 0
                or not re.fullmatch(r'"[A-Za-z0-9._-]+"', a.version)
                or not re.fullmatch('[0-9a-f]{64}', a.sha256)):
            raise Stop('UNVERIFIED_OBJECT')
    return {b: asdict(assets[b]) for b in BANDS}


class Task:
    """One serial writer. Resume requires a separately retained checkpoint hash."""
    def __init__(self, folder, assets, limit, checkpoint=None):
        self.folder = Path(folder)
        self.path = self.folder / 'ledger.json'
        self.pin = checkpoint
        self.assets = dict(assets)
        plan = plan_for(assets)
        if type(limit) is not int or limit < 0:
            raise Stop(BLOCKED)
        if checkpoint is None:
            try:
                self.folder.mkdir(exist_ok=False)
            except FileExistsError:
                raise Stop(BLOCKED) from None
            self.s = dict(limit=limit, used=0, pending=0, stored=0, state='NEXT', plan=plan,
                          prefix={}, events=[], resumed=False, requests=0, wire_bytes=None)
            self.record('CREATE')
        else:
            try:
                raw = self.path.read_bytes()
                s = json.loads(raw)
                if (digest(raw) != checkpoint or raw != encode(s) or s['plan'] != plan
                        or s['limit'] != limit or s['pending'] != 0 or s['state'] not in
                        ('INTERRUPTED', 'CANCELLED', 'NEXT', 'RETRY_REQUIRED', 'COMPLETE')
                        or not 0 <= s['stored'] <= s['used'] <= limit
                        or sum(ev.get('received', 0) for ev in s['events']) != s['used']
                        or sum(p['bytes'] for p in s['prefix'].values()) != s['stored']):
                    raise Stop(BLOCKED)
                self.s = s
                self.verify_prefixes()
                self.record('REOPEN')
            except (OSError, TypeError, AttributeError, ValueError, KeyError):
                raise Stop(BLOCKED) from None

    def record(self, action, **info):
        s = self.s
        if not 0 <= s['stored'] <= s['used'] <= s['used'] + s['pending'] <= s['limit']:
            raise Stop(BLOCKED)
        s['events'].append(dict(action=action, pid=os.getpid(), used=s['used'], pending=s['pending'],
                                stored=s['stored'], state=s['state'], **info))
        raw = encode(s)
        tmp = self.path.with_suffix('.new')
        try:
            # Exclusive create and compare-and-swap fence stale processes. A stale .new blocks recovery.
            with tmp.open('xb') as f:
                if self.pin is not None and digest(self.path.read_bytes()) != self.pin:
                    raise Stop(BLOCKED)
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            tmp.replace(self.path)
            self.pin = digest(raw)
        except OSError:
            raise Stop(BLOCKED) from None

    def stop(self, reason):
        self.s['state'] = reason
        self.record('STOP')
        raise Stop(reason)

    def part(self, band):
        return self.folder / (band + '.tif')

    def verify_prefixes(self):
        for b in BANDS:
            path = self.part(b)
            prefix = self.s['prefix'].get(b)
            if prefix is None:
                if path.exists():
                    self.stop('PREFIX_INVALID')
                continue
            if not path.is_file() or path.is_symlink():
                self.stop('PREFIX_INVALID')
            raw = path.read_bytes()
            if (len(raw) != prefix['bytes'] or digest(raw) != prefix['sha256']
                    or len(raw) > self.assets[b].length
                    or (len(raw) == self.assets[b].length and digest(raw) != self.assets[b].sha256)):
                self.stop('PREFIX_INVALID')

    def transfer(self, band, reply, *, manual=False, interrupt=None, cancel=None, discard_once=False):
        s = self.s
        if type(reply) is not Reply or type(reply.body) is not bytes:
            raise Stop('TRANSPORT_DISABLED')
        if s['state'] != 'NEXT' and not (manual and s['state'] in
                                        ('INTERRUPTED', 'CANCELLED', 'RETRY_REQUIRED')):
            raise Stop('NO_AUTOMATIC_RESTART')
        if s['pending'] or s['plan'] != plan_for(self.assets):
            raise Stop(BLOCKED)
        self.verify_prefixes()
        offset = s['prefix'].get(band, {}).get('bytes', 0)
        target = next((b for b in BANDS if s['prefix'].get(b, {}).get('bytes', 0) < self.assets[b].length), None)
        if band != target or (offset and (not manual or s['resumed'])):
            self.stop('UNSAFE_RESUME')
        if cancel is not None and cancel.is_set():
            self.stop('CANCELLED')
        if s['used'] + sum(a.length for a in self.assets.values()) - s['stored'] > s['limit']:
            self.stop('BUDGET_EXHAUSTED')
        asset = self.assets[band]
        if offset:
            s['resumed'] = True
        s['requests'] += 1
        s['state'] = 'ACTIVE'
        self.record('OPEN', band=band, offset=offset, version=asset.version,
                    request_range=f'bytes={offset}-{asset.length - 1}' if offset else None,
                    if_range=asset.version if offset else None, status=reply.status, headers=reply.headers,
                    transport='127.0.0.1' if reply.loopback else 'memory')
        try:
            with fixture(reply) as stream:
                issue = check_headers(stream, asset, offset, len(reply.body))
                if issue:
                    self.stop(issue)
                while offset < asset.length:
                    if cancel is not None and cancel.is_set():
                        self.stop('CANCELLED')
                    n = min(CHUNK, asset.length - offset, s['limit'] - s['used'])
                    if n <= 0:
                        self.stop('BUDGET_EXHAUSTED')
                    s['pending'] = n
                    self.record('RESERVE', band=band)
                    buffer = bytearray(n)
                    got = stream.readinto(buffer)
                    if type(got) is not int or not 0 <= got <= n:
                        self.stop(BLOCKED)
                    s['used'] += got
                    s['pending'] = 0
                    self.record('READ', received=got, band=band)
                    if got != n:
                        self.stop('SHORT_READ')
                    if cancel is not None and cancel.is_set():
                        self.stop('CANCELLED')
                    if discard_once:
                        self.stop('RETRY_REQUIRED')
                    path = self.part(band)
                    with path.open('ab' if offset else 'xb') as f:
                        if f.tell() != offset:
                            self.stop('PREFIX_INVALID')
                        f.write(buffer)
                        f.flush()
                        os.fsync(f.fileno())
                    offset += got
                    s['stored'] += got
                    s['prefix'][band] = dict(bytes=offset, sha256=digest(path.read_bytes()))
                    self.record('SAVE', band=band)
                    if interrupt and offset < asset.length:
                        self.stop('INTERRUPTED')
                if s['prefix'][band]['sha256'] != asset.sha256:
                    self.stop('HASH_MISMATCH')
        except (OSError, ValueError, HTTPException):
            self.stop(BLOCKED)
        finally:
            self.record('CLOSE', band=band)
        s['state'] = 'COMPLETE' if band == BANDS[-1] else 'NEXT'
        self.record('VERIFIED', band=band)

    def verified_files(self):
        if self.s['state'] != 'COMPLETE' or self.s['pending'] or digest(self.path.read_bytes()) != self.pin:
            raise Stop('NOT_COMPLETE')
        self.verify_prefixes()
        return {b: self.part(b) for b in BANDS}
