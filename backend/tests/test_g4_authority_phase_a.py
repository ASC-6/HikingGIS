from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import BytesIO
import json
import sqlite3
import struct

import pytest

from scripts.earth_search_g4_probe import KIB, MIB, ProbeError, asset_target
from scripts.g4_authority.budget import Budget, BudgetedBody
from scripts.g4_authority.executor import ProtectedExecutor
from scripts.g4_authority.ipc import Dispatcher, MAX_MESSAGE, TestableHost
from scripts.g4_authority.ledger import Ledger
from scripts.g4_authority.model import DEFAULT_LIMITS, Peer, Request, canonical
from scripts.g4_authority.service import Authority
from scripts.g4_authority.windows_pipe import PipeConnection, PipePolicy

USER = Peer('S-1-5-21-100-200-300-1001', 1, 100)
ADMIN = Peer('S-1-5-21-100-200-300-1002', 2, 200, True)
TARGET = asset_target('https://e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com/synthetic.tif')
RANGE = Request('a' * 32, 'range', 'blue', 0, 3)
ITEM_REQUEST = Request('b' * 32, 'item')
HEAD = Request('c' * 32, 'head', 'blue')
PROPOSAL = {'actions': ['D', 'A', 'B', 'C'], 'assets': ['blue'], 'heads': ['blue'],
            'ranges': [['blue', 0, 3], ['blue', 4, 7]]}


class Wire:
    def __init__(self, status, headers, body=b''):
        self.inbound = BytesIO(f'HTTP/1.1 {status} Fixture\r\n'.encode() + headers + b'\r\n' + body)
        self.closed = False
        self.body_reads = []
        self.headers_end = self.inbound.getvalue().index(b'\r\n\r\n') + 4

    def recv(self, size):
        if self.inbound.tell() >= self.headers_end:
            self.body_reads.append(size)
        return self.inbound.read(size)

    def close(self):
        self.closed = True

    def send(self, data):
        return len(data)

    def pending(self):
        return None

    def settimeout(self, _):
        pass


@pytest.fixture
def service(tmp_path):
    pending = []
    seen = []

    def connect(host, _deadline, _timeout):
        seen.append(host)
        return pending.pop(0)

    executor = ProtectedExecutor(connect, {'blue': TARGET})
    ledger = Ledger.create(tmp_path / 'authority.sqlite', executor.policy)
    clock = [1000]
    authority = Authority(ledger, policy=executor.policy, client_sids={USER.sid}, approver_sids={ADMIN.sid},
                          executor=executor, clock=lambda: clock[0])
    return authority, clock, pending, seen


def approved(authority, proposal=PROPOSAL):
    data = authority.prepare(USER, proposal)
    ids = data['plan_id'], data['fingerprint']
    return ids, authority.approve(ADMIN, *ids)


def claimed(authority, proposal=PROPOSAL):
    ids, grant = approved(authority, proposal)
    authority.claim(USER, *ids, grant.nonce)
    return ids


def invoke(dispatcher, op, params, peer=USER):
    return json.loads(dispatcher.dispatch(canonical({'version': 1, 'op': op, 'request_id': 'f' * 32,
                                                     'parameters': params}), peer))


