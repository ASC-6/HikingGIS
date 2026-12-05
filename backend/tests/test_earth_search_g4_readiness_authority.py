"""Offline protocol tests. The fixture cannot be selected from the runtime CLI."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

import pytest

from scripts.earth_search_g4_probe import ASSETS, COLLECTION, ITEM, ProbeError
from scripts.earth_search_g4_readiness_authority import Grant, Plan, main, tool_digest, validate_and_consume

NOW = datetime(2026, 11, 23, 1, tzinfo=timezone.utc)
SUBJECT = 'S-1-5-21-100-200-300-1000'


class FixtureAuthority:
    """Inert test double. The temporary file is not a trusted ledger."""

    def __init__(self, directory):
        self.directory = directory
        self.expected = None
        self.subject = SUBJECT
        self.revoked = False

    def verify(self, issuer, payload, proof):
        return issuer == 'fixture' and (payload, proof) == self.expected

    def runtime_subject(self):
        return self.subject

    def marker(self, issuer, nonce):
        return self.directory / sha256(f'{issuer}:{nonce}'.encode()).hexdigest()

    def consume(self, issuer, authorization_id, nonce, expires_at):
        if self.revoked:
            return False
        try:
            with self.marker(issuer, nonce).open('xb') as file:
                file.write(b'consumed\n')
                file.flush()
                os.fsync(file.fileno())
        except FileExistsError:
            return False
        return True


@pytest.fixture
def scope(tmp_path):
    plan = Plan(ASSETS[:1], ('A', 'B', 'D'), tool_digest(), range_keys=ASSETS[:1], byte_scope='application_body')
    grant = Grant('synthetic', 'fixture', SUBJECT, NOW - timedelta(seconds=2), NOW - timedelta(seconds=1),
                  NOW + timedelta(minutes=2), secrets.token_hex(32), plan.fingerprint(), ITEM, COLLECTION,
                  plan.keys, plan.actions, False, b'opaque-fixture-only')
    auth = FixtureAuthority(tmp_path)
    auth.expected = (grant.payload(), grant.proof)
    return plan, grant, auth


def matching_grant(plan, grant, auth):
    grant = replace(grant, plan_fingerprint=plan.fingerprint(), actions=plan.actions, keys=plan.keys)
    auth.expected = (grant.payload(), grant.proof)
    return grant


def outcome(plan, grant, auth):
    try:
        validate_and_consume(plan, grant, auth, now=NOW)
    except ProbeError as error:
        return error.code
    return 'CONSUMED'


def test_cli_default_and_untrusted_inputs(capsys, monkeypatch):
    monkeypatch.setenv('HIKINGGIS_G4_LIVE', 'true')
    monkeypatch.setenv('HIKINGGIS_G4_APPROVAL', json.dumps({'approved': True}))
    for args, code, status in (([], 0, 'NOT_EXECUTED'), (['--live'], 2, 'BLOCKED_USER_DECISION'),
                               (['--live', 'test.fixture'], 2, 'BLOCKED_USER_DECISION')):
        assert main(args) == code
        data = json.loads(capsys.readouterr().out)
        assert (data['status'], data['remote_requests'], data['asset_allowlist_size']) == (status, 0, 0)


@pytest.mark.parametrize('change', ['missing', 'no-provider', 'proof-missing', 'proof-invalid', 'issuer', 'expired',
                                    'future', 'withdrawn', 'subject', 'nonce', 'timezone', 'revoked'])
def test_untrusted_grant(scope, change):
    plan, grant, auth = scope
    expected = 'BLOCKED_NOT_AUTHORIZED'
    if change == 'missing':
        grant = {'approved': True}
    elif change == 'no-provider':
        auth = None
    elif change == 'subject':
        auth.subject = 'S-1-5-21-999'
    elif change == 'revoked':
        auth.revoked = True
        expected = 'BLOCKED_REPLAY_OR_REVOKED'
    else:
        changes = {'proof-missing': ('proof', b''), 'proof-invalid': ('proof', b'changed'),
                   'issuer': ('issuer', 'other'), 'expired': ('expires_at', NOW),
                   'future': ('not_before', NOW + timedelta(seconds=2)), 'withdrawn': ('withdrawn', True),
                   'nonce': ('nonce', 'guess'), 'timezone': ('issued_at', NOW.replace(tzinfo=None))}
        key, value = changes[change]
        grant = replace(grant, **{key: value})
    assert outcome(plan, grant, auth) == expected
    if auth:
        assert not list(auth.directory.iterdir())


@pytest.mark.parametrize('change,status', [({'keys': ASSETS[:2]}, 'BLOCKED_NOT_AUTHORIZED'),
    ({'actions': ('A', 'B', 'C', 'D'), 'head_keys': ASSETS[:1]}, 'BLOCKED_NOT_AUTHORIZED'),
    ({'persist': True}, 'BLOCKED_NOT_AUTHORIZED'), ({'requests': 25}, 'BLOCKED_NOT_AUTHORIZED'),
    ({'requests': 27}, 'FAIL_BUDGET'), ({'read_seconds': True}, 'FAIL_BUDGET'),
    ({'image_disk_bytes': 1}, 'FAIL_BUDGET'), ({'collection': 'wrong'}, 'BLOCKED_NOT_AUTHORIZED'),
    ({'policy': 'other'}, 'BLOCKED_NOT_AUTHORIZED'), ({'tool_sha256': '0' * 64}, 'BLOCKED_NOT_AUTHORIZED')])
def test_plan_change_invalidates_grant(scope, change, status):
    plan, grant, auth = scope
    changed = replace(plan, **change)
    assert changed.fingerprint() != plan.fingerprint()
    assert outcome(changed, grant, auth) == status


@pytest.mark.parametrize('actions,expected', [(('A',), 'CONSUMED'), (('A', 'B'), 'CONSUMED'),
    (('A', 'B', 'C'), 'CONSUMED'), (('A', 'B', 'D'), 'CONSUMED'), (('F',), 'CONSUMED'),
    (('B',), 'BLOCKED_NOT_AUTHORIZED'), (('A', 'C'), 'BLOCKED_NOT_AUTHORIZED'),
    (('A', 'D'), 'BLOCKED_NOT_AUTHORIZED'), (('A', 'B', 'E'), 'BLOCKED_NOT_AUTHORIZED'),
    (('A', 'B', 'D', 'E'), 'WINDOW_BLOCKED')])
def test_partial_and_dependent_scopes(scope, actions, expected):
    plan, grant, auth = scope
    plan = replace(plan, actions=actions, keys=ASSETS[:1] if 'A' in actions else (),
                   head_keys=ASSETS[:1] if 'C' in actions else (), range_keys=ASSETS[:1] if 'D' in actions else (),
                   window_keys=ASSETS[:1] if 'E' in actions else (), persist='F' in actions,
                   evidence_bytes=1024 if 'F' in actions else 0)
    assert outcome(plan, matching_grant(plan, grant, auth), auth) == expected


@pytest.mark.parametrize('scope_value', ['undecided', 'wire'])
def test_unproven_byte_scope_stops_before_claim(scope, scope_value):
    plan, grant, auth = scope
    plan = replace(plan, byte_scope=scope_value)
    assert outcome(plan, matching_grant(plan, grant, auth), auth) == 'BLOCKED_BYTE_ACCOUNTING'
    assert not list(auth.directory.iterdir())


def test_concurrent_replay_and_reopened_ledger(scope):
    plan, grant, auth = scope
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: outcome(plan, grant, auth), range(16)))
    assert results.count('CONSUMED') == 1
    assert results.count('BLOCKED_REPLAY_OR_REVOKED') == 15
    restarted = FixtureAuthority(auth.directory)
    restarted.expected = auth.expected
    assert outcome(plan, replace(grant), restarted) == 'BLOCKED_REPLAY_OR_REVOKED'


def test_closed_or_missing_ledger_refuses_without_recreation(scope):
    plan, grant, auth = scope
    auth.directory = auth.directory / 'missing'
    assert outcome(plan, grant, auth) == 'BLOCKED_LEDGER'
    assert not auth.directory.exists()


def test_crash_after_durable_claim_consumes_grant(scope):
    plan, grant, auth = scope
    command = ('from pathlib import Path; import os,sys; path=Path(sys.argv[1]); '
               'f=path.open("xb"); f.write(b"consumed"); f.flush(); os.fsync(f.fileno()); os._exit(21)')
    marker = auth.marker(grant.issuer, grant.nonce)
    assert subprocess.run([sys.executable, '-I', '-S', '-B', '-c', command, str(marker)], timeout=5).returncode == 21
    assert outcome(plan, grant, auth) == 'BLOCKED_REPLAY_OR_REVOKED'


def test_crash_before_fsync_also_refuses_existing_empty_marker(scope):
    plan, grant, auth = scope
    marker: Path = auth.marker(grant.issuer, grant.nonce)
    marker.touch(exist_ok=False)
    assert outcome(plan, grant, auth) == 'BLOCKED_REPLAY_OR_REVOKED'
