"""Strict, server-normalized plans and protocol identifiers."""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re

from scripts.earth_search_g4_probe import ASSETS, COLLECTION, ITEM, Limits, ProbeError

VERSION = 1
DEFAULT_LIMITS = Limits()
MAX_REQUESTS = 26
MAX_PARALLEL = 4
APPROVAL_SECONDS = 300
ACTIONS = ('A', 'B', 'C', 'D', 'F')


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')


def digest(value):
    return sha256(canonical(value)).hexdigest()


def identifier(value, length=32):
    return type(value) is str and re.fullmatch(r'[0-9a-f]{%d}' % length, value) is not None


def windows_sid(value):
    return type(value) is str and len(value) <= 184 and re.fullmatch(r'S-1-\d+(?:-\d+){1,15}', value) is not None


@dataclass(frozen=True)
class Peer:
    sid: str
    pid: int
    process_created: int
    elevated: bool = False

    def __post_init__(self):
        if (not windows_sid(self.sid) or type(self.pid) is not int or not 0 < self.pid <= 0xffffffff
                or type(self.process_created) is not int or not 0 < self.process_created < 2**63
                or type(self.elevated) is not bool):
            raise ProbeError('BLOCKED_IDENTITY')

    @property
    def binding(self):
        return digest((self.sid, self.pid, self.process_created))


@dataclass(frozen=True)
class Plan:
    actions: tuple[str, ...]
    assets: tuple[str, ...]
    heads: tuple[str, ...]
    ranges: tuple[tuple[str, int, int], ...]
    policy: str
    item: str = ITEM
    collection: str = COLLECTION
    limits: Limits = DEFAULT_LIMITS

    @classmethod
    def normalize(cls, proposal, policy):
        fields = {'actions', 'assets', 'heads', 'ranges'}
        if type(proposal) is not dict or set(proposal) not in (fields, fields | {'caps'}):
            raise ProbeError('PLAN_INVALID')
        if any(type(proposal[key]) is not list for key in fields):
            raise ProbeError('PLAN_INVALID')
        caps = proposal.get('caps', {})
        if type(caps) is not dict or not set(caps) <= {'item_bytes', 'range_bytes', 'asset_bytes', 'all_bytes'}:
            raise ProbeError('PLAN_INVALID')
        limits = Limits(**caps)
        actions, assets, heads, ranges = (proposal[k] for k in ('actions', 'assets', 'heads', 'ranges'))
        if 'E' in actions:
            raise ProbeError('WINDOW_BLOCKED')
        allowed_lists = ((actions, ACTIONS), (assets, ASSETS), (heads, ASSETS))
        if any(any(type(v) is not str or v not in allowed for v in values)
               or len(values) != len(set(values)) for values, allowed in allowed_lists):
            raise ProbeError('PLAN_INVALID')
        if ('A' not in actions or bool(heads) != ('C' in actions) or bool(ranges) != ('D' in actions)
                or ('B' not in actions and (heads or ranges)) or not set(heads) <= set(assets)):
            raise ProbeError('PLAN_INVALID')
        if len(ranges) > DEFAULT_LIMITS.ranges_total:
            raise ProbeError('PLAN_INVALID')
        spans = []
        for interval in ranges:
            if type(interval) is not list or len(interval) != 3:
                raise ProbeError('PLAN_INVALID')
            asset, first, last = interval
            if (type(asset) is not str or asset not in assets or type(first) is not int or type(last) is not int
                    or not 0 <= first <= last < 2**63 or last - first + 1 > limits.range_bytes):
                raise ProbeError('PLAN_INVALID')
            spans.append((asset, first, last))
        if (len(set(spans)) != len(spans)
                or any(sum(span[0] == key for span in spans) > DEFAULT_LIMITS.ranges_per_asset for key in assets)):
            raise ProbeError('PLAN_INVALID')
        return cls(tuple(sorted(actions)), tuple(sorted(assets)), tuple(sorted(heads)), tuple(sorted(spans)),
                   policy, limits=limits)

    @property
    def fingerprint(self):
        return digest({'version': VERSION, 'provider': 'earth-search', 'framing': 'identity-fixed-length',
                       'limit_kind': 'application_body', 'requests': MAX_REQUESTS, 'parallel': MAX_PARALLEL,
                       'connect_timeout': 5, 'read_timeout': 10, 'auto_retry': 0, 'redirects': 0, **asdict(self)})

    @property
    def proposal(self):
        return {'actions': list(self.actions), 'assets': list(self.assets), 'heads': list(self.heads),
                'ranges': [list(row) for row in self.ranges],
                'caps': {key: getattr(self.limits, key) for key in ('item_bytes', 'range_bytes', 'asset_bytes', 'all_bytes')}}

    def authorize_request(self, request):
        if request.operation == 'item' and 'B' in self.actions:
            return self.limits.item_bytes
        if request.operation == 'head' and request.asset in self.heads:
            return 0
        if request.operation == 'range' and (request.asset, request.first, request.last) in self.ranges:
            return request.last - request.first + 1
        raise ProbeError('BLOCKED_SCOPE')


@dataclass(frozen=True)
class Request:
    request_id: str
    operation: str
    asset: str = ''
    first: int = -1
    last: int = -1

    def __post_init__(self):
        if (not identifier(self.request_id) or type(self.operation) is not str
                or self.operation not in ('item', 'head', 'range') or type(self.asset) is not str
                or type(self.first) is not int or type(self.last) is not int):
            raise ProbeError('REQUEST_INVALID')
        if self.operation == 'range':
            if self.asset not in ASSETS or not 0 <= self.first <= self.last < 2**63:
                raise ProbeError('REQUEST_INVALID')
        elif self.first != -1 or self.last != -1 or (self.asset != '' if self.operation == 'item'
                                                     else self.asset not in ASSETS):
            raise ProbeError('REQUEST_INVALID')


@dataclass(frozen=True)
class Approval:
    plan_id: str
    fingerprint: str
    nonce: str
    expires: int
