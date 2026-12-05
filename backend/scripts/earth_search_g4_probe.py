"""Phase A Earth Search probe. The executable exposes a dry-run, and tests use MockTransport."""
import argparse
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, field
from hashlib import sha256
import json
from math import isclose
import re
from struct import Struct, unpack
from time import monotonic
from urllib.parse import urlsplit

import httpx

ITEM = 'S2B_T50RKR_20261020T030720_L2A'
COLLECTION = 'sentinel-2-c1-l2a'
ASSETS = ('blue', 'green', 'red', 'nir', 'scl')
CATALOGUE_HOST = 'earth-search.aws.element84.com'
ITEM_URL = f'https://{CATALOGUE_HOST}/v1/collections/{COLLECTION}/items/{ITEM}'
BUCKET = 'e84-earth-search-sentinel-data'
S3_ENDPOINT = r's3(?:\.[a-z]{2}(?:-[a-z]+)+-[1-9][0-9]?)?\.amazonaws\.com'
KIB = 1024
MIB = KIB * KIB
MAX_MEMORY = 32 * MIB


class ProbeError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Limits:
    item_bytes: int = 128 * KIB
    range_bytes: int = 512 * KIB
    asset_bytes: int = 2 * MIB
    all_bytes: int = 10 * MIB
    ranges_per_asset: int = 4
    ranges_total: int = 20
    heads_total: int = 5
    seconds: int = 90

    def __post_init__(self):
        for key in self.__dataclass_fields__:
            value = getattr(self, key)
            if type(value) is not int or not 0 < value <= self.__dataclass_fields__[key].default:
                raise ProbeError('FAIL_BUDGET')


@dataclass(frozen=True)
class MockPermissions:
    item: bool = False
    head: bool = False
    range: bool = False


@dataclass(frozen=True)
class Target:
    host: str
    href: str = field(repr=False)


def asset_target(value):
    if not isinstance(value, str) or not re.fullmatch(r'[!-~]{1,2048}', value) or '\\' in value:
        raise ProbeError('BLOCKED_HOST')
    try:
        uri = urlsplit(value)
    except ValueError:
        raise ProbeError('BLOCKED_HOST') from None
    if '?' in value or uri.username is not None or uri.password is not None:
        raise ProbeError('BLOCKED_AUTH')
    host = uri.hostname
    if uri.scheme != 'https' or not host or uri.netloc != host or '#' in value:
        raise ProbeError('BLOCKED_HOST')
    path = uri.path
    if re.fullmatch(rf'{re.escape(BUCKET)}\.{S3_ENDPOINT}', host):
        key = path[1:]
    elif re.fullmatch(S3_ENDPOINT, host) and path.startswith(f'/{BUCKET}/'):
        key = path[len(BUCKET) + 2:]
    else:
        raise ProbeError('BLOCKED_HOST')
    if (not re.fullmatch(r'[A-Za-z0-9._/+\-]+\.tiff?', key, re.IGNORECASE)
            or any(part in {'', '.', '..'} for part in key.split('/'))):
        raise ProbeError('BLOCKED_HOST')
    return Target(host, value)


def declared_grid(key):
    spacing, dimension = (20, 5490) if key == 'scl' else (10, 10980)
    return [dimension, dimension], [spacing, 0, 199980, 0, -spacing, 3100020]


def item_targets(item):
    if (not isinstance(item, dict) or item.get('type') != 'Feature' or item.get('id') != ITEM
            or item.get('collection') != COLLECTION or not isinstance(item.get('assets'), dict)
            or not isinstance(item.get('properties'), dict)):
        raise ProbeError('FAIL_ITEM_METADATA')
    targets = {}
    props = item['properties']
    for key in ASSETS:
        asset = item['assets'].get(key)
        if not isinstance(asset, dict):
            raise ProbeError('FAIL_ITEM_METADATA')
        if any(scope.get('storage:requester_pays') is True for scope in (item, props, asset)):
            raise ProbeError('BLOCKED_AUTH')
        roles, mime = asset.get('roles'), asset.get('type')
        if not isinstance(mime, str) or not isinstance(roles, list) or 'data' not in roles:
            raise ProbeError('FAIL_ITEM_METADATA')
        media, *options = [part.strip().lower() for part in mime.split(';')]
        if media != 'image/tiff' or 'profile=cloud-optimized' not in options:
            raise ProbeError('FAIL_ITEM_METADATA')
        crs = asset.get('proj:code') or (f"EPSG:{asset['proj:epsg']}" if type(asset.get('proj:epsg')) is int else
                                       props.get('proj:code') or f"EPSG:{props.get('proj:epsg')}")
        shape, transform = declared_grid(key)
        affine = asset.get('proj:transform', props.get('proj:transform'))
        if isinstance(affine, list) and len(affine) == 9 and affine[6:] == [0, 0, 1]:
            affine = affine[:6]
        if crs != 'EPSG:32650' or asset.get('proj:shape', props.get('proj:shape')) != shape or affine != transform:
            raise ProbeError('FAIL_ITEM_METADATA')
        targets[key] = asset_target(asset.get('href'))
    return targets


