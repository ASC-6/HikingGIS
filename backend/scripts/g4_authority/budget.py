"""Atomic reservations and the one body-read seam for protected exchanges."""
from dataclasses import dataclass

from scripts.earth_search_g4_probe import ProbeError
from .model import MAX_PARALLEL, MAX_REQUESTS


@dataclass(frozen=True)
class Reservation:
    plan_id: str
    request: object
    bytes_reserved: int
    run_until: int


class Budget:
    def __init__(self, ledger, clock):
        self.ledger = ledger
        self.clock = clock

    def reserve(self, plan_id, fingerprint, subject, request):
        denied = False
        with self.ledger.transaction(self.clock) as conn:
            plan, state = self.ledger.row(conn, plan_id, fingerprint, subject)
            self.ledger.require_state(state[0], {'CLAIMED', 'EXECUTING'})
            size = plan.authorize_request(request)
            if conn.execute("""SELECT 1 FROM requests WHERE id=? OR
                            (plan_id=? AND operation=? AND asset=? AND first_byte=? AND last_byte=?)""",
                            (request.request_id, plan_id, request.operation, request.asset,
                             request.first, request.last)).fetchone():
                raise ProbeError('BLOCKED_REQUEST_REPLAY')
            active, = conn.execute("SELECT COUNT(*) FROM requests WHERE state='STARTED'").fetchone()
            if active >= MAX_PARALLEL:
                raise ProbeError('IPC_BUSY')
            prior = list(conn.execute("""SELECT operation,asset,
                CASE WHEN state='SETTLED' THEN read_bytes ELSE reserved END
                FROM requests WHERE plan_id=?""", (plan_id,)))
            if self.exceeds(plan.limits, request, size, prior):
                conn.execute("UPDATE plans SET state='BUDGET_EXHAUSTED' WHERE id=?", (plan_id,))
                self.ledger._record(conn, request.request_id, request.operation, 'BUDGET_EXHAUSTED')
                denied = True
            else:
                conn.execute("""INSERT INTO requests VALUES (?,?,?,?,?,?,'STARTED',?,0)""",
                             (request.request_id, plan_id, request.operation, request.asset,
                              request.first, request.last, size))
                conn.execute("UPDATE plans SET state='EXECUTING' WHERE id=?", (plan_id,))
                self.ledger._record(conn, request.request_id, request.operation, 'RESERVED')
        if denied:
            raise ProbeError('BUDGET_EXHAUSTED')
        return Reservation(plan_id, request, size, state[3])

    @staticmethod
    def exceeds(limits, request, size, prior):
        if len(prior) >= MAX_REQUESTS:
            return True
        same_kind = [r for r in prior if r[0] == request.operation]
        if request.operation == 'item':
            return bool(same_kind) or size > limits.item_bytes
        if request.operation == 'head':
            return len(same_kind) >= limits.heads_total or size != 0
        same_asset = [r for r in same_kind if r[1] == request.asset]
        return (size > limits.range_bytes or len(same_kind) >= limits.ranges_total
                or len(same_asset) >= limits.ranges_per_asset
                or sum(r[2] for r in same_asset) + size > limits.asset_bytes
                or sum(r[2] for r in same_kind) + size > limits.all_bytes)

    @staticmethod
    def _row(conn, reservation):
        row = conn.execute("""SELECT requests.state, requests.reserved, requests.read_bytes, plans.state
                           FROM requests JOIN plans ON plans.id=requests.plan_id
                           WHERE requests.id=? AND plans.id=?""",
                           (reservation.request.request_id, reservation.plan_id)).fetchone()
        if row is None or row[0] != 'STARTED' or row[1] != reservation.bytes_reserved:
            raise ProbeError('STATE_UNTRUSTED')
        return row

    def checkpoint(self, reservation):
        with self.ledger.transaction(self.clock) as conn:
            _, limit, read, plan_state = self._row(conn, reservation)
            self.ledger.require_state(plan_state, {'EXECUTING'})
            return limit - read

    def charge(self, reservation, count, requested):
        overdelivered = False
        with self.ledger.transaction(self.clock) as conn:
            _, limit, read, _ = self._row(conn, reservation)
            if not count:
                return
            conn.execute('UPDATE requests SET read_bytes=? WHERE id=?',
                         (read + count, reservation.request.request_id))
            if read + count > limit or count > requested:
                conn.execute("UPDATE plans SET state='STATE_UNTRUSTED' WHERE id=?", (reservation.plan_id,))
                conn.execute('UPDATE control SET untrusted=1 WHERE singleton=1')
                self.ledger._record(conn, reservation.request.request_id, reservation.request.operation,
                                    'STATE_UNTRUSTED')
                overdelivered = True
        if overdelivered:
            raise ProbeError('STATE_UNTRUSTED')

    def settle(self, reservation, *, reliable):
        with self.ledger.transaction(self.clock) as conn:
            _, _, read, plan_state = self._row(conn, reservation)
            state = 'SETTLED' if reliable else 'UNKNOWN'
            conn.execute('UPDATE requests SET state=? WHERE id=?', (state, reservation.request.request_id))
            if not reliable and plan_state == 'EXECUTING':
                conn.execute("UPDATE plans SET state='INTERRUPTED' WHERE id=?", (reservation.plan_id,))
            self.ledger._record(conn, reservation.request.request_id, reservation.request.operation, state)
            return read if reliable else None


class BudgetedBody:
    def __init__(self, budget, reservation):
        self.budget = budget
        self.reservation = reservation

    def receive(self, channel, requested):
        allowance = self.budget.checkpoint(self.reservation)
        if not 0 < requested <= allowance:
            raise ProbeError('BUDGET_EXHAUSTED')
        chunk = channel.recv(requested)
        self.budget.charge(self.reservation, len(chunk), requested)
        return chunk
