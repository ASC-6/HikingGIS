"""Small offline replays. Each case owns one task, a ledger and a machine-readable verdict."""
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event

import pytest

from scripts.offline_body_budget import (
    BANDS, BLOCKED, HTTPResponse, Stop, Task, describe, digest, encode, response,
)

BLOBS = {'B04': b'R' * 160, 'B03': b'G' * 40, 'B02': b'B' * 20}
PLAN = describe(BLOBS)
RED = PLAN['B04']


def root(tmp_path, case):
    if 'DOWNLOAD02_EVIDENCE' not in os.environ:
        return tmp_path / case
    return Path(os.environ['DOWNLOAD02_EVIDENCE']) / case


def remaining(task):
    for b in BANDS[1:]:
        task.transfer(b, response(PLAN[b], BLOBS[b]))


def stopped(reason, method, *args, **kwargs):
    with pytest.raises(Stop) as exc:
        method(*args, **kwargs)
    assert str(exc.value) == reason


def verify(folder, state, used, stored, requests, pending=0, *, verdict=None):
    s = json.loads((folder / 'ledger.json').read_bytes())
    assert (s['state'], s['used'], s['stored'], s['requests'], s['pending']) == (
        state, used, stored, requests, pending)
    outstanding = total = 0
    for ev in s['events']:
        if ev['action'] == 'RESERVE':
            assert outstanding == 0 and ev['pending'] > 0
            outstanding = ev['pending']
        if ev['action'] == 'READ':
            assert outstanding and 0 <= ev['received'] <= outstanding
            total += ev['received']
            outstanding = 0
        assert ev['used'] == total and ev['pending'] == outstanding
        assert 0 <= ev['stored'] <= total <= total + outstanding <= s['limit']
    assert stored == sum(f.stat().st_size for f in folder.glob('*.tif'))
    assert total == used and outstanding == pending
    if state not in ('COMPLETE', 'NEXT') and not pending:
        assert not list(folder.glob('**/manifest.json'))
    data = dict(case=folder.name, verdict='PASS', result=verdict or state, limit=s['limit'],
                used=used, stored=stored, pending=pending, requests=requests, wire_bytes=None,
                actual_known=not pending and not folder.name.startswith('ledger-'), ledger_sha256=digest((folder/'ledger.json').read_bytes()))
    (folder/'result.json').write_bytes(encode(data))
    return s


@pytest.mark.parametrize('cap', [219, 220, 221])
def test_budget(tmp_path, cap):
    folder = root(tmp_path, f'budget-{cap}')
    task = Task(folder, PLAN, cap)
    if cap < 220:
        stopped('BUDGET_EXHAUSTED', task.transfer, 'B04', response(RED, BLOBS['B04']))
        stopped('NOT_COMPLETE', task.verified_files)
        verify(folder, 'BUDGET_EXHAUSTED', 0, 0, 0)
    else:
        for b in BANDS:
            task.transfer(b, response(PLAN[b], BLOBS[b], loopback=True))
        assert {k: v.read_bytes() for k, v in task.verified_files().items()} == BLOBS
        verify(folder, 'COMPLETE', 220, 220, 3)


@pytest.mark.parametrize('cap', [347, 348])
def test_count_discard_and_retry(tmp_path, cap):
    folder = root(tmp_path, f'retry-{cap}')
    task = Task(folder, PLAN, cap)
    reply = response(RED, BLOBS['B04'])
    stopped('RETRY_REQUIRED', task.transfer, 'B04', reply, discard_once=True)
    assert task.s['stored'] == 0 and task.s['used'] == 128
    stopped('NO_AUTOMATIC_RESTART', task.transfer, 'B04', reply)
    task = Task(folder, PLAN, cap, task.pin)
    if cap == 347:
        stopped('BUDGET_EXHAUSTED', task.transfer, 'B04', reply, manual=True)
        verify(folder, 'BUDGET_EXHAUSTED', 128, 0, 1)
    else:
        task.transfer('B04', reply, manual=True)
        remaining(task)
        verify(folder, 'COMPLETE', 348, 220, 4)


FAILURES = {
    'fallback-200': 'UNEXPECTED_STATUS', 'wrong-start': 'UNSAFE_RANGE', 'wrong-total': 'UNSAFE_RANGE',
    'wrong-end': 'UNSAFE_RANGE', 'missing-range': 'UNSAFE_RANGE', 'changed-tag': 'VERSION_MISMATCH',
    'weak': 'VERSION_MISMATCH', 'no-tag': 'VERSION_MISMATCH', 'duplicate-tag': 'VERSION_MISMATCH',
    'compressed': 'UNSAFE_ENCODING_OR_REDIRECT', 'chunked': 'UNSAFE_ENCODING_OR_REDIRECT',
    'redirect': 'UNEXPECTED_STATUS', 'unknown-length': 'INVALID_LENGTH', 'long-length': 'INVALID_LENGTH',
    'duplicate-length': 'INVALID_LENGTH', 'oversend': 'FIXTURE_OVERDELIVERY',
    'short': 'SHORT_READ', 'bad-sha': 'HASH_MISMATCH', 'error-503': 'UNEXPECTED_STATUS',
    '412': 'UNEXPECTED_STATUS', '416': 'UNEXPECTED_STATUS',
}