def test_ipc_strict_identity_roles_and_approval(service):
    authority, _, _, seen = service
    dispatcher = Dispatcher(authority)
    draft = invoke(dispatcher, 'submit', {'proposal': PROPOSAL})['result']
    scope = {key: draft[key] for key in ('plan_id', 'fingerprint')}
    rejected = invoke(dispatcher, 'approve', scope)
    assert rejected['status'] == 'BLOCKED_APPROVER'
    assert len(rejected['audit_id']) == 32 and rejected['result'] is None
    assert invoke(dispatcher, 'approve', scope, replace(ADMIN, elevated=False))['status'] == 'BLOCKED_APPROVER'
    assert invoke(dispatcher, 'submit', {'proposal': PROPOSAL}, ADMIN)['status'] == 'BLOCKED_IDENTITY'
    assert invoke(dispatcher, 'submit', {'proposal': PROPOSAL, 'approved': True})['status'] == 'IPC_MESSAGE_INVALID'
    assert invoke(dispatcher, 'review', scope, ADMIN)['result']['proposal']['actions'] == ['A', 'B', 'C', 'D']
    grant = invoke(dispatcher, 'approve', scope, ADMIN)['result']
    assert invoke(dispatcher, 'claim', {**scope, 'nonce': '0'*64})['status'] == 'BLOCKED_NONCE'
    assert invoke(dispatcher, 'claim', {**scope, 'nonce': grant['nonce']}, replace(USER, pid=8))['status'] == 'BLOCKED_PLAN'
    assert invoke(dispatcher, 'claim', {**scope, 'nonce': grant['nonce']},
                  replace(USER, process_created=USER.process_created + 1))['status'] == 'BLOCKED_PLAN'
    assert invoke(dispatcher, 'claim', {**scope, 'fingerprint': '0'*64, 'nonce': grant['nonce']})['status'] == 'BLOCKED_PLAN'
    assert invoke(dispatcher, 'claim', {**scope, 'nonce': grant['nonce']})['status'] == 'OK'
    assert invoke(dispatcher, 'claim', {**scope, 'nonce': grant['nonce']})['status'] == 'BLOCKED_REPLAY'
    assert grant['nonce'].encode() not in authority.ledger.path.read_bytes()
    assert not seen


@pytest.mark.parametrize('frame', [b'{"version":1,"version":1}', b'\xff', b'{"version":NaN}',
                                   b'{' + b' '*MAX_MESSAGE, b'[]'])
def test_ipc_rejects_bad_messages(service, frame):
    authority, _, _, _ = service
    result = json.loads(Dispatcher(authority).dispatch(frame, USER))
    assert result['status'] in ('IPC_SIZE', 'IPC_MESSAGE_INVALID') and result['result'] is None


@pytest.mark.parametrize('error,expected', [(TimeoutError, 'IPC_TIMEOUT'), (EOFError, 'IPC_DISCONNECTED')])
def test_channel_failure_closes_without_dispatch(service, error, expected):
    authority, _, _, seen = service

    class Channel:
        closed = False

        def receive_frame(self, _size, _timeout):
            raise error()

        def close(self):
            self.closed = True

    channel = Channel()
    with pytest.raises(ProbeError, match=expected):
        TestableHost(Dispatcher(authority)).handle(channel)
    assert channel.closed and not seen


def test_framed_host_uses_transport_peer(service):
    authority, _, _, _ = service
    data = canonical({'version': 1, 'op': 'submit', 'request_id': 'd'*32,
                     'parameters': {'proposal': PROPOSAL}})

    class Pipe:
        closed = False

        def __init__(self):
            self.incoming = BytesIO(struct.pack('!I', len(data)) + data)
            self.outgoing = bytearray()

        def read_available(self, handle, size):
            return self.incoming.read(min(size, 7))

        def write_available(self, handle, payload):
            self.outgoing.extend(payload[:11])
            return min(11, len(payload))

        def peer(self, handle):
            return USER

        def disconnect(self, handle):
            self.closed = True

    native = Pipe()
    TestableHost(Dispatcher(authority)).handle(PipeConnection(native, 1))
    n, = struct.unpack('!I', native.outgoing[:4])
    assert native.closed and n == len(native.outgoing) - 4
    assert json.loads(native.outgoing[4:])['result']['state'] == 'DRAFT'
    dacl = PipePolicy('S-1-5-80-1-2-3-4-5', (USER.sid,), (ADMIN.sid,)).descriptor()
    assert ';;;WD)' not in dacl and dacl.count('0x12019b') == 2


