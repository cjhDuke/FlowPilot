"""Keep descendants in a private job/group even after the launcher exits."""
from contextlib import contextmanager
from dataclasses import dataclass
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
    import ctypes
    from ctypes.wintypes import DWORD, HANDLE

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
    _CREATE_SUSPENDED = 0x00000004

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