@pytest.mark.parametrize('case,reason', FAILURES.items())
def test_unsafe_resume(tmp_path, case, reason):
    folder = root(tmp_path, case)
    task = Task(folder, PLAN, 220)
    stopped('INTERRUPTED', task.transfer, 'B04', response(RED, BLOBS['B04']), interrupt=True)
    r = response(RED, BLOBS['B04'], 128)
    h = dict(r.headers)
    if case in ('fallback-200', 'redirect', 'error-503', '412', '416'):
        r = replace(r, status={'fallback-200': 200, 'redirect': 302, 'error-503': 503,
                              '412': 412, '416': 416}[case])
    elif case in ('wrong-start', 'wrong-total', 'wrong-end'):
        h['Content-Range'] = {'wrong-start': 'bytes 127-159/160', 'wrong-total': 'bytes 128-159/161',
                              'wrong-end': 'bytes 128-158/160'}[case]
    elif case == 'missing-range':
        del h['Content-Range']
    elif case in ('weak', 'changed-tag'):
        h['ETag'] = 'W/' + RED.version if case == 'weak' else '"changed"'
    elif case == 'no-tag':
        del h['ETag']
    elif case == 'compressed':
        h['Content-Encoding'] = 'gzip'
    elif case == 'chunked':
        h['Transfer-Encoding'] = 'chunked'
    elif case == 'unknown-length':
        del h['Content-Length']
    elif case == 'long-length':
        h['Content-Length'] = '33'
    elif case in ('oversend', 'short', 'bad-sha'):
        r = replace(r, body={'oversend': r.body+b'!', 'short': r.body[:7], 'bad-sha': b'X'*32}[case])
    headers = list(h.items())
    if case.startswith('duplicate-'):
        headers.append(headers[0 if case.endswith('length') else 1])
    r = replace(r, headers=tuple(headers))
    stopped(reason, task.transfer, 'B04', r, manual=True)
    assert task.s['events'][-1]['action'] == 'CLOSE'
    stopped('NOT_COMPLETE', task.verified_files)
    stopped('NO_AUTOMATIC_RESTART', task.transfer, 'B04', r, manual=True)
    verify(folder, reason, {'short': 135, 'bad-sha': 160}.get(case, 128),
           160 if case == 'bad-sha' else 128, 2)


def test_prefix_changed(tmp_path):
    folder = root(tmp_path, 'prefix-changed')
    task = Task(folder, PLAN, 220)
    stopped('INTERRUPTED', task.transfer, 'B04', response(RED, BLOBS['B04']), interrupt=True)
    task.part('B04').write_bytes(b'x'*128)
    stopped('PREFIX_INVALID', Task, folder, PLAN, 220, task.pin)
    verify(folder, 'PREFIX_INVALID', 128, 128, 1)


@pytest.mark.parametrize('when', ['before', 'inflight', 'after-save'])
def test_cancel(tmp_path, when, monkeypatch):
    folder = root(tmp_path, f'cancel-{when}')
    task = Task(folder, PLAN, 348)
    event = Event()
    original = task.record

    def record(action, **kwargs):
        original(action, **kwargs)
        if (when, action) in (('inflight', 'READ'), ('after-save', 'SAVE')):
            event.set()
    monkeypatch.setattr(task, 'record', record)
    if when == 'before':
        event.set()
    r = response(RED, BLOBS['B04'])
    stopped('CANCELLED', task.transfer, 'B04', r, cancel=event)
    stopped('NOT_COMPLETE', task.verified_files)
    stopped('NO_AUTOMATIC_RESTART', task.transfer, 'B04', r)
    if when != 'before':
        assert task.s['events'][-1]['action'] == 'CLOSE'
    verify(folder, 'CANCELLED', 0 if when == 'before' else 128,
           128 if when == 'after-save' else 0, 0 if when == 'before' else 1)


def child(folder, mode):
    task = Task(folder, PLAN, 220)
    if mode == 'crash':
        original = HTTPResponse.readinto

        def crash(response, buf):
            assert original(response, buf) == 128
            os._exit(37)
        HTTPResponse.readinto = crash
    stopped('INTERRUPTED', task.transfer, 'B04', response(RED, BLOBS['B04'], loopback=True), interrupt=True)
    print(task.pin)


@pytest.mark.parametrize('mode', ['crash', 'restart'])
def test_process(tmp_path, mode):
    folder = root(tmp_path, mode)
    backend = Path(__file__).resolve().parents[1]
    env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(backend), os.environ.get('PYTHONPATH', ''))))
    worker = subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()), str(folder), mode],
                            capture_output=True, text=True, timeout=20, cwd=backend, env=env)
    if mode == 'crash':
        assert worker.returncode == 37, worker.stderr
        pin = digest((folder/'ledger.json').read_bytes())
        stopped(BLOCKED, Task, folder, PLAN, 220, pin)
        verify(folder, 'ACTIVE', 0, 0, 1, 128, verdict=BLOCKED)
    else:
        assert worker.returncode == 0, worker.stderr
        task = Task(folder, PLAN, 220, worker.stdout.strip())
        task.transfer('B04', response(RED, BLOBS['B04'], 128, loopback=True), manual=True)
        remaining(task)
        s = verify(folder, 'COMPLETE', 220, 220, 4)
        assert len({x['pid'] for x in s['events']}) == 2


