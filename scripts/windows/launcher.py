"""HikingGIS 本机启停。只通过拥有独立 Windows Job 的 worker 管理自己启动的服务。"""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from urllib.request import urlopen
from urllib.error import HTTPError
import uuid
import webbrowser

from winjob import OwnedJob, in_named_job, listener_pid, process_birth

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path(__file__).resolve()
STORAGE = ROOT / 'backend/storage/launcher'
ROLES = ('frontend', 'backend')
TERMINAL_STATES = ('failed', 'exited', 'stopped')
INSTANCE_FIELDS = ('version', 'root', 'pair', 'kind', 'port', 'instance', 'token')
WORKER_FIELDS = ('worker_pid', 'worker_birth', 'child_pid', 'child_birth')


def say(message):
    print(message, flush=True)


def read(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def write(path, data):
    temp = path.with_suffix(f'.{uuid.uuid4().hex}.tmp')
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def fetch(port, path):
    with urlopen(f'http://127.0.0.1:{port}{path}', timeout=2) as response:
        return response.read(4 * 1024 * 1024).decode('utf-8')


def listening(port):
    with socket.socket() as sock:
        sock.settimeout(.3)
        return sock.connect_ex(('127.0.0.1', port)) == 0


def service_matches(kind, port):
    try:
        if kind == 'backend':
            schema = json.loads(fetch(port, '/openapi.json'))
            return (json.loads(fetch(port, '/api/health')).get('status') == 'ok'
                    and schema.get('info', {}).get('title') == '山地徒步路线景观分析 API'
                    and '/api/tracks/import' in schema.get('paths', {}))
        return ('/src/main.ts' in fetch(port, '/')
                and 'createHotContext' in fetch(port, '/@vite/client')
                and '山地徒步路线景观分析系统' in fetch(port, '/'))
    except Exception:
        return False


def wait_backend_ready(port):
    """The identity probe only establishes liveness, not catalogue readiness."""
    deadline = time.monotonic() + 8
    while True:
        try:
            result = json.loads(fetch(port, '/api/ready'))
        except HTTPError as exc:
            if exc.code == 404:
                raise RuntimeError('运行中的后端未提供就绪接口。请检查版本；托管服务可使用启动器停止后再启动。') from exc
            if exc.code != 503:
                raise
            try:
                result = json.load(exc)
            finally:
                exc.close()
        if result.get('status') == 'ready' and result.get('catalog') in ('ready', 'not_configured'):
            return
        message = result.get('message', '后端业务就绪接口返回异常状态。')
        if result.get('retryable') is not True or time.monotonic() >= deadline:
            details = result.get('details') or {}
            if result.get('code') and details:
                diagnostic = {key: details[key] for key in (
                    'operation', 'path', 'exception', 'errno', 'winerror', 'sqlite_errorcode', 'sqlite_errorname'
                ) if key in details}
                say(f'backend /api/ready {result["code"]} {json.dumps(diagnostic, ensure_ascii=False)}')
            raise RuntimeError(message)
        time.sleep(.5)


def pid_alive(state, role):
    pid, birth = state.get(f'{role}_pid'), state.get(f'{role}_birth')
    return (type(pid) is int and 0 < pid < 2**32
            and type(birth) is int and process_birth(pid) == birth)


def path_key(path):
    return os.path.normcase(str(Path(path).resolve()))


def job_name(state):
    return f'Local\\HikingGIS-{state["instance"]}'


def instance_path(directory, state, suffix):
    return directory / f'{state["kind"]}-{state["instance"]}.{suffix}.json'


def valid_config(directory, kind, config):
    if not config or config.get('version') != 2 or kind not in ROLES:
        return False
    pair = config.get('pair')
    if not (isinstance(pair, list) and len(pair) == 2
            and all(type(port) is int and 1024 <= port <= 65535 for port in pair)
            and pair[0] != pair[1]):
        return False
    if not all(isinstance(config.get(key), str) and len(config[key]) == 32
               and all(char in '0123456789abcdef' for char in config[key])
               for key in ('instance', 'token')):
        return False
    return (directory.resolve().parent == STORAGE.resolve()
            and directory.name == f'{pair[0]}-{pair[1]}'
            and config.get('root') == path_key(ROOT)
            and config.get('kind') == kind
            and config.get('port') == pair[ROLES.index(kind)])


def identity(state, fields):
    return {key: state.get(key) for key in fields}


def owned_state(directory, kind):
    state = read(directory / f'{kind}.json')
    if not valid_config(directory, kind, state) or state.get('status') != 'running':
        return None
    config = read(instance_path(directory, state, 'config'))
    if not valid_config(directory, kind, config) or identity(config, INSTANCE_FIELDS) != identity(state, INSTANCE_FIELDS):
        return None
    if not pid_alive(state, 'worker') or not pid_alive(state, 'child'):
        return None
    return state if in_named_job(state['child_pid'], job_name(state)) else None


def listener_owner(directory, kind, port, pid):
    # Other port pairs can borrow a backend from this exact worktree.
    directories = [directory]
    if kind == 'backend':
        directories.extend(path for path in STORAGE.iterdir() if path != directory and path.is_dir())
    for candidate in directories:
        state = owned_state(candidate, kind)
        if state and state['port'] == port and in_named_job(pid, job_name(state)):
            return candidate, state
    return None


@contextmanager
def exclusive(directory):
    import msvcrt
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / 'launcher.lock').open('a+b') as handle:
        if handle.tell() == 0:
            handle.write(b'0')
            handle.flush()
        end = time.monotonic() + 70
        while True:
            try:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() > end:
                    raise RuntimeError('另一项启停操作仍在进行，请稍后重试。')
                time.sleep(.2)
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def configuration(kind, port, backend_port):
    env = os.environ.copy()
    if kind == 'backend':
        env['PYTHONPATH'] = os.pathsep.join([str(ROOT / 'backend/.deps'), str(ROOT / 'backend')])
        env['PYTHONIOENCODING'] = 'utf-8'
        try:
            probe = subprocess.run([sys.executable, '-c', 'import fastapi,uvicorn,rasterio,pyproj; import app.main'],
                                   cwd=ROOT, env=env, capture_output=True, text=True,
                                   encoding='utf-8', errors='replace', timeout=15)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError('后端依赖导入检查超时。请检查 Python 环境。') from exc
        if probe.returncode:
            raise RuntimeError(f'后端依赖或应用导入失败（退出码 {probe.returncode}）。请检查 Python 环境及 backend/requirements.txt。')
        return [sys.executable, '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1',
                '--port', str(port), '--reload', '--reload-dir', str(ROOT / 'backend/app')], ROOT, env
    node = shutil.which('node.exe')
    vite = ROOT / 'frontend/node_modules/vite/bin/vite.js'
    if not node:
        raise RuntimeError('Node 环境不可用：找不到 node.exe，请检查现有 Node 安装。')
    if not vite.is_file():
        raise RuntimeError('前端依赖缺失：请在 frontend 目录按锁文件执行 npm ci。')
    env['VITE_API_BASE_URL'] = f'http://127.0.0.1:{backend_port}'
    return [node, str(vite), '--host', '127.0.0.1', '--port', str(port), '--strictPort'], ROOT / 'frontend', env


