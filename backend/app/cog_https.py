"""Unwired, operator-gated HTTPS reader for one qualified Earth Search scene."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
import http.client
import json
from pathlib import Path
import re
import sqlite3
import socket
import ssl
from threading import Event, Thread

from .cog_entry import CHUNK, DIGEST, ETAG, MAX_BYTES, ROLES, ConfirmCog, QualifiedBand, Stop

HOST = 'e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com'
CONTENT_TYPE = 'image/tiff; application=geotiff; profile=cloud-optimized'
PURPOSE = 'isolated_authorized_earth_search_cog'
ITEM = re.compile(r'S2[ABC]_T(0[1-9]|[1-5][0-9]|60)([C-HJ-NP-X])([A-HJ-NP-Z]{2})_(\d{8}T\d{6})_L2A\Z')
UTC = timezone.utc
STATE_DDL = 'CREATE TABLE cog_https_grants (id TEXT PRIMARY KEY, digest TEXT UNIQUE NOT NULL)'
FIELDS = {'grant_id', 'item_id', 'assets', 'purpose', 'budget_bytes', 'not_before', 'expires'}


def require(ok, code):
    if not ok:
        raise Stop(code)


def canonical_path(item, band):
    match = ITEM.fullmatch(item)
    require(match is not None and band in ROLES, 'ASSET_SCOPE')
    zone, lat, square, timestamp = match.groups()
    try:
        day = datetime.strptime(timestamp, '%Y%m%dT%H%M%S')
    except ValueError as exc:
        raise Stop('ASSET_SCOPE') from exc
    return f'/sentinel-2-c1-l2a/{int(zone)}/{lat}/{square}/{day.year}/{day.month}/{item}/{band}.tif'


def _time(value):
    try:
        return datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=UTC)
    except (ValueError, TypeError) as exc:
        raise Stop('GRANT_TIME') from exc


def _unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'GRANT_DUPLICATE_FIELD')
        result[key] = value
    return result


def _default_connection():
    context = ssl.create_default_context()
    require(context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED, 'TLS')
    return http.client.HTTPSConnection(HOST, 443, timeout=8, context=context)


def _consume_once(db, grant_id, digest):
    # SQLite's FULL synchronous commit precedes any eligible socket creation.
    # The operator must keep this stable per-installation state, including backups.
    conn = sqlite3.connect(Path(db).resolve().as_uri() + '?mode=rw', uri=True, timeout=3, isolation_level=None)
    try:
        conn.execute('PRAGMA synchronous=FULL')
        conn.execute('BEGIN IMMEDIATE')
        schema = conn.execute('SELECT type, sql FROM sqlite_schema WHERE name=? OR (tbl_name=? AND type=?)',
                              ('cog_https_grants', 'cog_https_grants', 'trigger')).fetchall()
        require(schema == [('table', STATE_DDL)], 'GRANT_STATE_SCHEMA')
        try:
            conn.execute('INSERT INTO cog_https_grants VALUES (?, ?)', (grant_id, digest))
        except sqlite3.IntegrityError as exc:
            raise Stop('GRANT_ALREADY_CONSUMED') from exc
        conn.execute('COMMIT')
    finally:
        conn.close()


@dataclass(frozen=True)
class OperatorGrant:
    grant_file: Path
    expected_sha256: str
    state_db: Path

    def consume(self, plan, confirmation):
        return load_operator_grant(grant_file=self.grant_file, expected_sha256=self.expected_sha256,
                                   state_db=self.state_db, plan=plan, confirmation=confirmation)


def load_operator_grant(*, grant_file, expected_sha256, state_db, plan, confirmation, now=None):
    """Explicit caller-only setup. No environment, HTTP route or default auto-discovery.

    Grant file and digest are independently operator supplied. Use OS ACLs on both
    the grant and durable state; an OS account with write access can reset state.
    State must already contain the operator-provisioned cog_https_grants table.
    Missing state fails closed. Never restore an old copy as active grant state.
    The plan must be reconstructed on the server, never accepted verbatim from UI.
    """
    require(isinstance(expected_sha256, str) and DIGEST.fullmatch(expected_sha256), 'GRANT_DIGEST')
    with Path(grant_file).open('rb') as source:
        raw = source.read(8193)
    require(len(raw) <= 8192 and sha256(raw).hexdigest() == expected_sha256, 'GRANT_DIGEST')
    try:
        grant = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, UnicodeError) as exc:
        raise Stop('GRANT_FORMAT') from exc
    require(isinstance(grant, dict) and set(grant) == FIELDS, 'GRANT_FORMAT')
    grant_id, purpose, cap, item = (grant[k] for k in ['grant_id', 'purpose', 'budget_bytes', 'item_id'])
    require(isinstance(grant_id, str) and re.fullmatch(r'[0-9a-f]{32}', grant_id), 'GRANT_ID')
    require(purpose == PURPOSE and type(cap) is int and 0 < cap <= MAX_BYTES, 'GRANT_BUDGET')
    require(isinstance(item, str), 'ASSET_SCOPE')
    bands = grant['assets']
    require(isinstance(bands, list) and len(bands) == 3, 'ASSET_SCOPE')
    assets = []
    for band, row in zip(ROLES, bands, strict=True):
        canonical_path(item, band)
        require(isinstance(row, dict) and set(row) == {'item_id', 'band', 'size_bytes', 'etag', 'sha256'},
                'ASSET_SCOPE')
        a = QualifiedBand(**row)
        require(a.item_id == item and a.band == band and type(a.size_bytes) is int and a.size_bytes > 0
                and isinstance(a.etag, str) and ETAG.fullmatch(a.etag)
                and isinstance(a.sha256, str) and DIGEST.fullmatch(a.sha256), 'ASSET_SCOPE')
        assets.append(a)
    require(sum(a.size_bytes for a in assets) == cap and len({a.sha256 for a in assets}) == 3, 'GRANT_BUDGET')
    start, expiry = _time(grant['not_before']), _time(grant['expires'])
    clock = now if now is not None else lambda: datetime.now(UTC)
    require(start <= clock() < expiry and 0 < (expiry - start).total_seconds() <= 900, 'GRANT_TIME')
    require(type(confirmation) is ConfirmCog and confirmation.confirmed is True, 'EXPLICIT_CONFIRMATION')
    require(plan.get('mode') == 'authorized_https' and plan.get('provider_id') == 'earth-search'
            and plan.get('public_download') is True
            and plan.get('grant_sha256') == expected_sha256 and plan.get('item_id') == item
            and plan.get('assets') == [asdict(a) for a in assets]
            and plan.get('budget_bytes') == cap and plan.get('purpose') == purpose
            and all(getattr(confirmation, key) == plan.get(key)
                    for key in ('plan_id', 'plan_sha256', 'budget_bytes', 'purpose')), 'CONFIRMATION_SCOPE')
    plan_body = {k: v for k, v in plan.items() if k != 'plan_sha256'}
    require(sha256(json.dumps(plan_body, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
            == confirmation.plan_sha256, 'CONFIRMATION_DIGEST')
    try:
        _consume_once(state_db, grant_id, expected_sha256)
    except sqlite3.Error as exc:
        raise Stop('GRANT_STATE_UNAVAILABLE') from exc
    return _Session(tuple(assets), expiry, clock)


class _Session:
    def __init__(self, assets, expiry, clock):
        self._assets, self._expiry, self._clock = assets, expiry, clock
        self._attempts = 0
        self._remaining = sum(a.size_bytes for a in assets)
        self._reading = self._stopped = False

    def _check(self):
        require(not self._stopped and self._clock() < self._expiry, 'SESSION_STOPPED')

    @contextmanager
    def open(self, asset, *, checkpoint=None, remaining=None):
        self._check()
        require(not self._reading and self._attempts < len(self._assets)
                and self._assets[self._attempts] == asset, 'ASSET_ORDER')
        self._attempts += 1
        attempt = self._attempts
        self._reading = True
        connection = response = worker = None
        halted = Event()

        def interrupt(sock):
            # Own this socket only. A body or header read can otherwise remain
            # blocked while the peer sends just enough bytes to avoid idle timeout.
            while not halted.is_set():
                delay = remaining()
                try:
                    checkpoint()
                except Stop:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return
                halted.wait(min(.05, max(.001, delay)))

        try:
            connection = _default_connection()
            connection.request('GET', canonical_path(asset.item_id, asset.band), headers={
                'If-Match': asset.etag, 'Accept-Encoding': 'identity', 'Connection': 'close',
                'User-Agent': 'HikingGIS-Qualified-Earth-Search/1'
            })
            if checkpoint is not None:
                checkpoint()
                sock = getattr(connection, 'sock', None)
                if sock is not None:
                    # HTTPConnection can detach its socket on Connection: close.
                    # Hold the original object until the response is closed.
                    worker = Thread(target=interrupt, args=(sock,), name='cog-read-deadline', daemon=True)
                    worker.start()
            response = connection.getresponse()
            if checkpoint is not None:
                checkpoint()
            require(response.status == 200, 'HTTP_' + str(response.status))
            headers = response.headers
            require(not any(headers.get_all(k) for k in ('Location', 'Content-Range', 'Transfer-Encoding'))
                    and headers.get_all('Content-Encoding', ['identity']) == ['identity'], 'UNSUPPORTED_HEADERS')
            require(headers.get_all('Content-Type') == [CONTENT_TYPE], 'CONTENT_TYPE')
            require(headers.get_all('Content-Length') == [str(asset.size_bytes)], 'LENGTH')
            require(headers.get_all('ETag') == [asset.etag], 'VERSION')
            left, digest = asset.size_bytes, sha256()

            def readinto(buffer):
                nonlocal left
                self._check()
                require(self._reading and self._attempts == attempt
                        and 0 < len(buffer) <= min(left, CHUNK, self._remaining),
                        'READ_BUDGET')
                # Caller fsyncs the shared reservation ledger before this read. Never
                # return partially known bytes as an unreserved second read.
                count = response.readinto(buffer)
                require(type(count) is int and 0 <= count <= len(buffer), 'UNKNOWN_READ')
                self._remaining -= count
                left -= count
                digest.update(memoryview(buffer)[:count])
                if count != len(buffer):
                    self._stopped = True
                return count

            yield readinto
            require(not self._stopped, 'SHORT_READ')
            self._check()
            require(left == 0 and digest.hexdigest() == asset.sha256, 'CHECKSUM_OR_INCOMPLETE')
        except BaseException as exc:
            self._stopped = True
            if checkpoint is not None and isinstance(exc, (OSError, ValueError, http.client.HTTPException)):
                checkpoint()
            raise
        finally:
            halted.set()
            if worker is not None:
                worker.join()
            self._reading = False
            try:
                if response is not None:
                    response.close()
            finally:
                if connection is not None:
                    connection.close()
