"""Local integration checks; uses isolated ports and stops only owned jobs."""
import json
from io import BytesIO
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import urlopen
from urllib.error import HTTPError
from unittest.mock import patch

import launcher
from winjob import OwnedJob, in_named_job, listener_pid, process_birth

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / 'scripts/windows/launcher.py'
env = {**os.environ, 'PYTHONIOENCODING': 'utf-8'}


with socket.socket() as front, socket.socket() as back, socket.socket() as borrowed_front:
    for sock in (front, back, borrowed_front):
        sock.bind(('127.0.0.1', 0))
    FRONT, BACK, BORROWED = (sock.getsockname()[1] for sock in (front, back, borrowed_front))
STATE = launcher.STORAGE / f'{FRONT}-{BACK}'
assert not STATE.exists() and not (launcher.STORAGE / f'{BORROWED}-{BACK}').exists()


def command(action, frontend, backend):
    return [sys.executable, str(LAUNCHER), action, '--frontend-port', str(frontend),
            '--backend-port', str(backend), '--no-browser']


def run(action, frontend=FRONT, backend=BACK):
    result = subprocess.run(command(action, frontend, backend), env=env,
                            capture_output=True, text=True, encoding='utf-8', timeout=100)
    print(result.stdout.strip())
    return result


def state():
    return [json.loads((STATE / f'{kind}.json').read_text()) for kind in ['frontend', 'backend']]


def ready(port, path='/'):
    return urlopen(f'http://127.0.0.1:{port}{path}', timeout=3).status == 200


def blocked(code, retryable):
    payload = json.dumps({'status': 'blocked', 'retryable': retryable, 'message': code}).encode()
    return HTTPError('http://127.0.0.1/api/ready', 503, code, None, BytesIO(payload))


with patch.object(launcher, 'fetch', side_effect=[blocked('CATALOG_BUSY', True),
                                                  '{"status":"ready","catalog":"ready"}']) as probe:
    launcher.wait_backend_ready(18000)
    assert probe.call_count == 2
    print('PASS live backend waits for temporary catalogue lock')

with patch.object(launcher, 'fetch', side_effect=blocked('CATALOG_SCHEMA_UNSUPPORTED', False)) as probe:
    try:
        launcher.wait_backend_ready(18000)
    except RuntimeError as exc:
        assert str(exc) == 'CATALOG_SCHEMA_UNSUPPORTED'
    else:
        raise AssertionError('incompatible catalogue must block readiness')
    assert probe.call_count == 1
    print('PASS incompatible schema blocks startup without retries')


try:
    with subprocess.Popen(command('start', FRONT, BACK), stdout=subprocess.PIPE, env=env,
                          text=True, encoding='utf-8') as concurrent:
        assert run('start').returncode == 0
        output, _ = concurrent.communicate(timeout=100)
        print(output.strip())
        assert concurrent.returncode == 0
    before = state()
    assert run('start').returncode == 0
    assert [s['child_pid'] for s in state()] == [s['child_pid'] for s in before]
    print('PASS repeat start retains process identities')
    assert ready(FRONT) and ready(BACK, '/api/health')
    for role, port in [('frontend', FRONT), ('backend', BACK)]:
        managed = launcher.owned_state(STATE, role)
        assert managed and in_named_job(listener_pid(port), launcher.job_name(managed))
    print('PASS concurrent start and actual listener Job membership')
    # Do not touch application timestamps: that could reload another active service.
    assert 'createHotContext' in urlopen(f'http://127.0.0.1:{FRONT}/@vite/client').read().decode()
    print('PASS Vite HMR client served (visual hot-update not asserted)')
    frontend_state = before[0]
    state_path = STATE / 'frontend.json'
    try:
        for changes in ({'kind': 'backend'}, {'root': str(ROOT.parent)}, {'pair': [FRONT, FRONT]},
                        {'worker_pid': os.getpid(), 'worker_birth': process_birth(os.getpid())},
                        {'token': 'a' * 32}, {'worker_birth': frontend_state['worker_birth'] - 1}):
            launcher.write(state_path, {**frontend_state, **changes})
            try:
                launcher.stop_service(STATE, 'frontend')
            except RuntimeError:
                pass
            assert ready(FRONT) and launcher.pid_alive(frontend_state, 'worker')
        state_path.write_text('{', encoding='utf-8')
        try:
            launcher.stop_service(STATE, 'frontend')
        except RuntimeError:
            pass
        assert ready(FRONT)
    finally:
        launcher.write(state_path, frontend_state)
    launcher.write(launcher.instance_path(STATE, frontend_state, 'stop'),
                   {'identity': launcher.identity(frontend_state, launcher.INSTANCE_FIELDS + launcher.WORKER_FIELDS),
                    'nonce': 'stale'})
    time.sleep(.5)
    assert ready(FRONT)
    print('PASS corrupt and wrong root/role/pair/birth/token/worker states and stale stop kept service alive')