def worker(config_path):
    config = read(config_path)
    directory = config_path.parent
    if not valid_config(directory, (config or {}).get('kind'), config):
        raise RuntimeError('启动配置不属于当前项目。')
    if config_path != instance_path(directory, config, 'config'):
        raise RuntimeError('启动配置与实例文件名不一致。')
    state_path = directory / f"{config['kind']}.json"
    state = {**identity(config, INSTANCE_FIELDS), 'worker_pid': os.getpid(),
             'worker_birth': process_birth(os.getpid()), 'log': config['log']}
    job = None
    try:
        job = OwnedJob(config['command'], config['cwd'], config['log'], job_name(state))
        state.update(child_pid=job.pid, child_birth=process_birth(job.pid), status='running')
        write(state_path, state)
        binding = identity(state, INSTANCE_FIELDS + WORKER_FIELDS)
        challenge_path = instance_path(directory, state, 'verify')
        ack_path = instance_path(directory, state, 'ack')
        stop_path = instance_path(directory, state, 'stop')
        nonce = None
        while job.running():
            challenge = read(challenge_path)
            if challenge and challenge.get('identity') == binding:
                proposed_nonce = challenge.get('nonce')
                if isinstance(proposed_nonce, str) and proposed_nonce and proposed_nonce != nonce:
                    write(ack_path, challenge)
                    nonce = proposed_nonce
            if nonce:
                request = read(stop_path)
                if request == {'identity': binding, 'nonce': nonce}:
                    state['status'] = 'stopped'
                    break
            time.sleep(.2)
        else:
            state['status'] = 'exited'
    except BaseException as exc:
        state.update(status='failed', error=f'{type(exc).__name__}（系统错误码 {getattr(exc, "winerror", None)}）')
    finally:
        if job:
            job.close()
        write(state_path, state)


