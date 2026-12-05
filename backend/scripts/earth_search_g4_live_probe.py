"""Standalone G4 runner. The CLI cannot supply independent user confirmation."""
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from struct import Struct
import subprocess
from time import monotonic
from urllib.parse import urlsplit

from scripts.earth_search_g4_live_transport import AnonymousTransport, Deadline, Receipt
from scripts.earth_search_g4_probe import (
    ASSETS, BUCKET, CATALOGUE_HOST, COLLECTION, ITEM, ITEM_URL, MAX_MEMORY, MIB, TIFF_FIELDS, TIFF_TYPES,
    Limits, ProbeError, SafeArgumentParser, Target, asset_target, declared_grid, inspect_tiff,
)

VERSION = '2.12.4'
BANDS = dict(zip(ASSETS, ('B02', 'B03', 'B04', 'B08', 'SCL'), strict=True))
RUN_ID = re.compile(r'[a-f0-9]{32}')
DECISIONS = {'允许', '不允许', '未决定'}


def tool_hash():
    checksum = sha256()
    for name in ('earth_search_g4_live_probe.py', 'earth_search_g4_live_transport.py', 'earth_search_g4_probe.py'):
        checksum.update(name.encode('ascii') + b'\0')
        checksum.update(Path(__file__).with_name(name).read_bytes())
    return checksum.hexdigest()


@dataclass(frozen=True)
class Plan:
    run_id: str
    tool_sha256: str
    expires: datetime
    keys: tuple
    head_keys: tuple = ()
    range_keys: tuple = ()
    window_keys: tuple = ()
    persist: bool = False
    limits: Limits = field(default_factory=Limits)
    requests: int = 26
    connect_seconds: int = 5
    read_seconds: int = 10
    evidence_bytes: int = MIB
    working_bytes: int = MAX_MEMORY
    version: str = VERSION
    item: str = ITEM
    collection: str = COLLECTION

    def digest(self):
        data = asdict(self)
        data['expires'] = self.expires.isoformat()
        return sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


@dataclass(frozen=True)
class Review:
    """Recorded conversation details. A separate trusted verifier must corroborate them."""
    plan_digest: str
    run_id: str
    decisions: tuple
    approved_at: datetime
    source: str = field(repr=False)
    launch_source: str = field(repr=False)
    withdrawn: bool = False
    synthetic: bool = False


def validate_approval(plan, review, confirm, now, *, synthetic):
    if type(plan) is not Plan or type(review) is not Review or confirm is None:
        raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    if (not isinstance(plan.run_id, str) or not RUN_ID.fullmatch(plan.run_id) or review.run_id != plan.run_id
            or (plan.item, plan.collection, plan.version) != (ITEM, COLLECTION, VERSION)
            or plan.tool_sha256 != tool_hash() or review.synthetic is not synthetic or review.withdrawn is not False
            or type(plan.persist) is not bool or type(plan.limits) is not Limits
            or any(not valid_time(t) for t in (plan.expires, review.approved_at, now))
            or not review.approved_at <= now < plan.expires):
        raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    if not valid_keys(plan.keys) or not plan.keys:
        raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    for keys in (plan.head_keys, plan.range_keys, plan.window_keys):
        if not valid_keys(keys) or not set(keys) <= set(plan.keys):
            raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    if not set(plan.window_keys) <= set(plan.range_keys):
        raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    for value, maximum in ((plan.requests, 26), (plan.connect_seconds, 5), (plan.read_seconds, 10),
                           (plan.evidence_bytes, MIB), (plan.working_bytes, MAX_MEMORY)):
        if type(value) is not int or not 0 < value <= maximum:
            raise ProbeError('FAIL_BUDGET')
    if (type(review.decisions) is not tuple or len(review.decisions) != 6
            or any(type(v) is not str or v not in DECISIONS for v in review.decisions)
            or any(not isinstance(ref, str) or not ref.strip() or len(ref) > 256 for ref in (review.source, review.launch_source))
            or review.plan_digest != plan.digest()):
        raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    needed = (True, True, bool(plan.head_keys), bool(plan.range_keys), bool(plan.window_keys), plan.persist)
    if any(required and value != '允许' for required, value in zip(needed, review.decisions, strict=True)):
        raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    if confirm(review, plan) is not True:
        raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    if plan.window_keys:
        raise ProbeError('WINDOW_BLOCKED')