finally:
    assert run('stop').returncode == 0

for saved in before:
    assert not launcher.pid_alive(saved, 'worker') and not launcher.pid_alive(saved, 'child')
assert listener_pid(FRONT) is None and listener_pid(BACK) is None
assert run('stop').returncode == 0
print('PASS owned workers/children exited and repeated stop is idempotent')

real_configuration = launcher.configuration


def fail_frontend(kind, port, backend_port):
    if kind == 'frontend':
        raise RuntimeError('simulated missing Vite')
    return real_configuration(kind, port, backend_port)


try:
    with patch.object(sys, 'argv', command('start', FRONT, BACK)[1:]), \
            patch.object(launcher, 'configuration', side_effect=fail_frontend):
        try:
            launcher.main()
        except RuntimeError as exc:
            assert str(exc) == 'simulated missing Vite'
        else:
            raise AssertionError('frontend failure must propagate')
    rolled_back = launcher.read(STATE / 'backend.json')
    assert rolled_back['status'] == 'stopped' and not launcher.pid_alive(rolled_back, 'worker')
    assert listener_pid(BACK) is None
    print('PASS frontend failure rolls back only this attempt’s backend Job')
finally:
    run('stop')

with socket.socket() as occupied:
    occupied.bind(('127.0.0.1', 0))
    occupied.listen()
    port = occupied.getsockname()[1]
    birth = process_birth(os.getpid())
    failed = run('start', FRONT, port)
    assert failed.returncode != 0 and '端口冲突' in failed.stdout
    assert listener_pid(port) == os.getpid() and process_birth(os.getpid()) == birth
    print('PASS unrelated occupied port is preserved')

# A second launcher configuration borrows a real backend from the first one.
# Its stop must preserve that backend, while stopping only its own frontend.
try:
    assert run('start').returncode == 0
    original_backend = state()[1]['child_pid']
    with patch.object(sys, 'argv', command('start', BORROWED, BACK)[1:]), \
            patch.object(launcher, 'configuration', side_effect=fail_frontend):
        try:
            launcher.main()
        except RuntimeError as exc:
            assert str(exc) == 'simulated missing Vite'
        else:
            raise AssertionError('borrower frontend failure must propagate')
    assert ready(BACK, '/api/health') and state()[1]['child_pid'] == original_backend
    print('PASS partial launch failure preserves borrowed backend')
    assert run('start', BORROWED, BACK).returncode == 0
    assert run('stop', BORROWED, BACK).returncode == 0
    assert ready(BACK, '/api/health') and state()[1]['child_pid'] == original_backend
    print('PASS borrowed external backend preserved by independent launcher stop')
finally:
    run('stop', BORROWED, BACK)
    run('stop')

try:
    with subprocess.Popen(command('start', FRONT, BACK), stdout=subprocess.PIPE, env=env,
                          text=True, encoding='utf-8') as starting:
        deadline = time.monotonic() + 20
        while listener_pid(BACK) is None and starting.poll() is None and time.monotonic() < deadline:
            time.sleep(.1)
        assert listener_pid(BACK) is not None
        assert run('stop').returncode == 0
        output, _ = starting.communicate(timeout=70)
        print(output.strip())
        assert starting.returncode == 0
    assert listener_pid(FRONT) is None and listener_pid(BACK) is None
    print('PASS concurrent start/stop serialized to fully stopped')
finally:
    run('stop')

marker = STATE / 'unassigned-child-marker'
with patch('winjob.k.AssignProcessToJobObject', return_value=0):
    try:
        OwnedJob([sys.executable, '-c', f'open({str(marker)!r}, "w").close()'], ROOT, STATE / 'job-failure.log')
    except OSError:
        pass
    else:
        raise AssertionError('Job assignment failure must fail startup')
assert not marker.exists()
print('PASS Job assignment failure never ran the suspended child')