def test_one_claim_with_concurrent_race(service):
    authority, _, _, _ = service
    ids, grant = approved(authority)

    def claim(_):
        try:
            return authority.claim(USER, *ids, grant.nonce)['state']
        except ProbeError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(claim, range(16)))
    assert outcomes.count('CLAIMED') == 1 and outcomes.count('BLOCKED_REPLAY') == 15


def test_expired_revoked_and_unavailable(service):
    authority, clock, _, seen = service
    ids, grant = approved(authority)
    clock[0] = grant.expires
    with pytest.raises(ProbeError, match='EXPIRED'):
        authority.claim(USER, *ids, grant.nonce)
    ids, grant = approved(authority)
    authority.revoke(ADMIN, *ids)
    with pytest.raises(ProbeError, match='REVOKED'):
        authority.claim(USER, *ids, grant.nonce)
    authority.executor = None
    with pytest.raises(ProbeError, match='BLOCKED_TRANSPORT_UNPROVEN'):
        authority.execute(USER, *ids, RANGE)
    assert not seen


def test_only_elevated_approver_can_reject_an_issued_plan(service):
    authority, _, _, _ = service
    ids, grant = approved(authority)
    dispatcher = Dispatcher(authority)
    scope = {'plan_id': ids[0], 'fingerprint': ids[1]}
    assert invoke(dispatcher, 'reject', scope)['status'] == 'BLOCKED_APPROVER'
    assert invoke(dispatcher, 'reject', scope, ADMIN)['result']['state'] == 'REJECTED'
    with pytest.raises(ProbeError, match='REJECTED'):
        authority.claim(USER, *ids, grant.nonce)


def test_missing_corrupt_incompatible_and_rollback_latch(service, tmp_path):
    authority, clock, _, _ = service
    policy = authority.policy
    path = tmp_path / 'missing.sqlite'
    with pytest.raises(ProbeError, match='STATE_UNTRUSTED'):
        Ledger.reopen(path, policy)
    assert not path.exists()
    path.write_bytes(b'not sqlite')
    with pytest.raises(ProbeError, match='STATE_UNTRUSTED'):
        Ledger.reopen(path, policy)
    incompatible = Ledger.create(tmp_path / 'different.sqlite', policy)
    with sqlite3.connect(incompatible.path) as db:
        db.execute('PRAGMA user_version=7')
    db.close()
    with pytest.raises(ProbeError, match='STATE_UNTRUSTED'):
        Ledger.reopen(incompatible.path, policy)
    claimed(authority)
    clock[0] -= 1
    with pytest.raises(ProbeError, match='STATE_UNTRUSTED'):
        authority.prepare(USER, PROPOSAL)
    with pytest.raises(ProbeError, match='STATE_UNTRUSTED'):
        Ledger.reopen(authority.ledger.path, policy)


def test_missing_active_ledger_fails_closed(service):
    authority, _, _, seen = service
    ids = claimed(authority)
    authority.ledger.path.rename(authority.ledger.path.with_suffix('.removed'))
    with pytest.raises(ProbeError, match='STATE_UNTRUSTED'):
        authority.execute(USER, *ids, RANGE)
    assert not authority.ledger.path.exists() and not seen


def test_interrupted_write_and_restart_unknown_reservation(service):
    authority, _, _, _ = service
    ids = claimed(authority)
    with pytest.raises(RuntimeError):
        with authority.ledger.transaction(authority.clock) as conn:
            conn.execute("UPDATE plans SET state='COMPLETED' WHERE id=?", ids[:1])
            raise RuntimeError('synthetic process interrupt')
    assert authority.status(USER, *ids)['state'] == 'CLAIMED'
    budget = Budget(authority.ledger, authority.clock)
    slot = budget.reserve(*ids, USER.binding, RANGE)
    budget.charge(slot, 2, 4)
    reopened = Ledger.reopen(authority.ledger.path, authority.policy)
    with pytest.raises(ProbeError, match='STATE_UNTRUSTED'):
        budget.checkpoint(slot)
    assert reopened.status(*ids, USER.binding, authority.clock)['state'] == 'INTERRUPTED'
    with reopened.transaction() as conn:
        assert conn.execute('SELECT state,reserved,read_bytes FROM requests').fetchone() == ('UNKNOWN', 4, 2)


