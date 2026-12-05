"""G4 authorization protocol. No trusted provider or live connector is configured."""
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Protocol

from scripts.earth_search_g4_probe import ASSETS, COLLECTION, ITEM, MAX_MEMORY, MIB, Limits, ProbeError, SafeArgumentParser

VERSION = '2.12.5'
POLICY_VERSION = 'g4-deny-unverified-endpoint-v1'
APPROVED_ASSET_ENDPOINTS = frozenset()
DEPENDENCIES = {'A': '', 'B': 'A', 'C': 'AB', 'D': 'AB', 'E': 'ABD', 'F': ''}


def canonical(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode('ascii')


def tool_digest():
    digest = sha256()
    root = Path(__file__).parent
    names = ['earth_search_g4_probe.py', 'earth_search_g4_live_probe.py', 'earth_search_g4_live_transport.py',
             'earth_search_g4_readiness_authority.py', 'earth_search_g4_readiness_windows.py',
             'earth_search_g4_readiness_meter.py']
    for name in names:
        digest.update(name.encode('ascii') + b'\0' + sha256((root / name).read_bytes()).digest())
    path = root.parents[1] / 'scripts/windows/winjob.py'
    digest.update(b'scripts/windows/winjob.py\0' + sha256(path.read_bytes()).digest())
    return digest.hexdigest()


@dataclass(frozen=True)
class Plan:
    keys: tuple[str, ...]
    actions: tuple[str, ...]
    tool_sha256: str
    head_keys: tuple[str, ...] = ()
    range_keys: tuple[str, ...] = ()
    window_keys: tuple[str, ...] = ()
    persist: bool = False
    limits: Limits = field(default_factory=Limits)
    requests: int = 26
    connect_seconds: int = 5
    read_seconds: int = 10
    working_bytes: int = MAX_MEMORY
    image_disk_bytes: int = 0
    evidence_bytes: int = 0
    byte_scope: str = 'undecided'
    version: str = VERSION
    policy: str = POLICY_VERSION
    item: str = ITEM
    collection: str = COLLECTION

    def fingerprint(self):
        return sha256(canonical(asdict(self))).hexdigest()


@dataclass(frozen=True)
class Grant:
    authorization_id: str
    issuer: str
    subject: str = field(repr=False)
    issued_at: datetime
    not_before: datetime
    expires_at: datetime
    nonce: str = field(repr=False)
    plan_fingerprint: str
    item: str
    collection: str
    keys: tuple[str, ...]
    actions: tuple[str, ...]
    withdrawn: bool
    proof: bytes = field(repr=False)

    def payload(self):
        data = {attr.name: getattr(self, attr.name) for attr in fields(self) if attr.name != 'proof'}
        for attr in ('issued_at', 'not_before', 'expires_at'):
            data[attr] = data[attr].astimezone(timezone.utc).isoformat(timespec='microseconds')
        return canonical(data)


class TrustedAuthority(Protocol):
    """Provider owns identity, trust anchors, revocation and a protected replay ledger."""

    def verify(self, issuer: str, payload: bytes, proof: bytes) -> bool:
        """Verify only pinned issuers and a proof over the canonical payload."""
        ...

    def runtime_subject(self) -> str:
        """Independently authenticated Windows SID or host subject."""
        ...

    def consume(self, issuer: str, authorization_id: str, nonce: str, expires_at: datetime) -> bool:
        """Atomically check revocation/expiry and durably claim this grant exactly once."""
        ...


def key_subset(keys, allowed):
    return (type(keys) is tuple and all(type(key) is str and key in allowed for key in keys)
            and len(keys) == len(set(keys)))


def validate_plan(plan):
    if (type(plan) is not Plan or (plan.item, plan.collection, plan.version, plan.policy)
            != (ITEM, COLLECTION, VERSION, POLICY_VERSION) or plan.tool_sha256 != tool_digest()
            or not key_subset(plan.actions, DEPENDENCIES) or not plan.actions):
        raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    if (not key_subset(plan.keys, ASSETS) or bool(plan.keys) != ('A' in plan.actions)
            or any(not set(DEPENDENCIES[action]) <= set(plan.actions) for action in plan.actions)):
        raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    for action, keys, allowed in (('C', plan.head_keys, plan.keys), ('D', plan.range_keys, plan.keys),
                                  ('E', plan.window_keys, plan.range_keys)):
        if not key_subset(keys, allowed) or bool(keys) != (action in plan.actions):
            raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    if type(plan.persist) is not bool or plan.persist != ('F' in plan.actions):
        raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    if (type(plan.limits) is not Limits or type(plan.image_disk_bytes) is not int or plan.image_disk_bytes != 0
            or type(plan.evidence_bytes) is not int or not 0 <= plan.evidence_bytes <= MIB
            or bool(plan.evidence_bytes) != plan.persist):
        raise ProbeError('FAIL_BUDGET')
    limits = [(getattr(plan.limits, attr.name), getattr(Limits(), attr.name)) for attr in fields(Limits)]
    limits += [(plan.requests, 26), (plan.connect_seconds, 5), (plan.read_seconds, 10),
               (plan.working_bytes, MAX_MEMORY)]
    if any(type(limit) is not int or not 0 < limit <= cap for limit, cap in limits):
        raise ProbeError('FAIL_BUDGET')


def utc(value):
    return type(value) is datetime and value.utcoffset() == timedelta(0)


def identifier(value):
    return type(value) is str and re.fullmatch(r'[A-Za-z0-9._:@-]{1,128}', value) is not None


def validate_and_consume(plan, grant, authority: TrustedAuthority | None, *, now):
    """Validate an exact plan, then claim it. This function has no transport or file output."""
    if (authority is None or type(grant) is not Grant or type(grant.proof) is not bytes
            or not 0 < len(grant.proof) <= 8192 or grant.withdrawn is not False
            or not all(identifier(value) for value in (grant.authorization_id, grant.issuer, grant.subject))
            or type(grant.nonce) is not str or not re.fullmatch(r'[0-9a-f]{64}', grant.nonce)
            or not all(utc(value) for value in (grant.issued_at, grant.not_before, grant.expires_at, now))
            or not grant.issued_at <= grant.not_before <= now < grant.expires_at):
        raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    validate_plan(plan)
    if (grant.plan_fingerprint, grant.item, grant.collection, grant.keys, grant.actions) != (
            plan.fingerprint(), plan.item, plan.collection, plan.keys, plan.actions):
        raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    try:
        trusted = (authority.verify(grant.issuer, grant.payload(), grant.proof) is True
                   and authority.runtime_subject() == grant.subject)
    except Exception:
        raise ProbeError('BLOCKED_NOT_AUTHORIZED') from None
    if not trusted:
        raise ProbeError('BLOCKED_NOT_AUTHORIZED')
    if 'E' in plan.actions:
        raise ProbeError('WINDOW_BLOCKED')
    if 'B' in plan.actions and plan.byte_scope != 'application_body':
        raise ProbeError('BLOCKED_BYTE_ACCOUNTING')
    try:
        consumed = authority.consume(grant.issuer, grant.authorization_id, grant.nonce, grant.expires_at)
    except Exception:
        raise ProbeError('BLOCKED_LEDGER') from None
    if consumed is not True:
        raise ProbeError('BLOCKED_REPLAY_OR_REVOKED')


def main(argv=None):
    parser = SafeArgumentParser(description='G4 local readiness only', allow_abbrev=False)
    parser.add_argument('--live', action='store_true')
    try:
        args = parser.parse_args(argv)
        denied = args.live
    except SystemExit as error:
        if error.code == 0:
            return 0
        denied = True
    print(json.dumps({'version': VERSION, 'status': 'BLOCKED_USER_DECISION' if denied else 'NOT_EXECUTED',
                      'remote_requests': 0, 'trusted_provider': False, 'asset_allowlist_size': 0}))
    return 2 if denied else 0


if __name__ == '__main__':
    raise SystemExit(main())
