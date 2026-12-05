"""Exercise Windows Job Objects using owned workers on numeric loopback only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep

import pytest

from g4_readiness_worker import LOOPBACK, guard
from scripts.earth_search_g4_readiness_windows import HARD_SECONDS, supervise

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Windows Job Objects required')
if sys.platform == 'win32':
    from scripts.earth_search_g4_readiness_windows import k, winjob

WORKER = Path(__file__).with_name('g4_readiness_worker.py')


def evidence(name, **metrics):
    output = os.environ.get('HIKINGGIS_G4_EVIDENCE')
    if output:
        with Path(output, f'{name}.json').open('x', encoding='utf-8') as handle:
            json.dump(metrics, handle, ensure_ascii=True, indent=2)
            handle.write('\n')


def command(mode, folder, port=0):
    return [sys.executable, '-B', str(WORKER), mode, str(folder), str(port)]


def wait_for(predicate, timeout=6):
    until = monotonic() + timeout
    while not predicate():
        if monotonic() >= until:
            pytest.fail('Local fixture condition did not become true')
        sleep(0.015)


@contextmanager
def local_server(handle):
    outcomes = []
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    with server:
        server.bind((LOOPBACK, 0))
        server.listen(1)
        server.settimeout(5)

        def respond():
            try:
                peer, address = server.accept()
                assert address[0] == LOOPBACK
                with peer:
                    peer.settimeout(5)
                    outcomes.append(handle(peer))
            except BaseException as error:
                outcomes.append(error)

        thread = Thread(target=respond, daemon=True)
        thread.start()
        yield server.getsockname()[1], outcomes
        thread.join(6)
        assert not thread.is_alive()
    assert len(outcomes) == 1
    if isinstance(outcomes[0], BaseException):
        raise outcomes[0]


def assert_deadline(observed):
    assert observed.status == 'HARD_DEADLINE'
    assert observed.active_processes == 0
    assert observed.deadline_ms - 2 <= observed.kill_requested_ms <= observed.deadline_ms + 500
    assert observed.kill_requested_ms <= observed.cleanup_confirmed_ms <= observed.deadline_ms + 1000


@pytest.mark.parametrize('mode', ['headers', 'body', 'tls'])
def test_stalled_loopback(mode, tmp_path):
    def hold(peer):
        first = peer.recv(4096)
        assert first.startswith(b'\x16\x03' if mode == 'tls' else b'GET /synthetic ')
        if mode == 'body':
            peer.sendall(b'HTTP/1.1 206 Partial Content\r\nContent-Length: 1\r\n\r\n')
        try:
            while peer.recv(4096):
                pass
        except ConnectionResetError:
            return 'peer_closed'
        return 'peer_closed'

    with local_server(hold) as (port, outcomes):
        observed = supervise(command(mode, tmp_path, port), seconds=2)
    assert_deadline(observed)
    assert outcomes == ['peer_closed']
    assert winjob.listener_pid(port) is None
    if mode == 'body':
        assert (tmp_path / 'body-started').exists()
    if mode == 'tls':
        assert (tmp_path / 'handshake').exists()
    evidence(f'windows-{mode}', **asdict(observed), listener_released=True, peer_closed=True, loopback_accepted=1)


def test_tree_counts_descendant_after_root_exit_and_denies_breakaway(tmp_path):
    observed = supervise(command('tree', tmp_path), seconds=2)
    assert_deadline(observed)
    assert observed.total_processes >= 2 and observed.worker_exited_before_kill
    assert (tmp_path / 'breakaway-denied').read_text(encoding='ascii') == '5'
    for mode in ('tree', 'descendant'):
        assert winjob.process_birth(int((tmp_path / f'{mode}.pid').read_text())) is None
    assert winjob.listener_pid(int((tmp_path / 'port').read_text())) is None
    evidence('windows-tree', **asdict(observed), breakaway_winerror=5, listener_released=True, survivors=0)


def test_failed_channel_close_before_descriptor_closes_job(tmp_path):
    def hold(peer):
        assert peer.recv(4096) == b'close-failure-fixture'
        try:
            assert peer.recv(1) == b''
        except ConnectionResetError:
            pass
        return 'peer_closed'

    with local_server(hold) as (port, outcomes):
        observed = supervise(command('close-failed', tmp_path, port), seconds=2)
    assert (tmp_path / 'close-rejected').is_file()
    assert_deadline(observed)
    assert outcomes == ['peer_closed'] and winjob.listener_pid(port) is None
    evidence('windows-close-failed', **asdict(observed), loopback_accepted=1, listener_released=True)


def test_abrupt_death_closes_job_handle(tmp_path):
    with subprocess.Popen(command('parent-close', tmp_path), creationflags=0x08000000) as parent:
        try:
            wait_for(lambda: (tmp_path / 'port').is_file() and (tmp_path / 'port').stat().st_size > 0)
            child = int((tmp_path / 'descendant.pid').read_text())
            port = int((tmp_path / 'port').read_text())
            assert winjob.process_birth(child) is not None
            assert winjob.listener_pid(port) == child
        finally:
            parent.terminate()
            parent.wait(timeout=4)
    start = monotonic()
    wait_for(lambda: winjob.process_birth(child) is None and winjob.listener_pid(port) is None)
    evidence('windows-parent-close', survivors=0, listener_released=True,
             cleanup_observed_ms=round((monotonic() - start) * 1000))


def test_assignment_failure_never_resumes_worker(tmp_path, monkeypatch):
    from ctypes import set_last_error

    def deny(job, process):
        set_last_error(5)
        return 0

    monkeypatch.setattr(k, 'AssignProcessToJobObject', deny)
    observed = supervise(command('complete', tmp_path), seconds=2)
    assert observed.status == 'BLOCKED_RUNTIME' and observed.os_error == 5
    assert observed.cleanup_confirmed_ms is not None
    assert not list(tmp_path.iterdir())
    evidence('windows-assignment-failure', **asdict(observed), worker_started=False)


def test_parallel_jobs_and_formal_config_use_same_supervisor(tmp_path):
    folders = [tmp_path / state for state in ('authorize', 'evidence', 'parse', 'resolver', 'complete')]
    for folder in folders:
        folder.mkdir()
    with ThreadPoolExecutor(5) as pool:
        futures = [pool.submit(supervise, command(folder.name, folder), seconds=seconds)
                   for folder, seconds in zip(folders[:4], (2, 3, 4, 2), strict=True)]
        futures.append(pool.submit(supervise, command('complete', folders[4])))
        results = [future.result(timeout=8) for future in futures]
    for result in results[:4]:
        assert_deadline(result)
    for folder in folders:
        assert (folder / f'{folder.name}.pid').is_file()
    assert HARD_SECONDS == 90 and results[4].deadline_ms == 90000
    assert results[4].status == 'COMPLETED' and results[4].active_processes == 0
    evidence('windows-concurrent', runs=[asdict(result) for result in results], shared_deadline=False)


def test_loopback_guard_rejects_nonlocal_before_syscall():
    with pytest.raises(PermissionError):
        guard('socket.connect', (None, ('198.51.100.10', 443)))
    with pytest.raises(PermissionError):
        guard('socket.getaddrinfo', ('local-test.invalid',))
