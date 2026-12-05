"""Windows job ownership: children cannot outlive this service supervisor."""
import ctypes
from ctypes import wintypes as w
import os
import socket
import subprocess

k = ctypes.WinDLL('kernel32', use_last_error=True)
ip = ctypes.WinDLL('iphlpapi', use_last_error=True)


class BasicLimit(ctypes.Structure):
    _fields_ = [('ProcessTime', ctypes.c_int64), ('JobTime', ctypes.c_int64),
                ('Flags', w.DWORD), ('MinSet', ctypes.c_size_t), ('MaxSet', ctypes.c_size_t),
                ('ActiveLimit', w.DWORD), ('Affinity', ctypes.c_size_t),
                ('Priority', w.DWORD), ('Scheduling', w.DWORD)]


class IOCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in ['ReadOps', 'WriteOps', 'OtherOps',
                                                  'ReadBytes', 'WriteBytes', 'OtherBytes']]


class ExtendedLimit(ctypes.Structure):
    _fields_ = [('Basic', BasicLimit), ('IO', IOCounters),
                ('ProcessMemory', ctypes.c_size_t), ('JobMemory', ctypes.c_size_t),
                ('PeakProcessMemory', ctypes.c_size_t), ('PeakJobMemory', ctypes.c_size_t)]


class StartupInfo(ctypes.Structure):
    _fields_ = [('cb', w.DWORD), ('reserved', w.LPWSTR), ('desktop', w.LPWSTR),
                ('title', w.LPWSTR), ('x', w.DWORD), ('y', w.DWORD), ('cx', w.DWORD),
                ('cy', w.DWORD), ('xchars', w.DWORD), ('ychars', w.DWORD),
                ('fill', w.DWORD), ('flags', w.DWORD), ('show', w.WORD),
                ('reserved2size', w.WORD), ('reserved2', ctypes.c_void_p),
                ('stdin', w.HANDLE), ('stdout', w.HANDLE), ('stderr', w.HANDLE)]


class ProcessInfo(ctypes.Structure):
    _fields_ = [('process', w.HANDLE), ('thread', w.HANDLE), ('pid', w.DWORD), ('tid', w.DWORD)]


class TcpListener(ctypes.Structure):
    _fields_ = [(name, w.DWORD) for name in
                ('state', 'local_addr', 'local_port', 'remote_addr', 'remote_port', 'pid')]


ip.GetExtendedTcpTable.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.DWORD), w.BOOL, w.ULONG, ctypes.c_int, w.ULONG]
ip.GetExtendedTcpTable.restype = w.DWORD


k.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
k.CreateJobObjectW.restype = w.HANDLE
k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
k.CloseHandle.argtypes = [w.HANDLE]
k.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
k.ResumeThread.argtypes = [w.HANDLE]
k.ResumeThread.restype = w.DWORD
k.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
k.OpenProcess.restype = w.HANDLE
k.OpenJobObjectW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]
k.OpenJobObjectW.restype = w.HANDLE
k.IsProcessInJob.argtypes = [w.HANDLE, w.HANDLE, ctypes.POINTER(w.BOOL)]
k.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
k.CreateProcessW.argtypes = [w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                            w.BOOL, w.DWORD, ctypes.c_void_p, w.LPCWSTR,
                            ctypes.POINTER(StartupInfo), ctypes.POINTER(ProcessInfo)]


def checked(result):
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    return result


def process_birth(pid):
    """PID plus creation time guards against reuse; never terminates any process."""
    handle = k.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        code = w.DWORD()
        if not k.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:
            return None
        times = [w.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return None
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        k.CloseHandle(handle)


def listener_pid(port):
    """Resolve the owner of the IPv4 loopback listener without contacting it."""
    size = w.DWORD()
    loopback = int.from_bytes(socket.inet_aton('127.0.0.1'), 'little')
    # TCP_TABLE_OWNER_PID_LISTENER; the table may grow between calls.
    for _ in range(4):
        buffer = ctypes.create_string_buffer(size.value) if size.value else None
        result = ip.GetExtendedTcpTable(buffer, ctypes.byref(size), False, socket.AF_INET, 3, 0)
        if result == 122:
            continue
        if result or buffer is None:
            raise RuntimeError('无法核对 Windows 回环端口的监听进程。')
        count = w.DWORD.from_buffer(buffer).value
        rows = (TcpListener * count).from_buffer(buffer, ctypes.sizeof(w.DWORD))
        pids = {item.pid for item in rows if item.local_addr in (0, loopback)
                and socket.ntohs(item.local_port & 0xFFFF) == port}
        if len(pids) > 1:
            raise RuntimeError(f'端口 {port} 监听归属不唯一。')
        return next(iter(pids), None)
    raise RuntimeError('Windows 监听表持续变化，无法安全确认归属。')


def in_named_job(pid, name):
    job = k.OpenJobObjectW(0x0004, False, name)  # JOB_OBJECT_QUERY
    if not job:
        return False
    try:
        process = k.OpenProcess(0x1000, False, pid)
        if not process:
            return False
        try:
            member = w.BOOL()
            return bool(k.IsProcessInJob(process, job, ctypes.byref(member)) and member.value)
        finally:
            k.CloseHandle(process)
    finally:
        k.CloseHandle(job)


class OwnedJob:
    def __init__(self, command, cwd, logfile, name=None):
        import msvcrt
        ctypes.set_last_error(0)
        self.job = checked(k.CreateJobObjectW(None, name))
        if name and ctypes.get_last_error() == 183:
            k.CloseHandle(self.job)
            raise RuntimeError('Job 实例名称已被占用。')
        self.process = None
        self.log = None
        self.stdin = None
        info = ProcessInfo()
        try:
            limit = ExtendedLimit()
            limit.Basic.Flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            checked(k.SetInformationJobObject(self.job, 9, ctypes.byref(limit), ctypes.sizeof(limit)))
            self.log = open(logfile, 'ab', buffering=0)
            self.stdin = open(os.devnull, 'rb')
            out = msvcrt.get_osfhandle(self.log.fileno())
            inp = msvcrt.get_osfhandle(self.stdin.fileno())
            os.set_handle_inheritable(out, True)
            os.set_handle_inheritable(inp, True)
            startup = StartupInfo()
            startup.cb = ctypes.sizeof(startup)
            startup.flags = 0x101  # STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW
            startup.show = 0
            startup.stdin, startup.stdout, startup.stderr = inp, out, out
            # Start suspended, assign ownership, then resume: no descendant escapes.
            checked(k.CreateProcessW(command[0], ctypes.create_unicode_buffer(subprocess.list2cmdline(command)),
                                     None, None, True, 0x08000004, None, str(cwd),
                                     ctypes.byref(startup), ctypes.byref(info)))
            self.process, self.pid = info.process, info.pid
            try:
                checked(k.AssignProcessToJobObject(self.job, self.process))
                if k.ResumeThread(info.thread) == 0xFFFFFFFF:
                    raise ctypes.WinError(ctypes.get_last_error())
            except BaseException:
                k.TerminateProcess(self.process, 1)
                raise
            finally:
                k.CloseHandle(info.thread)
        except BaseException:
            self.close()
            raise

    def running(self):
        code = w.DWORD()
        checked(k.GetExitCodeProcess(self.process, ctypes.byref(code)))
        return code.value == 259

    def close(self):
        if self.job:
            k.CloseHandle(self.job)
            self.job = None
        if self.process:
            k.CloseHandle(self.process)
            self.process = None
        if self.log:
            self.log.close()
        if self.stdin:
            self.stdin.close()