def optional_length(response, limit_kind):
    values = response.headers.get_list('content-length')
    if not values:
        return None
    if len(values) != 1 or not re.fullmatch(r'[0-9]{1,19}', values[0]):
        raise ProbeError(limit_kind)
    return int(values[0])


def response_framing(response, size, *, exact):
    if response.headers.get('content-encoding', 'identity').lower() not in ('', 'identity'):
        raise ProbeError('FAIL_ENCODING')
    length = optional_length(response, 'FAIL_LENGTH')
    transfer = response.headers.get('transfer-encoding', '').lower()
    if transfer and (transfer != 'chunked' or length is not None):
        raise ProbeError('FAIL_LENGTH')
    if length is not None and (length > size or (exact and length != size)):
        raise ProbeError('FAIL_LENGTH')
    return length


class MockProbe:
    """Exercise the Phase B controls using injected responses without opening sockets."""

    def __init__(self, transport, *, permissions=MockPermissions(), limits=Limits(), clock=monotonic):
        if type(transport) is not httpx.MockTransport:
            raise ProbeError('BLOCKED_NETWORK')
        self._transport = transport
        self._clock = clock
        self._deadline = clock() + limits.seconds
        self._permissions = permissions
        self._limits = limits
        self._targets = {}
        self._totals = {}
        self._counts = Counter()
        self._asset_bytes = Counter()
        self.stopped = False
        self.events = []

    def _time_left(self):
        remaining = self._deadline - self._clock()
        if remaining <= 0:
            raise ProbeError('FAIL_TIME_BUDGET')
        return remaining

    def _call(self, operation, key=None, interval=None):
        if self.stopped:
            raise ProbeError('BLOCKED_STOPPED')
        event = {'operation': operation, 'asset': key if key in ASSETS else None, 'bytes_read': 0}
        start = self._clock()
        try:
            if not getattr(self._permissions, operation):
                raise ProbeError('BLOCKED_NOT_AUTHORIZED')
            remaining = self._time_left()
            if operation != 'item' and (type(key) is not str or key not in ASSETS):
                raise ProbeError('FAIL_ITEM_METADATA')
            target = Target(CATALOGUE_HOST, ITEM_URL) if operation == 'item' else self._targets.get(key)
            if target is None:
                raise ProbeError('FAIL_ITEM_METADATA')
            method = 'HEAD' if operation == 'head' else 'GET'
            headers = {'Accept-Encoding': 'identity'}
            if operation == 'range':
                first, last = interval
                size = last - first + 1
                if (first < 0 or not 0 < size <= self._limits.range_bytes or last >= self._totals.get(key, 2**63)
                        or self._asset_bytes[key] + size > self._limits.asset_bytes
                        or self._asset_bytes.total() + size > self._limits.all_bytes):
                    raise ProbeError('FAIL_BUDGET')
                headers['Range'] = f'bytes={first}-{last}'
                event['range'] = [first, last]
            self._charge(operation, key)
            event['host'] = target.host
            request = httpx.Request(method, target.href, headers=headers, extensions={
                'timeout': {kind: min(cap, remaining) for kind, cap in (('connect', 5), ('read', 10), ('write', 10), ('pool', 5))},
            })
            with closing(self._transport.handle_request(request)) as response:
                event['status'] = response.status_code
                self._time_left()
                self._check_status(operation, response, event)
                if operation == 'head':
                    return self._head_result(key, response, event)
                if operation == 'item':
                    return self._item_result(response, event)
                return self._range_result(key, response, event, first, last)
        except httpx.TimeoutException:
            self.stopped = True
            event['result'] = 'FAIL_TIMEOUT'
            raise ProbeError(event['result']) from None
        except httpx.HTTPError:
            self.stopped = True
            event['result'] = 'FAIL_NETWORK'
            raise ProbeError(event['result']) from None
        except ProbeError as exc:
            self.stopped = True
            event['result'] = exc.code
            raise
        finally:
            event['elapsed_ms'] = round((self._clock() - start) * 1000)
            self.events.append(event)

    def _charge(self, operation, key):
        bound = {'item': (1, 1), 'head': (1, self._limits.heads_total),
                 'range': (self._limits.ranges_per_asset, self._limits.ranges_total)}[operation]
        if self._counts[operation, key] >= bound[0] or self._counts[operation, None] >= bound[1]:
            raise ProbeError('FAIL_BUDGET')
        self._counts[operation, None] += 1
        if key is not None:
            self._counts[operation, key] += 1

    @staticmethod
    def _check_status(operation, response, event):
        status = response.status_code
        if status in (401, 403, 407) or {'www-authenticate', 'proxy-authenticate', 'x-amz-request-charged'}.intersection(response.headers):
            raise ProbeError('BLOCKED_AUTH')
        if 300 <= status < 400:
            raise ProbeError('BLOCKED_REDIRECT')
        if status == 429:
            retry = response.headers.get('retry-after', '')
            if re.fullmatch(r'[0-9]{1,8}', retry):
                event['retry_after_seconds'] = int(retry)
            raise ProbeError('FAIL_RATE_LIMIT')
        if operation == 'head' and status in (405, 501):
            return
        if status >= 500:
            raise ProbeError('FAIL_UPSTREAM')
        if operation == 'range' and status != 206:
            raise ProbeError('FAIL_RANGE')
        if operation != 'range' and status != 200:
            raise ProbeError('FAIL_HTTP')

    def _head_result(self, key, response, event):
        if response.status_code in (405, 501):
            event['result'] = 'HEAD_UNSUPPORTED'
            return event['result']
        length = optional_length(response, 'FAIL_LENGTH')
        if length is not None:
            self._remember_length(key, length)
        event.update(result='HEAD_OK', object_bytes=length,
                     advertises_ranges=response.headers.get('accept-ranges', '').lower() == 'bytes')
        tag = response.headers.get('etag', '')
        if re.fullmatch(r'"[A-Za-z0-9-]{1,128}"', tag):
            event['etag_sha256'] = sha256(tag.encode()).hexdigest()
        mime = response.headers.get('content-type', '').split(';', 1)[0].strip().lower()
        if mime in {'image/tiff', 'application/octet-stream', 'image/geotiff'}:
            event['media_type'] = mime
        return event['result']

    def _remember_length(self, key, length):
        if not 0 < length < 2**63 or length != self._totals.get(key, length):
            raise ProbeError('FAIL_RANGE')
        self._totals[key] = length

    def _read(self, response, event, maximum, *, exact=False):
        if response.is_stream_consumed:
            raise ProbeError('FAIL_FRAMING')
        declared = response_framing(response, maximum, exact=exact)
        data = bytearray()
        for chunk in response.iter_raw():
            self._time_left()
            if len(chunk) > maximum - len(data):
                event['unexpected_chunk_bytes'] = len(chunk)
                raise ProbeError('FAIL_BUDGET')
            data.extend(chunk)
            event['bytes_read'] = len(data)
            if event['operation'] == 'range':
                self._asset_bytes[event['asset']] += len(chunk)
        self._time_left()
        expected = maximum if exact else declared
        if expected is not None and len(data) != expected:
            raise ProbeError('FAIL_LENGTH')
        return data

    def _item_result(self, response, event):
        mime = response.headers.get('content-type', '').split(';', 1)[0].strip().lower()
        if mime not in {'application/json', 'application/geo+json'}:
            raise ProbeError('FAIL_ITEM_METADATA')
        try:
            data = json.loads(self._read(response, event, self._limits.item_bytes))
        except (ValueError, UnicodeError, RecursionError):
            raise ProbeError('FAIL_ITEM_METADATA') from None
        self._targets = item_targets(data)
        event['result'] = 'ITEM_METADATA_OK'
        return {key: self._targets[key].host for key in ASSETS}

    def _range_result(self, key, response, event, first, last):
        match = re.fullmatch(r'bytes ([0-9]{1,19})-([0-9]{1,19})/([0-9]{1,19})', response.headers.get('content-range', ''))
        if not match:
            raise ProbeError('FAIL_RANGE')
        start, end, total = map(int, match.groups())
        if (start, end) != (first, last) or end >= total:
            raise ProbeError('FAIL_RANGE')
        self._remember_length(key, total)
        data = self._read(response, event, end - start + 1, exact=True)
        event.update(result='PASS_ANONYMOUS_RANGE', object_bytes=total, content_range=[start, end, total])
        return data

    def fetch_item(self):
        return self._call('item')

    def head(self, key):
        return self._call('head', key)

    def read_range(self, key, first, last):
        if type(first) is not int or type(last) is not int or type(key) is not str or key not in ASSETS:
            self.stopped = True
            raise ProbeError('FAIL_RANGE')
        return self._call('range', key, (first, last))

    def summary(self):
        return {'mode': 'mock', 'item': ITEM, 'events': self.events,
                'asset_body_bytes': self._asset_bytes.total(), 'live_requests': 0, 'image_files_written': 0}