def stop_service(directory, kind, expected_instance=None):
    state_path = directory / f'{kind}.json'
    saved = read(state_path)
    if not saved and state_path.exists():
        raise RuntimeError(f'{kind} 状态无法读取；拒绝停止。')
    if not saved or not pid_alive(saved, 'worker'):
        say(f'{kind}：没有在运行的受管 worker。')
        return
    state = owned_state(directory, kind)
    if not state or (expected_instance and state['instance'] != expected_instance):
        raise RuntimeError(f'{kind} 实例归属无法确认；拒绝停止。')
    binding = identity(state, INSTANCE_FIELDS + WORKER_FIELDS)
    challenge = {'identity': binding, 'nonce': uuid.uuid4().hex}
    ack = instance_path(directory, state, 'ack')
    write(instance_path(directory, state, 'verify'), challenge)
    end = time.monotonic() + 3
    while read(ack) != challenge and time.monotonic() < end:
        time.sleep(.1)
    current = owned_state(directory, kind)
    if read(ack) != challenge or not current or identity(current, tuple(binding)) != binding:
        raise RuntimeError(f'{kind} 未通过 worker 实例核对；拒绝停止。日志：{state["log"]}')
    write(instance_path(directory, state, 'stop'), challenge)
    end = time.monotonic() + 10
    while (pid_alive(state, 'worker') or pid_alive(state, 'child')) and time.monotonic() < end:
        time.sleep(.2)
    if pid_alive(state, 'worker') or pid_alive(state, 'child'):
        raise RuntimeError(f'{kind} 停止请求超时。请查看 {state["log"]}')
    say(f'{kind}：本工具拥有的进程组已停止。实例 {state["instance"]}，worker PID {state["worker_pid"]}，服务 PID {state["child_pid"]}。')


def check_existing(directory, kind, port):
    pid = listener_pid(port)
    if pid is None and not listening(port):
        return None
    owner = listener_owner(directory, kind, port, pid) if pid else None
    if not owner:
        raise RuntimeError(f'端口冲突：{port} 监听进程归属不明或不属于当前工作树的预期实例。')
    return owner


