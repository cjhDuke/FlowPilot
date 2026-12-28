"""Keep descendants in a private job/group even after the launcher exits."""
from contextlib import contextmanager
from dataclasses import dataclass
import ctypes
import os
import signal
import subprocess
import threading
import time


class ProcessCancelledError(RuntimeError):
    """Raised when a managed subprocess is terminated due to cancellation."""

    def __init__(self, argv, *, elapsed: float = 0.0, tree_terminated: bool = True):
        self.argv = list(argv)
        self.elapsed = elapsed
        self.tree_terminated = tree_terminated
        super().__init__("操作已取消。")


@dataclass
class ManagedRunResult:
    args: list[str]
    returncode: int
    stdout: bytes
    stderr: bytes
    elapsed: float = 0.0
    timed_out: bool = False
    cancelled: bool = False
    tree_terminated: bool = False


if os.name == "nt":
    from ctypes.wintypes import BOOL, DWORD, FILETIME, HANDLE

    _win = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        _ntdll = ctypes.WinDLL("ntdll")
        _ntdll.NtResumeProcess.argtypes = [HANDLE]
        _ntdll.NtResumeProcess.restype = ctypes.c_long
    except (AttributeError, OSError):
        _ntdll = None
    _win.CreateJobObjectW.restype = HANDLE
    _win.CreateToolhelp32Snapshot.restype = HANDLE
    _win.OpenThread.restype = HANDLE
    _win.OpenProcess.restype = HANDLE
    _win.OpenProcess.argtypes = [DWORD, BOOL, DWORD]
    _win.CloseHandle.argtypes = [HANDLE]
    _win.AssignProcessToJobObject.argtypes = [HANDLE, HANDLE]
    _win.TerminateJobObject.argtypes = [HANDLE, DWORD]
    _win.GetExitCodeProcess.argtypes = [HANDLE, ctypes.POINTER(DWORD)]
    _win.TerminateProcess.argtypes = [HANDLE, DWORD]
    _win.GetProcessTimes.argtypes = [
        HANDLE,
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
    ]
    _CREATE_SUSPENDED = 0x00000004
    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _PROCESS_SYNCHRONIZE = 0x00100000
    _PROCESS_TERMINATE = 0x0001
    _STILL_ACTIVE = 259

    class _JobBasicLimitInformation(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", DWORD),
            ("SchedulingClass", DWORD),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [
            (name, ctypes.c_ulonglong)
            for name in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
            )
        ]

    class _JobExtendedLimitInformation(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JobBasicLimitInformation),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _win.SetInformationJobObject.argtypes = [
        HANDLE, DWORD, ctypes.c_void_p, DWORD,
    ]

    class _ThreadEntry(ctypes.Structure):
        _fields_ = [(name, DWORD) for name in (
            "size", "usage", "thread_id", "process_id", "base_priority", "delta_priority", "flags",
        )]

    def _resume(pid, process_handle=None):
        if process_handle is not None and _ntdll is not None:
            try:
                if _ntdll.NtResumeProcess(HANDLE(int(process_handle))) >= 0:
                    return
            except (OSError, ValueError, ctypes.ArgumentError):
                pass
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


_LOCK = threading.RLock()
_TRACKED_PROCESSES: list[subprocess.Popen] = []
_RUNTIME_JOB = None  # Windows job handle shared by every child of this backend.
_RUNTIME_JOB_CLOSED = False
_POPEN_PATCHED = False
_INTERNAL_SKIP = threading.local()


def _process_start_marker_from_handle(handle) -> int:
    if os.name != "nt" or not handle:
        return 0
    try:
        creation = FILETIME()
        exit_time = FILETIME()
        kernel = FILETIME()
        user = FILETIME()
        if not _win.GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_time),
            ctypes.byref(kernel),
            ctypes.byref(user),
        ):
            return 0
        return (int(creation.dwHighDateTime) << 32) | int(creation.dwLowDateTime)
    except Exception:
        return 0


def process_start_marker(pid: int | None) -> int:
    """Return a stable identity marker for a live process, or 0 when unknown."""
    if not pid or int(pid) <= 0:
        return 0
    if os.name == "nt":
        handle = _win.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return 0
        try:
            return _process_start_marker_from_handle(handle)
        finally:
            _win.CloseHandle(handle)
    try:
        stat = open(f"/proc/{int(pid)}/stat", encoding="utf-8", errors="replace").read()
        fields = stat.rsplit(")", 1)[1].split()
        return int(fields[19])  # starttime (field 22 overall)
    except Exception:
        return 0


