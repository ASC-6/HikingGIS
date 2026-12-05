"""Windows test worker and inherited loopback-only guard for G4 tests."""
from pathlib import Path
import socket
import ssl
import subprocess
import sys
from time import sleep

LOOPBACK = '127.0.0.1'


def guard(event, args):
    if event in ('socket.connect', 'socket.bind', 'socket.sendto') and args[1][0] != LOOPBACK:
        raise PermissionError('G4 fixture is loopback only')
    if event in ('socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyaddr', 'socket.getnameinfo'):
        raise PermissionError('G4 fixture must use numeric loopback without DNS')


def worker(argv):
    mode, folder, port = argv
    directory = Path(folder)
    if mode == 'parent-close':
        from scripts.earth_search_g4_readiness_windows import supervise

        supervise([sys.executable, '-B', __file__, 'tree', folder, port], seconds=30)
        return
    import os

    (directory / f'{mode}.pid').write_text(str(os.getpid()), encoding='ascii')
    if mode == 'tree':
        command = [sys.executable, '-B', __file__, 'descendant', folder, port]
        try:
            escaped = subprocess.Popen(command, creationflags=0x09000000)
        except OSError as error:
            (directory / 'breakaway-denied').write_text(str(error.winerror), encoding='ascii')
        else:
            # The test only owns this handle. Clean up even if the containment check fails.
            escaped.terminate()
            escaped.wait(timeout=2)
            raise RuntimeError('Job allowed breakaway')
        subprocess.Popen(command, creationflags=0x08000000)
        return
    if mode == 'complete':
        return
    if mode in ('authorize', 'parse', 'evidence', 'resolver'):
        sleep(60)
        return
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if mode == 'descendant':
            sock.bind((LOOPBACK, 0))
            sock.listen()
            (directory / 'port').write_text(str(sock.getsockname()[1]), encoding='ascii')
            sleep(60)
            return
        sock.connect((LOOPBACK, int(port)))
        if mode == 'close-failed':
            from scripts.earth_search_g4_live_transport import close_channel
            from scripts.earth_search_g4_probe import ProbeError

            class FailedClose:
                def close(self):
                    raise OSError('synthetic failure before descriptor close')

            sock.sendall(b'close-failure-fixture')
            try:
                close_channel(FailedClose())
            except ProbeError as error:
                if error.code != 'FAIL_CLOSE':
                    raise
                (directory / 'close-rejected').touch()
                # Keep the descriptor alive to exercise the Job cleanup backstop.
                sleep(60)
            raise RuntimeError('A failed close must stop the worker')
        if mode == 'tls':
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            with context.wrap_socket(sock, server_hostname=LOOPBACK, do_handshake_on_connect=False) as channel:
                (directory / 'handshake').touch()
                channel.do_handshake()
            return
        sock.sendall(b'GET /synthetic HTTP/1.1\r\nHost: localhost\r\n\r\n')
        if mode == 'body':
            headers = bytearray()
            while not headers.endswith(b'\r\n\r\n'):
                part = sock.recv(1)
                if not part:
                    raise RuntimeError('Incomplete loopback headers')
                headers.extend(part)
            (directory / 'body-started').touch()
        sock.recv(1)


if __name__ == '__main__':
    sys.addaudithook(guard)
    worker(sys.argv[1:])
