"""Service-owned SQLite state. Open existing state explicitly and fail closed."""
from contextlib import contextmanager
from pathlib import Path
from secrets import compare_digest, token_hex
import json
import sqlite3

from scripts.earth_search_g4_probe import ProbeError
from .model import Plan, canonical, digest, identifier

SCHEMA_VERSION = 1
DDL = {
    'control': """CREATE TABLE control (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), policy TEXT NOT NULL, owner TEXT NOT NULL,
        high_water INTEGER NOT NULL, untrusted INTEGER NOT NULL CHECK(untrusted IN (0,1))
    )""",
    'plans': """CREATE TABLE plans (
        id TEXT PRIMARY KEY, subject TEXT NOT NULL, proposal BLOB NOT NULL, fingerprint TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('DRAFT','ISSUED','CLAIMED','EXECUTING','COMPLETED','REJECTED',
            'EXPIRED','REVOKED','BUDGET_EXHAUSTED','INTERRUPTED','STATE_UNTRUSTED')),
        nonce TEXT UNIQUE, expires INTEGER, run_until INTEGER
    )""",
    'requests': """CREATE TABLE requests (
        id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES plans(id), operation TEXT NOT NULL,
        asset TEXT NOT NULL, first_byte INTEGER NOT NULL, last_byte INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('STARTED','SETTLED','UNKNOWN')),
        reserved INTEGER NOT NULL CHECK(reserved>=0), read_bytes INTEGER NOT NULL DEFAULT 0 CHECK(read_bytes>=0),
        UNIQUE(plan_id, operation, asset, first_byte, last_byte)
    )""",
    'events': """CREATE TABLE events (
        seq INTEGER PRIMARY KEY, at_time INTEGER NOT NULL, audit_id TEXT NOT NULL,
        operation TEXT NOT NULL, outcome TEXT NOT NULL
    )""",
}
TERMINAL = {'COMPLETED', 'REJECTED', 'EXPIRED', 'REVOKED', 'BUDGET_EXHAUSTED', 'INTERRUPTED', 'STATE_UNTRUSTED'}


