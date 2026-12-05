"""Windows supervision for an owned G4 worker. No network entry point."""
import ctypes
from ctypes import wintypes as w
from dataclasses import dataclass
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep

HARD_SECONDS = 90
CLEANUP_OBSERVATION_SECONDS = 2
CREATE_SUSPENDED_NO_WINDOW = 0x08000004
JOB_KILL_ON_CLOSE = 0x2000
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258

if sys.platform == 'win32':
    source = Path(__file__).resolve().parents[2] / 'scripts/windows/winjob.py'
    spec = spec_from_file_location('hikinggis_winjob_structures', source)
    winjob = module_from_spec(spec)
    spec.loader.exec_module(winjob)
    k = winjob.k
    k.QueryInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p]
    k.TerminateJobObject.argtypes = [w.HANDLE, w.UINT]
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    k.WaitForSingleObject.restype = w.DWORD


class Accounting(ctypes.Structure):
    _fields_ = [(name, ctypes.c_int64) for name in ('user', 'kernel', 'period_user', 'period_kernel')] + [
        (name, w.DWORD) for name in ('page_faults', 'total', 'active', 'terminated')]


@dataclass(frozen=True)
class Observation:
    status: str
    deadline_ms: int
    elapsed_ms: int
    kill_requested_ms: int | None
    cleanup_confirmed_ms: int | None
    total_processes: int | None
    active_processes: int | None
    exit_code: int | None
    os_error: int | None
    worker_exited_before_kill: bool | None


def accounting(job):
    stats = Accounting()
    winjob.checked(k.QueryInformationJobObject(job, 1, ctypes.byref(stats), ctypes.sizeof(stats), None))
    return stats


def wait_tree(job, process, until):
    while True:
        stats = accounting(job)
        state = k.WaitForSingleObject(process, 0)
        if state not in (WAIT_OBJECT_0, WAIT_TIMEOUT):
            raise ctypes.WinError(ctypes.get_last_error())
        if not stats.active and state == WAIT_OBJECT_0:
            return stats
        remaining = until - monotonic()
        if remaining <= 0:
            return None
        sleep(min(0.01, remaining))


def supervise(argv, *, seconds=HARD_SECONDS):
    """Run a controlled worker under an unnamed job and confirm tree termination."""
    start = monotonic()
    if sys.platform != 'win32':
        raise RuntimeError('BLOCKED_RUNTIME')
    if type(seconds) not in (float, int) or not 0 < seconds <= HARD_SECONDS:
        raise ValueError('Invalid deadline')
    until = start + seconds

    def elapsed():
        return round((monotonic() - start) * 1000)

    job, assigned = None, False
    process = winjob.ProcessInfo()
    status = 'BLOCKED_RUNTIME'
    killed = confirmed = stats = code = error = worker_exited = None
    try:
        job = winjob.checked(k.CreateJobObjectW(None, None))
        limits = winjob.ExtendedLimit()
        limits.Basic.Flags = JOB_KILL_ON_CLOSE
        winjob.checked(k.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
        if monotonic() >= until:
            raise TimeoutError
        startup = winjob.StartupInfo(cb=ctypes.sizeof(winjob.StartupInfo))
        command = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
        winjob.checked(k.CreateProcessW(argv[0], command, None, None, False, CREATE_SUSPENDED_NO_WINDOW,
                                       None, None, ctypes.byref(startup), ctypes.byref(process)))
        winjob.checked(k.AssignProcessToJobObject(job, process.process))
        assigned = True
        if monotonic() >= until:
            raise TimeoutError
        if k.ResumeThread(process.thread) != 1:
            raise ctypes.WinError(ctypes.get_last_error())
        stats = wait_tree(job, process.process, until)
        if stats is None or monotonic() >= until:
            raise TimeoutError
        confirmed = elapsed()
        worker_code = w.DWORD()
        winjob.checked(k.GetExitCodeProcess(process.process, ctypes.byref(worker_code)))
        code = worker_code.value
        status = 'COMPLETED' if code == 0 else 'WORKER_FAILED'
    except OSError as exc:
        if isinstance(exc, TimeoutError):
            status = 'HARD_DEADLINE'
        else:
            error = getattr(exc, 'winerror', None)
        if process.process:
            killed = elapsed()
            worker_exited = k.WaitForSingleObject(process.process, 0) == WAIT_OBJECT_0
            try:
                if assigned:
                    winjob.checked(k.TerminateJobObject(job, 124))
                    stats = wait_tree(job, process.process, monotonic() + CLEANUP_OBSERVATION_SECONDS)
                    if stats is None:
                        raise TimeoutError
                else:
                    # Assignment failed. The owned process has never been resumed.
                    winjob.checked(k.TerminateProcess(process.process, 125))
                    if k.WaitForSingleObject(process.process, int(CLEANUP_OBSERVATION_SECONDS * 1000)) != WAIT_OBJECT_0:
                        raise TimeoutError
                confirmed = elapsed()
            except OSError:
                status, confirmed = 'CLEANUP_UNCONFIRMED', None
    finally:
        for handle in (job, process.thread, process.process):
            if handle and not k.CloseHandle(handle):
                status, confirmed = 'CLEANUP_UNCONFIRMED', None
    return Observation(status, round(seconds * 1000), elapsed(), killed, confirmed,
                       None if stats is None else stats.total, None if stats is None else stats.active, code, error,
                       worker_exited)