TIFF_FIELDS = {256, 257, 258, 277, 322, 323, 324, 325, 339, 33550, 33922, 34264, 34735}
TIFF_TYPES = {3: ('H', 2), 4: ('I', 4), 12: ('d', 8), 16: ('Q', 8)}


def inspect_tiff(read, total_bytes, key):
    """Check the base tiled IFD and its GeoTIFF/block indexes with at most four bounded reads."""
    def read_exact(offset, size):
        if size > 512 * KIB:
            raise ProbeError('FAIL_BUDGET')
        if offset < 0 or size < 1 or offset + size > total_bytes:
            raise ProbeError('FAIL_COG')
        data = read(offset, size)
        if len(data) != size:
            raise ProbeError('FAIL_COG')
        return data

    if key not in ASSETS:
        raise ProbeError('FAIL_COG')
    header = read_exact(0, 16)
    endian = {b'II': '<', b'MM': '>'}.get(bytes(header[:2]))
    if endian is None:
        raise ProbeError('FAIL_COG')
    magic = unpack(endian + 'H', header[2:4])[0]
    if magic == 42:
        ifd, = unpack(endian + 'I', header[4:8])
        counter, field, pointer = Struct(endian + 'H'), Struct(endian + 'HHI4s'), Struct(endian + 'I')
        header_bytes = 8
    elif magic == 43 and unpack(endian + 'HH', header[4:8]) == (8, 0):
        ifd, = unpack(endian + 'Q', header[8:16])
        counter, field, pointer = Struct(endian + 'Q'), Struct(endian + 'HHQ8s'), Struct(endian + 'Q')
        header_bytes = 16
    else:
        raise ProbeError('FAIL_COG')
    if ifd < header_bytes:
        raise ProbeError('FAIL_COG')
    entries, = counter.unpack(read_exact(ifd, counter.size))
    if not 1 <= entries <= 256:
        raise ProbeError('FAIL_COG')
    offset = ifd + counter.size
    directory = read_exact(offset, entries * field.size + pointer.size)
    ifd_end = offset + len(directory)
    next_ifd, = pointer.unpack_from(directory, entries * field.size)
    if next_ifd and not ifd_end <= next_ifd < total_bytes:
        raise ProbeError('FAIL_COG')
    values, external = {}, {}
    for tag, kind, length, slot in field.iter_unpack(directory[:-pointer.size]):
        if tag not in TIFF_FIELDS:
            continue
        if tag in values or tag in external or kind not in TIFF_TYPES or not 0 < length <= 65536:
            raise ProbeError('FAIL_COG')
        fmt, item_size = TIFF_TYPES[kind]
        nbytes = length * item_size
        if nbytes <= pointer.size:
            values[tag] = unpack(endian + fmt * length, slot[:nbytes])
        else:
            address, = pointer.unpack(slot)
            if address < ifd_end or address + nbytes > total_bytes:
                raise ProbeError('FAIL_COG')
            external[tag] = (address, nbytes, fmt, length)
    metadata_end = ifd_end
    if external:
        first = min(entry[0] for entry in external.values())
        metadata_end = max(entry[0] + entry[1] for entry in external.values())
        extra = read_exact(first, metadata_end - first)
        for tag, (address, nbytes, fmt, count) in external.items():
            values[tag] = unpack(endian + fmt * count, extra[address-first:address-first+nbytes])
    return check_tiled_grid(values, key, metadata_end, next_ifd, total_bytes, magic)