@pytest.mark.parametrize('case', ['missing', 'corrupt', 'stale', 'raised-limit', 'drift'])
def test_ledger_loss(tmp_path, case):
    folder = root(tmp_path, 'ledger-'+case)
    task = Task(folder, PLAN, 220)
    old = task.pin
    stopped('INTERRUPTED', task.transfer, 'B04', response(RED, BLOBS['B04']), interrupt=True)
    # Keep the last trusted snapshot as evidence, never resume from a reconstructed balance.
    saved = task.path.read_bytes()
    verify(folder, 'INTERRUPTED', 128, 128, 1, verdict=BLOCKED)
    if case == 'missing':
        task.path.rename(folder/'ledger.saved')
    if case == 'corrupt':
        task.path.write_bytes(b'{}')
    plan = dict(PLAN)
    if case == 'drift':
        plan['B04'] = replace(RED, version='"other"')
    stopped(BLOCKED, Task, folder, plan, 221 if case == 'raised-limit' else 220, old if case == 'stale' else task.pin)
    stopped(BLOCKED, Task, folder, PLAN, 220)
    if case == 'missing':
        assert not task.path.exists()
        (folder/'ledger.saved').rename(task.path)
    if case == 'corrupt':
        assert task.path.read_bytes() == b'{}'
        task.path.write_bytes(saved)
    assert task.path.read_bytes() == saved


def test_production_refused(tmp_path):
    folder = root(tmp_path, 'production-disabled')
    task = Task(folder, PLAN, 220)
    stopped('TRANSPORT_DISABLED', task.transfer, 'B04', object())
    verify(folder, 'NEXT', 0, 0, 0, verdict='TRANSPORT_DISABLED')



def test_cancel_then_explicit_resume(tmp_path, monkeypatch):
    folder = root(tmp_path, 'cancel-resume')
    task = Task(folder, PLAN, 220)
    event = Event()
    original = task.record

    def signal(action, **kwargs):
        original(action, **kwargs)
        if action == 'SAVE':
            event.set()
    monkeypatch.setattr(task, 'record', signal)
    stopped('CANCELLED', task.transfer, 'B04', response(RED, BLOBS['B04']), cancel=event)
    assert task.s['events'][-1]['action'] == 'CLOSE'
    stopped('NOT_COMPLETE', task.verified_files)
    retry = Task(folder, PLAN, 220, task.pin)
    r = response(RED, BLOBS['B04'], 128)
    stopped('NO_AUTOMATIC_RESTART', retry.transfer, 'B04', r)
    retry.transfer('B04', r, manual=True)
    remaining(retry)
    assert retry.verified_files()['B04'].read_bytes() == BLOBS['B04']
    verify(folder, 'COMPLETE', 220, 220, 4)


def test_timeout_after_partial_fill(tmp_path, monkeypatch):
    folder = root(tmp_path, 'unknown-read')
    task = Task(folder, PLAN, 220)
    original = HTTPResponse.readinto

    def timeout(stream, buf):
        assert original(stream, memoryview(buf)[:11]) == 11
        raise TimeoutError('mock boundary did not return a reliable count')
    monkeypatch.setattr(HTTPResponse, 'readinto', timeout)
    stopped(BLOCKED, task.transfer, 'B04', response(RED, BLOBS['B04']))
    stopped(BLOCKED, Task, folder, PLAN, 220, task.pin)
    verify(folder, BLOCKED, 0, 0, 1, 128)


def test_body_received_then_disk_error(tmp_path, monkeypatch):
    folder = root(tmp_path, 'disk-error')
    task = Task(folder, PLAN, 220)
    original = Path.open

    def fail(path, mode='r', *args, **kwargs):
        if path == task.part('B04') and mode == 'xb':
            raise OSError('simulated disk error')
        return original(path, mode, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', fail)
    stopped(BLOCKED, task.transfer, 'B04', response(RED, BLOBS['B04']))
    stopped(BLOCKED, Task, folder, PLAN, 220, task.pin)
    verify(folder, BLOCKED, 128, 0, 1)


def test_single_writer_checkpoint_fence(tmp_path):
    folder = root(tmp_path, 'stale-writer')
    task = Task(folder, PLAN, 220)
    new = Task(folder, PLAN, 220, task.pin)
    new.transfer('B04', response(RED, BLOBS['B04']))
    stopped(BLOCKED, task.transfer, 'B04', response(RED, BLOBS['B04']))
    assert new.pin == digest(task.path.read_bytes())
    verify(folder, 'NEXT', 160, 160, 1, verdict=BLOCKED)


if __name__ == '__main__':
    child(Path(sys.argv[1]), sys.argv[2])