def test_no_signed_endpoint_or_private_values_in_client_reply(service):
    authority, _, pending, _ = service
    scope = claimed(authority)
    pending.extend([Wire(200, b'Content-Length: 4\r\nContent-Type: application/json\r\n', b'test'),
                    Wire(206, b'Content-Range: bytes 0-3/20\r\nContent-Length: 4\r\n', b'data'),
                    Wire(200, b'Content-Length: 20\r\n', b'ignored')])
    assert authority.execute(USER, *scope, ITEM_REQUEST)['body_bytes'] == 4
    result = authority.execute(USER, *scope, RANGE)
    assert result == {'outcome': 'OK', 'http_status': 206, 'body_bytes': 4}
    assert authority.execute(USER, *scope, HEAD)['body_bytes'] == 0
    assert authority.complete(USER, *scope)['state'] == 'COMPLETED'
    assert 'data' not in repr(result) and 'amazon' not in repr(result)


@pytest.mark.parametrize('http,headers,error', [
    (200, b'Content-Length: 10\r\n', 'FAIL_RANGE'),
    (206, b'Content-Range: bytes 0-3/20\r\n', 'FAIL_LENGTH'),
    (206, b'Content-Range: bytes 0-3/20\r\nContent-Length: 4\r\nTransfer-Encoding: chunked\r\n', 'FAIL_FRAMING'),
    (206, b'Content-Range: bytes 0-3/20\r\nContent-Length: 4\r\nContent-Encoding: gzip\r\n', 'FAIL_ENCODING'),
    (302, b'Location: https://not-executed.invalid/\r\n', 'BLOCKED_REDIRECT'),
    (503, b'Content-Length: 10\r\n', 'FAIL_UPSTREAM'),
])
def test_response_fails_before_body_without_retry(service, http, headers, error):
    authority, _, pending, seen = service
    ids = claimed(authority)
    wire = Wire(http, headers, b'synthetic!')
    pending.append(wire)
    assert authority.execute(USER, *ids, RANGE)['outcome'] == error
    assert wire.closed and wire.body_reads == [] and len(seen) == 1
    with pytest.raises(ProbeError, match='BLOCKED_REQUEST_REPLAY'):
        authority.execute(USER, *ids, replace(RANGE, request_id='9'*32))
    assert len(seen) == 1


def test_item_limit_and_asset_reservations_are_independent(service):
    authority, _, pending, _ = service
    ids = claimed(authority)
    wire = Wire(200, b'Content-Type: application/json\r\nContent-Length: 131073\r\n', b'test')
    pending.append(wire)
    result = authority.execute(USER, *ids, ITEM_REQUEST)
    assert result['outcome'] == 'FAIL_LENGTH' and wire.body_reads == []
    budget = Budget(authority.ledger, authority.clock)
    slot = budget.reserve(*ids, USER.binding, RANGE)
    assert budget.checkpoint(slot) == 4
    assert budget.settle(slot, reliable=True) == 0