def valid_time(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


def valid_keys(keys):
    return type(keys) is tuple and all(type(key) is str and key in ASSETS for key in keys) and len(keys) == len(set(keys))


def verified_targets(item, keys):
    if (not isinstance(item, dict) or (item.get('type'), item.get('id'), item.get('collection')) != ('Feature', ITEM, COLLECTION)
            or not isinstance(item.get('assets'), dict) or not isinstance(item.get('properties'), dict)):
        raise ProbeError('FAIL_ITEM_METADATA')
    props = item['properties']
    targets, objects = {}, set()
    for key in keys:
        asset = item['assets'].get(key)
        if not isinstance(asset, dict):
            raise ProbeError('FAIL_ITEM_METADATA')
        if any(scope.get('storage:requester_pays') is True for scope in (item, props, asset)):
            raise ProbeError('BLOCKED_AUTH')
        roles, mime = asset.get('roles'), asset.get('type')
        if not isinstance(roles, list) or 'data' not in roles or not isinstance(mime, str):
            raise ProbeError('FAIL_ITEM_METADATA')
        parts = [part.strip().lower() for part in mime.split(';')]
        if parts[0] != 'image/tiff' or 'profile=cloud-optimized' not in parts[1:]:
            raise ProbeError('FAIL_ITEM_METADATA')
        declared_crs = {asset[k] for k in ('proj:code', 'proj:epsg') if k in asset and type(asset[k]) in (str, int)}
        if not declared_crs:
            declared_crs = {props[k] for k in ('proj:code', 'proj:epsg') if k in props and type(props[k]) in (str, int)}
        shape, transform = declared_grid(key)
        affine = asset.get('proj:transform', props.get('proj:transform'))
        if isinstance(affine, list) and len(affine) == 9 and affine[6:] == [0, 0, 1]:
            affine = affine[:6]
        if (not declared_crs or not declared_crs <= {32650, 'EPSG:32650'}
                or asset.get('proj:shape', props.get('proj:shape')) != shape or affine != transform):
            raise ProbeError('FAIL_ITEM_METADATA')
        bands = asset.get('eo:bands', asset.get('bands', []))
        if (not isinstance(bands, list) or any(not isinstance(band, dict) for band in bands)
                or any(band.get('name') not in (None, BANDS[key]) for band in bands)):
            raise ProbeError('FAIL_ITEM_METADATA')
        target = asset_target(asset.get('href'))
        path = urlsplit(target.href).path
        object_key = path[1:] if target.host.startswith(BUCKET + '.') else path[len(BUCKET) + 2:]
        if object_key in objects:
            raise ProbeError('FAIL_ITEM_METADATA')
        objects.add(object_key)
        targets[key] = target
    return targets


class Ledger:
    def __init__(self, plan):
        self.plan = plan
        self.counts = Counter()
        self.received = Counter()
        self.requests = 0

    def reserve(self, operation, key, interval, known_length):
        limits = self.plan.limits
        if self.requests >= self.plan.requests:
            raise ProbeError('FAIL_BUDGET')
        maximum = limits.item_bytes if operation == 'item' else 0
        if operation == 'item':
            if self.counts['item', None]:
                raise ProbeError('FAIL_BUDGET')
        elif operation == 'head':
            if key not in self.plan.head_keys or self.counts['head', None] >= limits.heads_total or self.counts['head', key]:
                raise ProbeError('FAIL_BUDGET')
        else:
            if key not in self.plan.range_keys or self.counts['range', None] >= limits.ranges_total or self.counts['range', key] >= limits.ranges_per_asset:
                raise ProbeError('FAIL_BUDGET')
            lo, hi = interval
            maximum = hi - lo + 1
            if (lo < 0 or not 0 < maximum <= min(limits.range_bytes, self.plan.working_bytes) or
                    (known_length is not None and hi >= known_length) or
                    self.received[key] + maximum > limits.asset_bytes or
                    sum(n for asset, n in self.received.items() if asset is not None) + maximum > limits.all_bytes):
                raise ProbeError('FAIL_BUDGET')
        if maximum > self.plan.working_bytes:
            raise ProbeError('FAIL_BUDGET')
        self.requests += 1
        self.counts[operation, None] += 1
        if key is not None:
            self.counts[operation, key] += 1
        return maximum


class Batch:
    def __init__(self, plan, transport, deadline, synthetic):
        self.plan, self.transport, self.deadline = plan, transport, deadline
        self.ledger = Ledger(plan)
        self.events = []
        self.lengths, self.versions = {}, {}
        self.summary = {'run_id': plan.run_id, 'item': ITEM, 'mode': 'synthetic' if synthetic else 'live',
                        'events': self.events, 'wire_bytes': None, 'status': 'NOT_EXECUTED',
                        'assets': dict.fromkeys(plan.keys, 'NOT_EXECUTED')}

    def exchange(self, operation, target, key=None, interval=None):
        self.deadline.remaining()
        known_length = self.lengths.get(key)
        reserved = self.ledger.reserve(operation, key, interval, known_length)
        receipt = Receipt(requested_body=reserved)
        start = self.deadline.clock()
        status = 'FAIL_NETWORK'
        try:
            self.transport.exchange(operation, target, receipt, requested=interval,
                                    length=known_length, versions=self.versions.get(key, {}))
            if receipt.length is not None:
                self.lengths[key] = receipt.length
            if receipt.versions:
                self.versions[key] = receipt.versions
            if operation == 'head':
                status = 'HEAD_UNSUPPORTED' if receipt.status in (405, 501) else 'HEAD_OK'
            else:
                status = 'ITEM_METADATA_RECEIVED' if operation == 'item' else 'PASS_ANONYMOUS_RANGE'
            return receipt.body
        except ProbeError as exc:
            status = exc.code
            raise
        finally:
            self.ledger.received[key] += receipt.received_body
            self.events.append({'operation': operation, 'asset': key, 'host': target.host,
                'bucket': BUCKET if key is not None else None, 'http_status': receipt.status, 'requested_range': interval,
                'object_bytes': receipt.length, 'requested_body': reserved, 'received_body': receipt.received_body,
                'accepted_body': receipt.accepted_body, 'rejected_chunk': receipt.rejected_chunk, 'body_reads': receipt.body_reads,
                'tls_pending_at_headers': receipt.tls_pending_at_headers, 'tls_pending_at_end': receipt.tls_pending_at_end,
                'elapsed_ms': round((self.deadline.clock() - start) * 1000), 'status': status, 'retry_after': receipt.retry_after})

    def execute(self):
        try:
            body = self.exchange('item', Target(CATALOGUE_HOST, ITEM_URL))
            self.deadline.remaining()
            try:
                targets = verified_targets(json.loads(body), self.plan.keys)
            except (ValueError, RecursionError):
                raise ProbeError('FAIL_ITEM_METADATA') from None
            self.deadline.remaining()
            del body
            for key in ASSETS:
                if key in self.plan.head_keys:
                    self.exchange('head', targets[key], key)
                    self.summary['assets'][key] = self.events[-1]['status']
                if key in self.plan.range_keys:
                    self.inspect_asset(key, targets[key])
            self.deadline.remaining()
            self.summary['status'] = 'SCOPE_COMPLETED'
        except ProbeError as exc:
            self.summary['status'] = exc.code
        self.summary['requests'] = self.ledger.requests
        self.summary['metadata_body_bytes'] = self.ledger.received[None]
        self.summary['asset_body_bytes'] = sum(n for key, n in self.ledger.received.items() if key is not None)
        return self.summary

    def inspect_asset(self, key, target):
        def read(offset, size):
            self.deadline.remaining()
            return self.exchange('range', target, key, (offset, offset + size - 1))

        try:
            result = guarded_structure(read, lambda: self.lengths[key], key)
            self.deadline.remaining()
        except ProbeError as exc:
            last = self.events[-1]
            if exc.code == 'FAIL_BUDGET' and (last['asset'], last['status']) != (key, 'FAIL_BUDGET'):
                self.summary['assets'][key] = 'STRUCTURE_NOT_VERIFIED'
                raise ProbeError('STRUCTURE_NOT_VERIFIED') from None
            self.summary['assets'][key] = exc.code
            raise
        self.summary['assets'][key] = result['result']


def guarded_structure(read, object_length, key):
    """Allow the old parser to fetch only a header, the IFD, and contiguous declared metadata."""
    first = bytes(read(0, 8))
    endian = {b'II': '<', b'MM': '>'}.get(first[:2])
    if endian is None:
        raise ProbeError('FAIL_COG')
    magic = int.from_bytes(first[2:4], 'little' if endian == '<' else 'big')
    tail = bytes(read(8, 8)) if magic == 43 else bytes(8)
    total = object_length()
    reads = 0
    approved_metadata = None

    def only_metadata(offset, size):
        nonlocal reads, approved_metadata
        reads += 1
        if reads == 1:
            assert (offset, size) == (0, 16)
            return first + tail
        if reads == 4 and approved_metadata != (offset, size):
            raise ProbeError('STRUCTURE_NOT_VERIFIED')
        part = read(offset, size)
        if reads == 3:
            approved_metadata = contiguous_metadata(part, endian, magic, offset + size)
        return part

    return inspect_tiff(only_metadata, total, key)


def contiguous_metadata(directory, endian, magic, ifd_end):
    pointer = Struct(endian + ('Q' if magic == 43 else 'I'))
    entry = Struct(endian + ('HHQ8s' if magic == 43 else 'HHI4s'))
    spans = []
    for tag, kind, length, value in entry.iter_unpack(directory[:-pointer.size]):
        if tag not in TIFF_FIELDS or kind not in TIFF_TYPES:
            continue
        size = length * TIFF_TYPES[kind][1]
        if size > pointer.size:
            start, = pointer.unpack(value)
            spans.append((start, start + size))
    if not spans:
        return None
    spans.sort()
    start, end = spans[0]
    if start < ifd_end:
        raise ProbeError('FAIL_COG')
    for left, right in spans[1:]:
        if left != end:
            raise ProbeError('STRUCTURE_NOT_VERIFIED')
        end = right
    next_ifd, = pointer.unpack(directory[-pointer.size:])
    if next_ifd and start <= next_ifd < end:
        raise ProbeError('STRUCTURE_NOT_VERIFIED')
    return start, end - start


class LocalState:
    def __init__(self, root, *, ignored=None):
        self.root = root.resolve()
        self.folder = self.root / 'backend/storage/earth-search-g4'
        self.ignored = ignored or self.git_ignored

    def git_ignored(self, path):
        result = subprocess.run(['git', '--no-optional-locks', 'check-ignore', '-q', '--', path.relative_to(self.root).as_posix()],
                                cwd=self.root, capture_output=True, timeout=3)
        return result.returncode == 0

    def checked_path(self, path):
        try:
            accepted = path.resolve() == path and path.is_relative_to(self.folder) and self.ignored(path)
        except (OSError, subprocess.SubprocessError, ValueError):
            raise ProbeError('BLOCKED_EVIDENCE') from None
        if not accepted:
            raise ProbeError('BLOCKED_EVIDENCE')
        return path

    def claim(self, plan):
        marker = self.checked_path(self.folder / '_claims' / (sha256(plan.run_id.encode()).hexdigest() + '.claim'))
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            with self.checked_path(marker).open('xb') as output:
                output.write(b'claimed\n')
                output.flush()
                os.fsync(output.fileno())
        except FileExistsError:
            raise ProbeError('BLOCKED_REPLAY') from None
        except OSError:
            raise ProbeError('BLOCKED_EVIDENCE') from None

    def evidence(self, plan, summary):
        if not plan.persist:
            return
        data = json.dumps(evidence_summary(plan, summary), ensure_ascii=True, sort_keys=True).encode('ascii')
        if len(data) > plan.evidence_bytes:
            raise ProbeError('FAIL_BUDGET')
        location = self.checked_path(self.folder / plan.run_id / 'evidence.json')
        try:
            location.parent.mkdir(exist_ok=False)
            with self.checked_path(location).open('xb') as output:
                output.write(data)
        except OSError:
            raise ProbeError('BLOCKED_EVIDENCE') from None


OUTCOMES = {
    'NOT_EXECUTED', 'SCOPE_COMPLETED', 'ITEM_METADATA_RECEIVED', 'HEAD_OK', 'HEAD_UNSUPPORTED', 'PASS_ANONYMOUS_RANGE',
    'BASE_TILED_IFD_OK', 'STRUCTURE_NOT_VERIFIED', 'BLOCKED_NOT_AUTHORIZED', 'BLOCKED_REPLAY', 'BLOCKED_REDIRECT',
    'BLOCKED_EVIDENCE', 'BLOCKED_AUTH', 'BLOCKED_HOST', 'FAIL_NETWORK', 'FAIL_TIMEOUT', 'FAIL_TIME_BUDGET',
    'FAIL_FRAMING', 'FAIL_ENCODING', 'FAIL_LENGTH', 'FAIL_HTTP', 'FAIL_RATE_LIMIT', 'FAIL_BUDGET', 'FAIL_COG',
    'FAIL_ITEM_METADATA', 'FAIL_CLOSE', 'FAIL_RANGE', 'FAIL_UPSTREAM',
}
EVENT_NUMBERS = ('http_status', 'object_bytes', 'requested_body', 'received_body', 'accepted_body', 'rejected_chunk',
                 'body_reads', 'tls_pending_at_headers', 'tls_pending_at_end', 'elapsed_ms', 'retry_after')


def safe_outcome(value):
    return value if type(value) is str and value in OUTCOMES else 'NOT_EXECUTED'


def evidence_summary(plan, summary):
    data = {'run_id': plan.run_id, 'item': ITEM, 'wire_bytes': None, 'mode': summary['mode'],
            'status': safe_outcome(summary.get('status')), 'events': []}
    if data['mode'] not in ('synthetic', 'live'):
        raise ProbeError('BLOCKED_EVIDENCE')
    for name in ('requests', 'metadata_body_bytes', 'asset_body_bytes'):
        if type(summary.get(name)) is int:
            data[name] = summary[name]
    data['assets'] = {key: safe_outcome(summary.get('assets', {}).get(key)) for key in plan.keys}
    for record in summary['events']:
        operation, key, host = record['operation'], record.get('asset'), record.get('host')
        if operation == 'item' and key is None and host == CATALOGUE_HOST:
            row = {'operation': operation, 'host': CATALOGUE_HOST}
        elif operation in ('head', 'range') and key in plan.keys and type(host) is str:
            # The known bucket is required both for virtual-hosted and path-style host strings.
            valid_asset_host = r'(?:e84-earth-search-sentinel-data\.)?s3(?:\.[a-z]{2}(?:-[a-z]+)+-[1-9][0-9]?)?\.amazonaws\.com'
            if not re.fullmatch(valid_asset_host, host):
                raise ProbeError('BLOCKED_EVIDENCE')
            row = {'operation': operation, 'asset': key, 'host': host, 'bucket': BUCKET}
        else:
            raise ProbeError('BLOCKED_EVIDENCE')
        interval = record.get('requested_range')
        if type(interval) is tuple and len(interval) == 2 and all(type(v) is int for v in interval):
            row['requested_range'] = interval
        row.update({name: record[name] for name in EVENT_NUMBERS if type(record.get(name)) is int})
        row['status'] = safe_outcome(record.get('status'))
        data['events'].append(row)
    return data


def launch(plan=None, review=None, *, live=False, confirm=None, revoked=None, store=None,
           connector_factory=None, synthetic=False, runtime_verified=None, clock=monotonic,
           wall=lambda: datetime.now(timezone.utc)):
    """A future trusted host must supply two independently verified conversation references."""
    if live is not True or revoked is None or store is None:
        raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    start = clock()
    validate_approval(plan, review, confirm, wall(), synthetic=synthetic)
    if synthetic and connector_factory is None:
        raise ProbeError('BLOCKED_NETWORK')
    if not synthetic and connector_factory is not None:
        raise ProbeError('BLOCKED_NETWORK')
    if not synthetic:
        raise ProbeError('BLOCKED_TRANSPORT_UNPROVEN')
    deadline = Deadline(plan.limits.seconds, clock=clock, cancelled=lambda: revoked(review) or wall() >= plan.expires)
    deadline.end = start + plan.limits.seconds
    deadline.remaining()
    store.claim(plan)
    deadline.remaining()
    connect = connector_factory()
    deadline.remaining()
    transport = AnonymousTransport(connect, deadline, connect_timeout=plan.connect_seconds, read_timeout=plan.read_seconds)
    summary = Batch(plan, transport, deadline, synthetic).execute()
    if plan.persist and not deadline.cancelled():
        try:
            deadline.remaining()
            store.evidence(plan, summary)
            deadline.remaining()
        except ProbeError as exc:
            summary['evidence_status'] = exc.code
    if not synthetic and (not plan.persist or 'evidence_status' in summary or deadline.cancelled()):
        summary.pop('events', None)
    return summary


def main(argv=None):
    parser = SafeArgumentParser(description='Isolated Earth Search G4 entry point', allow_abbrev=False)
    parser.add_argument('--live', action='store_true')
    args = parser.parse_args(argv)
    status = 'NOT_EXECUTED'
    if args.live:
        # CLI flags/local files cannot attest a user message or an independent Phase B instruction.
        status = 'BLOCKED_NOT_AUTHORIZED'
    print(json.dumps({'phase': 'A', 'version': VERSION, 'mode': 'dry-run', 'item': ITEM, 'collection': COLLECTION,
                      'status': status, 'remote_requests': 0, 'window': 'WINDOW_BLOCKED'}))
    return 2 if args.live else 0


if __name__ == '__main__':
    raise SystemExit(main())
