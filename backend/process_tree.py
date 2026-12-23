"""Keep descendants in a private job/group even after the launcher exits."""
from contextlib import contextmanager
import os
import signal
import subprocess


if os.name == "nt":
    import ctypes
    from ctypes.wintypes import DWORD, HANDLE

    _win = ctypes.WinDLL("kernel32", use_last_error=True)
    _win.CreateJobObjectW.restype = HANDLE
    _win.CreateToolhelp32Snapshot.restype = HANDLE
    _win.OpenThread.restype = HANDLE
    _CREATE_SUSPENDED = 0x00000004

    class _ThreadEntry(ctypes.Structure):
        _fields_ = [(name, DWORD) for name in (
            "size", "usage", "thread_id", "process_id", "base_priority", "delta_priority", "flags",
        )]

    def _resume(pid):
        # Popen closes the primary thread handle. The suspended process has one thread.
        snapshot = HANDLE(_win.CreateToolhelp32Snapshot(0x04, 0))  # TH32CS_SNAPTHREAD
        if snapshot.value == HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            entry = _ThreadEntry(ctypes.sizeof(_ThreadEntry))
            found = _win.Thread32First(snapshot, ctypes.byref(entry))
            while found and entry.process_id != pid:
                found = _win.Thread32Next(snapshot, ctypes.byref(entry))
            if not found:
                raise ctypes.WinError(ctypes.get_last_error())
            thread = HANDLE(_win.OpenThread(0x02, False, entry.thread_id))  # THREAD_SUSPEND_RESUME
            if not thread:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if _win.ResumeThread(thread) == -1:
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                _win.CloseHandle(thread)
        finally:
            _win.CloseHandle(snapshot)


@contextmanager
def managed_process(argv, **kwargs):
    windows = os.name == "nt"
    if windows:
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | _CREATE_SUSPENDED
    proc = subprocess.Popen(argv, start_new_session=not windows, **kwargs)
    if proc.returncode is not None:
        yield proc
        return
    job = None
    try:
        if windows:
            job = HANDLE(_win.CreateJobObjectW(None, None))
            if not job or not _win.AssignProcessToJobObject(job, HANDLE(int(proc._handle))):
                raise ctypes.WinError(ctypes.get_last_error())
            _resume(proc.pid)
        yield proc
    finally:
        try:
            if job:
                if not _win.TerminateJobObject(job, 1):
                    raise ctypes.WinError(ctypes.get_last_error())
            elif not windows:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        finally:
            if job:
                _win.CloseHandle(job)
            if proc.poll() is None:
                proc.kill()
                proc.wait()
