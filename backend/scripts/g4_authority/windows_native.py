"""Windows pipe/SCM host for separately approved commissioning.

Importing this module does not open a pipe, contact SCM, or write any state.
"""
import ctypes as c
from ctypes import wintypes as w
from contextlib import contextmanager
import json
from pathlib import Path
from threading import Event
import sys

from scripts.earth_search_g4_probe import ProbeError
from .executor import execution_policy
from .ipc import Dispatcher, TestableHost
from .ledger import Ledger
from .model import Peer
from .service import Authority
from .windows_pipe import ADMINISTRATORS, PIPE_NAME, PipeConnection, PipePolicy

SERVICE_NAME = 'HikingGISG4Authority'
INVALID_HANDLE = c.c_void_p(-1).value
TOKEN_QUERY = 8
PIPE_NOWAIT = 1
PIPE_REJECT_REMOTE_CLIENTS = 8
FIRST_INSTANCE = 0x80000
NEEDS_COMMISSIONING = 'NOT_EXECUTED_PHASE_B'


class SecurityAttributes(c.Structure):
    _fields_ = [('length', w.DWORD), ('descriptor', w.LPVOID), ('inheritable', w.BOOL)]


class ServiceStatus(c.Structure):
    _fields_ = [('service_type', w.DWORD), ('current_state', w.DWORD), ('accepted_controls', w.DWORD),
                ('win32_exit_code', w.DWORD), ('service_exit_code', w.DWORD), ('checkpoint', w.DWORD),
                ('wait_hint_ms', w.DWORD)]


def api(dll, name, result, *args):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = args
    return function


@contextmanager
def owned(handle, close):
    try:
        yield handle
    finally:
        close(handle)


def require(value):
    if not value:
        raise c.WinError(c.get_last_error())
    return value