def is_process_alive(pid: int | None, expected_marker: int = 0) -> bool | None:
    """Check process liveness, rejecting a different process that reused the PID."""
    if not pid or int(pid) <= 0:
        return False
    pid = int(pid)
    if os.name == "nt":
        handle = _win.OpenProcess(
            _PROCESS_QUERY_LIMITED_INFORMATION | _PROCESS_SYNCHRONIZE, False, pid,
        )
        if not handle:
            error = ctypes.get_last_error()
            if error == 5:  # ERROR_ACCESS_DENIED: cannot inspect, keep uncertain.
                return None
            return False
        try:
            exit_code = DWORD(0)
            if not _win.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return None
            if int(exit_code.value) != _STILL_ACTIVE:
                return False
            if expected_marker:
                actual = _process_start_marker_from_handle(handle)
                if actual and int(actual) != int(expected_marker):
                    return False
            return True
        finally:
            _win.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError as error:
        import errno
        if error.errno == errno.ESRCH:
            return False
        if error.errno == errno.EPERM:
            return True
        return None
    except Exception:
        return None
    if expected_marker:
        actual = process_start_marker(pid)
        if actual and int(actual) != int(expected_marker):
            return False
    return True


def terminate_process_tree(
    pid: int | None,
    *,
    expected_marker: int = 0,
    timeout: float = 2.0,
) -> bool:
    """Terminate one verified process tree and wait briefly for it to disappear."""
    if not pid or int(pid) <= 0:
        return True
    pid = int(pid)
    if is_process_alive(pid, expected_marker) is False:
        return True
    if os.name == "nt":
        _INTERNAL_SKIP.active = True
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=max(1.0, timeout),
                check=False,
            )
        except Exception:
            pass
        finally:
            _INTERNAL_SKIP.active = False
        if is_process_alive(pid, expected_marker) is True:
            handle = _win.OpenProcess(_PROCESS_TERMINATE, False, pid)
            if handle:
                try:
                    _win.TerminateProcess(handle, 1)
                finally:
                    _win.CloseHandle(handle)
    else:
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except Exception:
            try:
                os.kill(pid, signal.SIGKILL)
            except Exception:
                pass
    deadline = time.monotonic() + max(0.1, timeout)
    while time.monotonic() < deadline:
        if is_process_alive(pid, expected_marker) is False:
            return True
        time.sleep(0.05)
    return is_process_alive(pid, expected_marker) is False