def start_service(directory, kind, port, backend_port):
    state_path = directory / f'{kind}.json'
    state = read(state_path)
    owner = check_existing(directory, kind, port)
    if owner:
        if not service_matches(kind, port):
            raise RuntimeError(f'{kind}：{port} 的现有实例未通过服务探针。')
        if kind == 'backend':
            wait_backend_ready(port)
        ownership = '本端口对托管' if owner[0] == directory else '借用同工作树另一端口对'
        say(f'{kind}：{port} 已就绪（{ownership}），复用现有服务。实例 {owner[1]["instance"]}。')
        return None
    if state and (pid_alive(state, 'worker') or pid_alive(state, 'child')):
        raise RuntimeError(f'{kind} 已有受管进程但端口未就绪；请先停止该服务并检查日志。')
    command, cwd, env = configuration(kind, port, backend_port)
    instance = uuid.uuid4().hex
    log = directory / f'{kind}-{time.strftime("%Y%m%d-%H%M%S")}-{instance[:8]}.log'
    config = {'version': 2, 'root': path_key(ROOT), 'pair': [int(value) for value in directory.name.split('-')],
              'kind': kind, 'port': port, 'token': uuid.uuid4().hex, 'instance': instance,
              'command': command, 'cwd': str(cwd), 'log': str(log)}
    config_path = instance_path(directory, config, 'config')
    write(config_path, config)
    child = subprocess.Popen([sys.executable, str(SCRIPT), 'worker', '--config', str(config_path)],
                             cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True,
                             creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    try:
        end = time.monotonic() + 40
        while time.monotonic() < end:
            state = read(state_path)
            if state and state.get('instance') == instance and state.get('status') in TERMINAL_STATES:
                raise RuntimeError(f'{kind} 服务启动失败：{state.get("error", state["status"])}。日志：{log}')
            if child.poll() is not None:
                raise RuntimeError(f'{kind} worker 提前退出（{child.returncode}）。请检查状态目录写入和日志：{log}')
            pid = listener_pid(port)
            if pid:
                owner = check_existing(directory, kind, port)
                if owner and owner[0] == directory and owner[1]['instance'] == instance and service_matches(kind, port):
                    if kind == 'backend':
                        wait_backend_ready(port)
                    say(f'{kind}：{port} 已就绪。实例 {instance}，worker PID {state["worker_pid"]}，服务 PID {state["child_pid"]}。日志：{log}')
                    return instance
            time.sleep(.25)
        raise RuntimeError(f'{kind} 启动超过 40 秒未就绪。日志：{log}')
    except BaseException:
        rollback(directory, [(kind, instance)])
        raise


def rollback(directory, started):
    for kind, instance in reversed(started):
        try:
            stop_service(directory, kind, instance)
        except (OSError, RuntimeError) as exc:
            say(f'{kind} 回退异常：{exc}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['start', 'stop', 'status', 'worker'])
    parser.add_argument('--frontend-port', type=int, default=5173)
    parser.add_argument('--backend-port', type=int, default=8000)
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--config', type=Path)
    args = parser.parse_args()
    if args.action == 'worker':
        if not args.config:
            parser.error('worker 需要有效的 --config。')
        worker(args.config)
        return
    if not all(1024 <= port <= 65535 for port in [args.frontend_port, args.backend_port]):
        parser.error('服务端口应处于 1024–65535。')
    if args.frontend_port == args.backend_port:
        parser.error('前后端端口不能相同。')
    directory = STORAGE / f'{args.frontend_port}-{args.backend_port}'
    with exclusive(directory):
        if args.action == 'stop':
            failures = []
            for kind in ROLES:
                try:
                    stop_service(directory, kind)
                except (OSError, RuntimeError) as exc:
                    failures.append(str(exc))
            if failures:
                raise RuntimeError('\n'.join(failures))
        elif args.action == 'status':
            for kind, port in [('frontend', args.frontend_port), ('backend', args.backend_port)]:
                try:
                    owner = check_existing(directory, kind, port)
                except RuntimeError as exc:
                    say(f'{kind} port={port} 状态=外部或未知监听 ready=False managed=False。{exc}')
                    continue
                live = bool(owner and service_matches(kind, port))
                ready = live
                if live and kind == 'backend':
                    try:
                        wait_backend_ready(port)
                    except (OSError, ValueError, RuntimeError) as exc:
                        ready = False
                        say(f'{kind}：{exc}')
                managed = bool(owner and owner[0] == directory) or bool(owned_state(directory, kind))
                if managed:
                    label = '托管'
                elif owner:
                    label = '借用'
                else:
                    saved = read(directory / f'{kind}.json')
                    label = '实例归属无法确认' if saved and pid_alive(saved, 'worker') else '未运行'
                say(f'{kind} port={port} 状态={label} ready={ready} managed={managed}')
        else:
            started = []
            try:
                # Detect both conflicts before starting either service.
                for kind, port in [('backend', args.backend_port), ('frontend', args.frontend_port)]:
                    check_existing(directory, kind, port)
                for kind, port in [('backend', args.backend_port), ('frontend', args.frontend_port)]:
                    instance = start_service(directory, kind, port, args.backend_port)
                    if instance:
                        started.append((kind, instance))
            except BaseException:
                rollback(directory, started)
                raise
            url = f'http://127.0.0.1:{args.frontend_port}/'
            say(f'HikingGIS 已就绪：{url}')
            if not args.no_browser:
                try:
                    opened = webbrowser.open(url)
                except (OSError, webbrowser.Error):
                    opened = False
                if not opened:
                    raise RuntimeError(f'浏览器未自动打开，前后端已继续运行。请手动打开 {url}')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        say(f'启动管理错误：{exc}')
        sys.exit(1)