def test_concurrent_request_reservation_and_interrupted_receipt(service):
    authority, _, pending, _ = service
    ids = claimed(authority)
    budget = Budget(authority.ledger, authority.clock)

    def reserve(n):
        try:
            return budget.reserve(*ids, USER.binding, replace(RANGE, request_id=f'{n:032x}'))
        except ProbeError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(pool.map(reserve, range(1, 9)))
    assert outcomes.count('BLOCKED_REQUEST_REPLAY') == 7
    slot = next(value for value in outcomes if value != 'BLOCKED_REQUEST_REPLAY')
    assert budget.settle(slot, reliable=True) == 0
    other = replace(RANGE, request_id='e'*32, first=4, last=7)
    wire = Wire(206, b'Content-Range: bytes 4-7/20\r\nContent-Length: 4\r\n', b'x')
    pending.append(wire)
    assert authority.execute(USER, *ids, other)['body_bytes'] is None
    assert wire.closed and authority.status(USER, *ids)['state'] == 'INTERRUPTED'
    with authority.ledger.transaction() as conn:
        assert conn.execute('SELECT reserved,read_bytes,state FROM requests WHERE id=?',
                            (other.request_id,)).fetchone() == (4, 1, 'UNKNOWN')


def test_request_asset_and_plan_limits_and_stop_at_next_chunk(service):
    authority, _, _, _ = service
    ids = claimed(authority)
    budget = Budget(authority.ledger, authority.clock)
    slot = budget.reserve(*ids, USER.binding, RANGE)
    # After three bytes, a two-byte read must not reach the channel.
    budget.charge(slot, 3, 3)
    with pytest.raises(ProbeError, match='BUDGET_EXHAUSTED'):
        BudgetedBody(budget, slot).receive(None, 2)
    limits = DEFAULT_LIMITS
    assert Budget.exceeds(limits, RANGE, limits.range_bytes + 1, [])
    assert Budget.exceeds(limits, RANGE, 4, [('range', 'blue', 2*MIB-3)])
    assert Budget.exceeds(limits, RANGE, 4, [('range', 'green', 10*MIB-3)])
    assert not Budget.exceeds(limits, RANGE, 4, [('item', '', 128*KIB)])
    assert Budget.exceeds(limits, ITEM_REQUEST, 128*KIB+1, [])
    assert DEFAULT_LIMITS.range_bytes == 512*KIB
    assert budget.settle(slot, reliable=True) == 3


@pytest.mark.parametrize('cap', ['asset_bytes', 'all_bytes'])
def test_different_ranges_cannot_concurrently_spend_the_same_remaining_budget(service, cap):
    authority, _, _, _ = service
    ids = claimed(authority, {**PROPOSAL, 'caps': {cap: 4}})
    budget = Budget(authority.ledger, authority.clock)

    def reserve(request):
        try:
            return budget.reserve(*ids, USER.binding, request)
        except ProbeError as error:
            return error.code

    second = replace(RANGE, request_id='7'*32, first=4, last=7)
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(reserve, [RANGE, second]))
    assert outcomes.count('BUDGET_EXHAUSTED') == 1
    with authority.ledger.transaction() as conn:
        assert conn.execute('SELECT COUNT(*), SUM(reserved) FROM requests').fetchone() == (1, 4)
    assert authority.status(USER, *ids)['state'] == 'BUDGET_EXHAUSTED'


def test_server_caps_cannot_be_raised(service):
    authority, _, _, _ = service
    for parameter, limit in [('range_bytes', 512*KIB), ('asset_bytes', 2*MIB),
                             ('all_bytes', 10*MIB), ('item_bytes', 128*KIB)]:
        with pytest.raises(ProbeError, match='FAIL_BUDGET'):
            authority.prepare(USER, {**PROPOSAL, 'caps': {parameter: limit + 1}})


def test_no_targets_or_window_in_default_policy(tmp_path):
    executor = ProtectedExecutor(lambda *_: pytest.fail('network path reached'), {})
    authority = Authority(Ledger.create(tmp_path/'empty.sqlite', executor.policy), policy=executor.policy,
                          client_sids={USER.sid}, approver_sids={ADMIN.sid}, executor=executor)
    with pytest.raises(ProbeError, match='BLOCKED_HOST'):
        authority.prepare(USER, PROPOSAL)
    with pytest.raises(ProbeError, match='WINDOW_BLOCKED'):
        authority.prepare(USER, {**PROPOSAL, 'actions': ['A', 'E']})