class WindowsPipe:
    def __init__(self):
        k = c.WinDLL('kernel32', use_last_error=True)
        a = c.WinDLL('advapi32', use_last_error=True)
        ptr_dword = c.POINTER(w.DWORD)
        token_ptr = c.POINTER(w.HANDLE)
        self.close_handle = api(k, 'CloseHandle', w.BOOL, w.HANDLE)
        self.local_free = api(k, 'LocalFree', w.HANDLE, w.HANDLE)
        self.named_pipe = api(k, 'CreateNamedPipeW', w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, w.DWORD,
                              w.DWORD, w.DWORD, w.DWORD, c.POINTER(SecurityAttributes))
        self.connect_pipe = api(k, 'ConnectNamedPipe', w.BOOL, w.HANDLE, w.LPVOID)
        self.disconnect_pipe = api(k, 'DisconnectNamedPipe', w.BOOL, w.HANDLE)
        self.read_file = api(k, 'ReadFile', w.BOOL, w.HANDLE, w.LPVOID, w.DWORD, ptr_dword, w.LPVOID)
        self.write_file = api(k, 'WriteFile', w.BOOL, w.HANDLE, w.LPCVOID, w.DWORD, ptr_dword, w.LPVOID)
        self.client_pid = api(k, 'GetNamedPipeClientProcessId', w.BOOL, w.HANDLE, ptr_dword)
        self.open_process = api(k, 'OpenProcess', w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
        self.process_times = api(k, 'GetProcessTimes', w.BOOL, w.HANDLE, *[c.POINTER(w.FILETIME)] * 4)
        self.current_thread = api(k, 'GetCurrentThread', w.HANDLE)
        self.descriptor = api(a, 'ConvertStringSecurityDescriptorToSecurityDescriptorW', w.BOOL,
                              w.LPCWSTR, w.DWORD, c.POINTER(w.LPVOID), ptr_dword)
        self.to_sid = api(a, 'ConvertStringSidToSidW', w.BOOL, w.LPCWSTR, c.POINTER(w.LPVOID))
        self.sid_text = api(a, 'ConvertSidToStringSidW', w.BOOL, w.LPVOID, c.POINTER(w.LPWSTR))
        self.member = api(a, 'CheckTokenMembership', w.BOOL, w.HANDLE, w.LPVOID, c.POINTER(w.BOOL))
        self.impersonate = api(a, 'ImpersonateNamedPipeClient', w.BOOL, w.HANDLE)
        self.revert = api(a, 'RevertToSelf', w.BOOL)
        self.thread_token = api(a, 'OpenThreadToken', w.BOOL, w.HANDLE, w.DWORD, w.BOOL, token_ptr)
        self.process_token = api(a, 'OpenProcessToken', w.BOOL, w.HANDLE, w.DWORD, token_ptr)
        self.token_info = api(a, 'GetTokenInformation', w.BOOL, w.HANDLE, c.c_int, w.LPVOID, w.DWORD, ptr_dword)

    def has_sid(self, value):
        sid = w.LPVOID()
        require(self.to_sid(value, c.byref(sid)))
        with owned(sid, self.local_free):
            present = w.BOOL()
            require(self.member(None, sid, c.byref(present)))
            return bool(present.value)

    def user_sid(self, token):
        size = w.DWORD()
        self.token_info(token, 1, None, 0, c.byref(size))
        if not 0 < size.value <= 4096:
            raise ProbeError('BLOCKED_IDENTITY')
        data = c.create_string_buffer(size.value)
        require(self.token_info(token, 1, data, size.value, c.byref(size)))
        sid = c.cast(data, c.POINTER(w.LPVOID))[0]
        sid_string = w.LPWSTR()
        require(self.sid_text(sid, c.byref(sid_string)))
        with owned(sid_string, self.local_free):
            return sid_string.value

    def peer(self, handle):
        pid = w.DWORD()
        require(self.client_pid(handle, c.byref(pid)))
        require(self.impersonate(handle))
        try:
            thread_token = w.HANDLE()
            require(self.thread_token(self.current_thread(), TOKEN_QUERY, True, c.byref(thread_token)))
            with owned(thread_token, self.close_handle):
                sid = self.user_sid(thread_token)
                elevated = self.has_sid(ADMINISTRATORS)
        finally:
            if not self.revert():
                # A process that cannot revert must not service another caller.
                from os import _exit
                _exit(1)
        process = require(self.open_process(0x1000, False, pid))
        with owned(process, self.close_handle):
            token = w.HANDLE()
            require(self.process_token(process, TOKEN_QUERY, c.byref(token)))
            with owned(token, self.close_handle):
                if sid != self.user_sid(token):
                    raise ProbeError('BLOCKED_IDENTITY')
            timestamps = [w.FILETIME() for _ in range(4)]
            require(self.process_times(process, *(c.byref(value) for value in timestamps)))
            created = (timestamps[0].dwHighDateTime << 32) | timestamps[0].dwLowDateTime
        return Peer(sid, pid.value, created, elevated)

    def read_available(self, handle, size):
        buffer = c.create_string_buffer(size)
        n = w.DWORD()
        if not self.read_file(handle, buffer, size, c.byref(n), None):
            error = c.get_last_error()
            if error == 232:
                return b''
            raise c.WinError(error)
        return buffer.raw[:n.value]

    def write_available(self, handle, payload):
        buffer = c.create_string_buffer(payload)
        n = w.DWORD()
        if not self.write_file(handle, buffer, len(payload), c.byref(n), None):
            raise c.WinError(c.get_last_error())
        return n.value

    def disconnect(self, handle):
        if not self.disconnect_pipe(handle) and c.get_last_error() not in (109, 232, 233):
            raise c.WinError(c.get_last_error())

    def serve(self, policy, host, stopping, on_ready):
        if not self.has_sid(policy.service_sid):
            raise ProbeError('BLOCKED_IDENTITY')
        descriptor = w.LPVOID()
        require(self.descriptor(policy.descriptor(), 1, c.byref(descriptor), None))
        with owned(descriptor, self.local_free):
            attributes = SecurityAttributes(c.sizeof(SecurityAttributes), descriptor, False)
            handle = self.named_pipe(PIPE_NAME, 3 | FIRST_INSTANCE, PIPE_NOWAIT | PIPE_REJECT_REMOTE_CLIENTS,
                                     1, 32768, 32768, 0, c.byref(attributes))
        if not handle or handle == INVALID_HANDLE:
            raise c.WinError(c.get_last_error())
        with owned(handle, self.close_handle):
            on_ready()
            while not stopping.is_set():
                connected = self.connect_pipe(handle, None)
                error = 0 if connected else c.get_last_error()
                if connected or error == 535:
                    try:
                        host.handle(PipeConnection(self, handle))
                    except (ProbeError, OSError):
                        # A bounded client failure closes that connection.
                        pass
                elif error in (109, 232, 233):
                    self.disconnect(handle)
                elif error != 536:
                    raise c.WinError(error)
                stopping.wait(0.02)


def run_scm(config_path):
    """Native service entry, with the production data executor deliberately disabled."""
    if sys.platform != 'win32':
        raise ProbeError('BLOCKED_PLATFORM')
    config = json.loads(Path(config_path).read_bytes())
    if set(config) != {'service_sid', 'client_sids', 'approver_sids', 'ledger_path'}:
        raise ProbeError('BLOCKED_CONFIGURATION')
    policy = PipePolicy(config['service_sid'], tuple(config['client_sids']), tuple(config['approver_sids']))
    policy.descriptor()
    state_path = Path(config['ledger_path'])
    if not state_path.is_absolute():
        raise ProbeError('BLOCKED_CONFIGURATION')
    return serve_scm(policy, state_path)


def service_policy(pipe, state_path):
    return execution_policy({}, {'service_sid': pipe.service_sid,
                                  'clients': sorted(pipe.client_sids),
                                  'approvers': sorted(pipe.approver_sids),
                                  'pipe': PIPE_NAME, 'ledger': str(state_path), 'executor': 'disabled'})


def serve_scm(policy, state_path):
    stopping = Event()
    a = c.WinDLL('advapi32', use_last_error=True)
    service_main = c.WINFUNCTYPE(None, w.DWORD, c.POINTER(w.LPWSTR))
    control_handler = c.WINFUNCTYPE(None, w.DWORD)

    class Entry(c.Structure):
        _fields_ = [('name', w.LPWSTR), ('main', service_main)]

    register = api(a, 'RegisterServiceCtrlHandlerW', w.HANDLE, w.LPCWSTR, control_handler)
    report = api(a, 'SetServiceStatus', w.BOOL, w.HANDLE, c.POINTER(ServiceStatus))
    start = api(a, 'StartServiceCtrlDispatcherW', w.BOOL, c.POINTER(Entry))
    service_handle = None

    def status(state, controls=0, code=0, checkpoint=0, wait=0):
        require(report(service_handle, c.byref(ServiceStatus(0x10, state, controls, code, 0, checkpoint, wait))))

    @control_handler
    def control(code):
        if code in (1, 5):
            stopping.set()

    @service_main
    def main(_argc, _argv):
        nonlocal service_handle
        service_handle = register(SERVICE_NAME, control)
        if not service_handle:
            return
        try:
            status(2, checkpoint=1, wait=3000)
            native = WindowsPipe()
            if not native.has_sid(policy.service_sid):
                raise ProbeError('BLOCKED_IDENTITY')
            fingerprint = service_policy(policy, state_path)
            ledger = Ledger.reopen(state_path, fingerprint)
            authority = Authority(ledger, policy=fingerprint, client_sids=policy.client_sids,
                                  approver_sids=policy.approver_sids)
            host = TestableHost(Dispatcher(authority), concurrent=1)
            native.serve(policy, host, stopping, lambda: status(4, controls=5))
            status(3, checkpoint=1, wait=3000)
            status(1)
        except (ProbeError, OSError, ValueError):
            status(1, code=31)

    table = (Entry * 2)()
    table[0] = Entry(SERVICE_NAME, main)
    return require(start(table))