def check_tiled_grid(values, key, metadata_end, next_ifd, total_bytes, magic):
    shape, expected = declared_grid(key)
    expected_bits = 8 if key == 'scl' else 16
    if (values.get(256) != (shape[1],) or values.get(257) != (shape[0],)
            or values.get(258) != (expected_bits,) or values.get(277, (1,)) != (1,) or values.get(339, (1,)) != (1,)):
        raise ProbeError('FAIL_COG')
    keys = values.get(34735, ())
    if len(keys) < 4 or keys[0] != 1 or len(keys) != 4 + keys[3] * 4:
        raise ProbeError('FAIL_COG')
    if [(location, count, code) for tag, location, count, code in zip(
            keys[4::4], keys[5::4], keys[6::4], keys[7::4], strict=True) if tag == 3072] != [(0, 1, 32650)]:
        raise ProbeError('FAIL_COG')
    matrix = values.get(34264)
    if matrix is not None and len(matrix) == 16:
        affine = [matrix[i] for i in (0, 1, 3, 4, 5, 7)]
    elif len(values.get(33550, ())) == 3 and len(values.get(33922, ())) == 6:
        sx, sy, _ = values[33550]
        i, j, _, x, y, _ = values[33922]
        affine = [sx, 0, x - sx * i, 0, -sy, y + sy * j]
    else:
        raise ProbeError('FAIL_COG')
    if not all(isclose(actual, target, rel_tol=0, abs_tol=1e-6) for actual, target in zip(affine, expected, strict=True)):
        raise ProbeError('FAIL_COG')
    tile_width, *width_tail = values.get(322, (0,))
    tile_height, *height_tail = values.get(323, (0,))
    if (type(tile_width) is not int or type(tile_height) is not int or width_tail or height_tail
            or not 0 < tile_width <= 4096 or not 0 < tile_height <= 4096):
        raise ProbeError('FAIL_COG')
    tile_count = ((shape[1] + tile_width - 1) // tile_width) * ((shape[0] + tile_height - 1) // tile_height)
    offsets, lengths = values.get(324, ()), values.get(325, ())
    if len(offsets) != tile_count or len(lengths) != tile_count:
        raise ProbeError('FAIL_COG')
    previous_end = metadata_end
    for offset, size in sorted(zip(offsets, lengths, strict=True)):
        if (type(offset) is not int or type(size) is not int or offset < previous_end
                or size <= 0 or offset + size > total_bytes):
            raise ProbeError('FAIL_COG')
        previous_end = offset + size
    if next_ifd and next_ifd >= min(offsets):
        raise ProbeError('FAIL_COG')
    return {'result': 'BASE_TILED_IFD_OK', 'format': 'BigTIFF' if magic == 43 else 'TIFF',
            'shape': shape, 'bits_per_sample': expected_bits, 'bands': 1, 'epsg': 32650, 'transform': expected,
            'tile_count': tile_count, 'tile_shape': [tile_height, tile_width], 'overview_ifds_verified': False}


def dry_run():
    return {'mode': 'dry-run', 'phase': 'A', 'item': ITEM, 'collection': COLLECTION, 'assets': list(ASSETS),
            'status': 'NOT_EXECUTED', 'live_requests': 0, 'image_files_written': 0,
            'limits': vars(Limits()), 'working_memory_limit_bytes': MAX_MEMORY}


class SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, 'FAIL_ARGUMENTS\n')


def main(argv=None):
    parser = SafeArgumentParser(description='Earth Search G4 Phase A dry-run. No live requests.')
    parser.add_argument('--live', action='store_true', help='Phase A rejects live mode.')
    args = parser.parse_args(argv)
    report = dry_run()
    if args.live:
        report['status'] = 'BLOCKED_NOT_AUTHORIZED'
    print(json.dumps(report, ensure_ascii=False))
    return 2 if args.live else 0


if __name__ == '__main__':
    raise SystemExit(main())