class Ledger:
    def __init__(self, path, policy):
        self.path = Path(path).absolute()
        self.policy = policy
        if not identifier(policy, 64):
            raise ProbeError('BLOCKED_CONFIGURATION')
        self.owner = token_hex(16)
        self._identity = None
        self._schema_cookie = None

    @classmethod
    def create(cls, path, policy):
        ledger = cls(path, policy)
        try:
            if ledger.path.resolve() != ledger.path or not ledger.path.parent.is_dir():
                raise ProbeError('STATE_UNTRUSTED')
            with ledger.path.open('xb'):
                pass
            ledger._identity = ledger._identity_at_path()
            with ledger._connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                for sql in DDL.values():
                    conn.execute(sql)
                conn.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
                conn.execute('INSERT INTO control VALUES (1, ?, ?, 0, 0)', (policy, ledger.owner))
                conn.commit()
                ledger._schema_cookie = conn.execute('PRAGMA schema_version').fetchone()[0]
        except (OSError, sqlite3.Error):
            raise ProbeError('STATE_UNTRUSTED') from None
        return ledger

    @classmethod
    def reopen(cls, path, policy):
        ledger = cls(path, policy)
        try:
            ledger._identity = ledger._identity_at_path()
            with ledger._connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                if conn.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                    raise ProbeError('STATE_UNTRUSTED')
                if conn.execute('PRAGMA foreign_key_check').fetchone() is not None:
                    raise ProbeError('STATE_UNTRUSTED')
                definitions = dict(conn.execute('SELECT name,sql FROM sqlite_master WHERE sql IS NOT NULL'))
                if definitions != DDL or conn.execute('PRAGMA user_version').fetchone()[0] != SCHEMA_VERSION:
                    raise ProbeError('STATE_UNTRUSTED')
                control = conn.execute('SELECT policy, untrusted FROM control WHERE singleton=1').fetchone()
                if control != (policy, 0):
                    raise ProbeError('STATE_UNTRUSTED')
                for row in conn.execute('SELECT proposal,fingerprint FROM plans'):
                    ledger._decode_plan(*row)
                conn.execute("UPDATE requests SET state='UNKNOWN' WHERE state='STARTED'")
                conn.execute("""UPDATE plans SET state='INTERRUPTED'
                             WHERE state IN ('ISSUED','CLAIMED','EXECUTING')""")
                conn.execute('UPDATE control SET owner=? WHERE singleton=1', (ledger.owner,))
                ledger._record(conn, ledger.owner, 'recovery', 'INTERRUPTED_UNKNOWN')
                conn.commit()
                ledger._schema_cookie = conn.execute('PRAGMA schema_version').fetchone()[0]
        except (OSError, sqlite3.Error):
            raise ProbeError('STATE_UNTRUSTED') from None
        return ledger

    def _identity_at_path(self):
        if self.path.resolve(strict=True) != self.path or not self.path.is_file():
            raise ProbeError('STATE_UNTRUSTED')
        stat = self.path.stat()
        return stat.st_dev, stat.st_ino

    @contextmanager
    def _connection(self):
        if self._identity_at_path() != self._identity:
            raise ProbeError('STATE_UNTRUSTED')
        conn = sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True, timeout=2, isolation_level=None)
        try:
            if self._identity_at_path() != self._identity:
                raise ProbeError('STATE_UNTRUSTED')
            conn.execute('PRAGMA foreign_keys=ON')
            conn.execute('PRAGMA synchronous=FULL')
            conn.execute('PRAGMA trusted_schema=OFF')
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self, now=None):
        try:
            with self._connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                if (conn.execute('PRAGMA user_version').fetchone()[0] != SCHEMA_VERSION
                        or conn.execute('PRAGMA schema_version').fetchone()[0] != self._schema_cookie):
                    raise ProbeError('STATE_UNTRUSTED')
                control = conn.execute('SELECT policy,owner,high_water,untrusted FROM control WHERE singleton=1').fetchone()
                if control is None or control[:2] != (self.policy, self.owner) or control[3] != 0:
                    raise ProbeError('STATE_UNTRUSTED')
                if now is not None:
                    if callable(now):
                        now = int(now())
                    if type(now) is not int or not 0 <= now < 2**63:
                        raise ProbeError('STATE_UNTRUSTED')
                    if now < control[2]:
                        conn.execute('UPDATE control SET untrusted=1 WHERE singleton=1')
                        self._record(conn, token_hex(16), 'clock', 'STATE_UNTRUSTED')
                        conn.commit()
                        raise ProbeError('STATE_UNTRUSTED')
                    conn.execute('UPDATE control SET high_water=? WHERE singleton=1', (now,))
                    conn.execute("""UPDATE plans SET state='EXPIRED' WHERE
                                 (state='ISSUED' AND expires<=?)
                                 OR (state IN ('CLAIMED','EXECUTING') AND run_until<=?)""", (now, now))
                conn.execute('SAVEPOINT work')
                try:
                    yield conn
                except ProbeError:
                    conn.execute('ROLLBACK TO work')
                    conn.commit()
                    raise
                conn.commit()
        except (OSError, sqlite3.Error):
            raise ProbeError('STATE_UNTRUSTED') from None

    def _decode_plan(self, proposal, fingerprint):
        try:
            plan = Plan.normalize(json.loads(proposal), self.policy)
            if canonical(plan.proposal) != proposal or not compare_digest(plan.fingerprint, fingerprint):
                raise ProbeError('STATE_UNTRUSTED')
            return plan
        except (TypeError, ValueError, ProbeError):
            raise ProbeError('STATE_UNTRUSTED') from None

    def row(self, conn, plan_id, fingerprint, subject=None):
        row = conn.execute("""SELECT subject,proposal,fingerprint,state,nonce,expires,run_until
                           FROM plans WHERE id=?""", (plan_id,)).fetchone()
        if row is None or row[2] != fingerprint or (subject is not None and row[0] != subject):
            raise ProbeError('BLOCKED_PLAN')
        if (not identifier(row[0], 64) or
                (row[3] in ('ISSUED', 'CLAIMED', 'EXECUTING') and
                 (not identifier(row[4], 64) or type(row[5]) is not int)) or
                (row[3] in ('CLAIMED', 'EXECUTING') and type(row[6]) is not int)):
            raise ProbeError('STATE_UNTRUSTED')
        return self._decode_plan(row[1], row[2]), row[3:]

    @staticmethod
    def require_state(state, allowed):
        if state not in allowed:
            raise ProbeError(state if state in TERMINAL else 'BLOCKED_TRANSITION')

    @staticmethod
    def _record(conn, audit_id, operation, status):
        conn.execute("""INSERT INTO events (at_time,audit_id,operation,outcome)
                     SELECT high_water,?,?,? FROM control""", (audit_id, operation, status))

    def event(self, audit_id, operation, status):
        with self.transaction() as conn:
            self._record(conn, audit_id, operation, status)

    def draft(self, plan_id, subject, plan, now):
        with self.transaction(now) as conn:
            conn.execute('INSERT INTO plans VALUES (?,?,?,?,?,NULL,NULL,NULL)',
                         (plan_id, subject, canonical(plan.proposal), plan.fingerprint, 'DRAFT'))

    def review(self, plan_id, fingerprint, now):
        with self.transaction(now) as conn:
            plan, state = self.row(conn, plan_id, fingerprint)
            return {'plan_id': plan_id, 'fingerprint': fingerprint, 'proposal': plan.proposal, 'state': state[0]}

    def issue(self, plan_id, fingerprint, nonce, ttl, now):
        with self.transaction(now) as conn:
            _, state = self.row(conn, plan_id, fingerprint)
            self.require_state(state[0], {'DRAFT'})
            current, = conn.execute('SELECT high_water FROM control').fetchone()
            expires = current + ttl
            conn.execute("UPDATE plans SET state='ISSUED',nonce=?,expires=? WHERE id=?",
                         (digest(nonce), expires, plan_id))
            self._record(conn, plan_id, 'approve', 'ISSUED')
            return expires

    def claim(self, plan_id, fingerprint, subject, nonce, now):
        with self.transaction(now) as conn:
            plan, (state, nonce_hash, expires, _) = self.row(conn, plan_id, fingerprint, subject)
            if state in ('CLAIMED', 'EXECUTING', 'COMPLETED'):
                raise ProbeError('BLOCKED_REPLAY')
            self.require_state(state, {'ISSUED'})
            if not compare_digest(nonce_hash, digest(nonce)):
                raise ProbeError('BLOCKED_NONCE')
            current, = conn.execute('SELECT high_water FROM control').fetchone()
            conn.execute("UPDATE plans SET state='CLAIMED',run_until=? WHERE id=?",
                         (min(expires, current + plan.limits.seconds), plan_id))
            self._record(conn, plan_id, 'claim', 'CLAIMED')

    def status(self, plan_id, fingerprint, subject, now):
        with self.transaction(now) as conn:
            _, state = self.row(conn, plan_id, fingerprint, subject)
            return {'state': state[0]}

    def revoke(self, plan_id, fingerprint, now):
        with self.transaction(now) as conn:
            _, state = self.row(conn, plan_id, fingerprint)
            self.require_state(state[0], {'DRAFT', 'ISSUED', 'CLAIMED', 'EXECUTING'})
            conn.execute("UPDATE plans SET state='REVOKED' WHERE id=?", (plan_id,))
            self._record(conn, plan_id, 'revoke', 'REVOKED')

    def reject(self, plan_id, fingerprint, now):
        with self.transaction(now) as conn:
            _, state = self.row(conn, plan_id, fingerprint)
            self.require_state(state[0], {'DRAFT', 'ISSUED'})
            conn.execute("UPDATE plans SET state='REJECTED' WHERE id=?", (plan_id,))
            self._record(conn, plan_id, 'reject', 'REJECTED')

    def complete(self, plan_id, fingerprint, subject, now):
        with self.transaction(now) as conn:
            _, state = self.row(conn, plan_id, fingerprint, subject)
            self.require_state(state[0], {'CLAIMED', 'EXECUTING'})
            if conn.execute("SELECT 1 FROM requests WHERE plan_id=? AND state='STARTED'", (plan_id,)).fetchone():
                raise ProbeError('BLOCKED_TRANSITION')
            conn.execute("UPDATE plans SET state='COMPLETED' WHERE id=?", (plan_id,))
            self._record(conn, plan_id, 'complete', 'COMPLETED')