def install_process_job() -> bool:
    """Route all children spawned by this process into one kill-on-close job."""
    global _RUNTIME_JOB, _RUNTIME_JOB_CLOSED, _POPEN_PATCHED
    with _LOCK:
        if _RUNTIME_JOB is not None:
            return True
        _RUNTIME_JOB_CLOSED = False
        if os.name == "nt":
            raw_job = _win.CreateJobObjectW(None, None)
            if not raw_job:
                return False
            job = HANDLE(raw_job)
            info = _JobExtendedLimitInformation()
            info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = _win.SetInformationJobObject(
                job,
                _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if not ok:
                _win.CloseHandle(job)
                return False
            _RUNTIME_JOB = job
        if not _POPEN_PATCHED:
            original_init = subprocess.Popen.__init__

            def patched_init(self, *args, **kwargs):
                original_init(self, *args, **kwargs)
                _track_spawned_process(self)

            subprocess.Popen.__init__ = patched_init
            _POPEN_PATCHED = True
        return True


def _track_spawned_process(proc: subprocess.Popen) -> None:
    if getattr(_INTERNAL_SKIP, "active", False):
        return
    kill_now = False
    with _LOCK:
        if _RUNTIME_JOB_CLOSED:
            kill_now = True
        else:
            _TRACKED_PROCESSES[:] = [p for p in _TRACKED_PROCESSES if p.poll() is None]
            _TRACKED_PROCESSES.append(proc)
            if os.name == "nt" and _RUNTIME_JOB is not None:
                try:
                    _win.AssignProcessToJobObject(
                        _RUNTIME_JOB, HANDLE(int(proc._handle)),
                    )
                except Exception:
                    pass
    if kill_now:
        try:
            proc.kill()
        except Exception:
            pass


def runtime_job_closed() -> bool:
    with _LOCK:
        return _RUNTIME_JOB_CLOSED


def terminate_all_children(timeout: float = 2.0) -> bool:
    """Kill every process spawned by this backend (including nested jobs)."""
    global _RUNTIME_JOB, _RUNTIME_JOB_CLOSED
    deadline = time.monotonic() + max(0.0, timeout)
    with _LOCK:
        job = _RUNTIME_JOB
        _RUNTIME_JOB = None
        _RUNTIME_JOB_CLOSED = True
        procs = [p for p in _TRACKED_PROCESSES if p.poll() is None]
        _TRACKED_PROCESSES.clear()
    if os.name == "nt" and job is not None:
        # Closing a kill-on-close job terminates direct and nested job members.
        try:
            _win.CloseHandle(job)
        except Exception:
            pass
    for proc in procs:
        if proc.poll() is not None:
            continue
        try:
            terminate_process_tree(
                proc.pid,
                timeout=max(0.1, deadline - time.monotonic()),
            )
        except Exception:
            pass
    all_dead = True
    for proc in procs:
        try:
            proc.wait(timeout=max(0.02, deadline - time.monotonic()))
        except Exception:
            if proc.poll() is None:
                try:
                    proc.kill()
                except Exception:
                    pass
                all_dead = False
    return all_dead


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
            _resume(proc.pid, proc._handle)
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


def run_managed(
    argv,
    *,
    timeout: float | None = 20,
    env: dict[str, str] | None = None,
    cwd=None,
    cancel_event: threading.Event | None = None,
    creationflags: int | None = None,
) -> ManagedRunResult:
    """Run a command inside a managed process tree with timeout and cancellation."""
    started = time.monotonic()
    if cancel_event is not None and cancel_event.is_set():
        raise ProcessCancelledError(argv, elapsed=0.0, tree_terminated=True)

    popen_kwargs = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "stdin": subprocess.DEVNULL,
    }
    if env is not None:
        popen_kwargs["env"] = env
    if cwd is not None:
        popen_kwargs["cwd"] = str(cwd)
    if os.name == "nt":
        flags = creationflags if creationflags is not None else getattr(subprocess, "CREATE_NO_WINDOW", 0)
        popen_kwargs["creationflags"] = flags

    if cancel_event is None:
        try:
            with managed_process(argv, **popen_kwargs) as proc:
                stdout_bytes, stderr_bytes = proc.communicate(timeout=timeout)
                returncode = proc.returncode
        except subprocess.TimeoutExpired as exc:
            exc.tree_terminated = True  # type: ignore[attr-defined]
            exc.elapsed = time.monotonic() - started  # type: ignore[attr-defined]
            raise
        return ManagedRunResult(
            args=list(argv),
            returncode=returncode,
            stdout=stdout_bytes or b"",
            stderr=stderr_bytes or b"",
            elapsed=time.monotonic() - started,
            timed_out=False,
            cancelled=False,
            tree_terminated=False,
        )

    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []

    def _drain(stream, target: list[bytes]) -> None:
        if stream is None:
            return
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                target.append(chunk)
        except OSError:
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    timed_out = False
    cancelled = False
    returncode = -1
    t_out: threading.Thread | None = None
    t_err: threading.Thread | None = None
    deadline = (started + float(timeout)) if timeout is not None else None

    with managed_process(argv, **popen_kwargs) as proc:
        t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True)
        t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
        t_out.start()
        t_err.start()

        while True:
            polled = proc.poll()
            if polled is not None:
                returncode = polled
                break
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                timed_out = True
                break
            step = 0.05
            if deadline is not None:
                step = min(step, max(0.01, deadline - now))
            try:
                returncode = proc.wait(timeout=step)
                break
            except subprocess.TimeoutExpired:
                continue

    # Exiting managed_process terminates the entire JobObject / process group,
    # unblocking any pipe readers immediately.
    if t_out is not None:
        t_out.join(timeout=2.0)
    if t_err is not None:
        t_err.join(timeout=2.0)

    elapsed = time.monotonic() - started
    stdout_bytes = b"".join(stdout_chunks)
    stderr_bytes = b"".join(stderr_chunks)

    if cancelled:
        raise ProcessCancelledError(argv, elapsed=elapsed, tree_terminated=True)
    if timed_out:
        exc = subprocess.TimeoutExpired(
            cmd=argv,
            timeout=timeout or 0,
            output=stdout_bytes,
            stderr=stderr_bytes,
        )
        exc.tree_terminated = True  # type: ignore[attr-defined]
        exc.elapsed = elapsed  # type: ignore[attr-defined]
        raise exc

    return ManagedRunResult(
        args=list(argv),
        returncode=returncode,
        stdout=stdout_bytes,
        stderr=stderr_bytes,
        elapsed=elapsed,
        timed_out=False,
        cancelled=False,
        tree_terminated=False,
    )
