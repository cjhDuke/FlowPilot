"""Single backend instance per FlowPilot database with desktop takeover support."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import secrets
import threading
import time
from pathlib import Path
from urllib import request as urllib_request

import process_tree


class DatabaseInstanceBusyError(RuntimeError):
    """同一数据库已有另一个仍在运行的 FlowPilot 后端实例。"""


_HELD_GUARD = threading.RLock()
_HELD: dict[str, "DatabaseInstance"] = {}


def instance_paths(database: str | os.PathLike[str]) -> tuple[Path, Path]:
    resolved = Path(database).expanduser().resolve(strict=False)
    return (
        resolved.with_name(resolved.name + ".instance.lock"),
        resolved.with_name(resolved.name + ".instance.json"),
    )


def _database_key(database: str | os.PathLike[str]) -> str:
    return os.path.normcase(str(Path(database).expanduser().resolve(strict=False)))


def read_instance_metadata(database: str | os.PathLike[str]) -> dict | None:
    _, meta_path = instance_paths(database)
    try:
        payload = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    return payload if isinstance(payload, dict) else None


def _request_desktop_shutdown(port: int, token: str, timeout: float = 1.5) -> bool:
    if port <= 0 or not token:
        return False
    url = f"http://127.0.0.1:{int(port)}/api/desktop/shutdown"
    request = urllib_request.Request(
        url,
        data=b"",
        method="POST",
        headers={
            "X-FlowPilot-Control": str(token),
            "Content-Type": "application/json",
        },
    )
    opener = urllib_request.build_opener(urllib_request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            return 200 <= int(getattr(response, "status", 0)) < 300
    except Exception:
        return False


class DatabaseInstance:
    """An exclusive lock plus discoverable metadata for one backend process."""

    def __init__(self, database: str | os.PathLike[str], *, control_token: str = ""):
        self.database = Path(database).expanduser().resolve(strict=False)
        self.lock_path, self.meta_path = instance_paths(self.database)
        self.pid = os.getpid()
        self.pid_created = process_tree.process_start_marker(self.pid)
        self.control_token = control_token or secrets.token_urlsafe(24)
        self.port = 0
        self.started = datetime.now(timezone.utc).isoformat()
        self._fd: int | None = None
        self._released = False
        self._state_lock = threading.RLock()

    def _try_lock(self) -> bool:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.lock_path), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\0")
            os.lseek(fd, 0, os.SEEK_SET)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self._fd = fd
        return True

    def _write_metadata(self) -> None:
        payload = {
            "pid": self.pid,
            "pid_created": self.pid_created,
            "database": str(self.database),
            "port": int(self.port or 0),
            "control_token": self.control_token,
            "started": self.started,
        }
        self.meta_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.meta_path.with_name(
            f"{self.meta_path.name}.{self.pid}.tmp"
        )
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(temporary, self.meta_path)

    def acquire(self, *, timeout: float = 0.0) -> bool:
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            if self._try_lock():
                self._released = False
                self._write_metadata()
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.1)

    def update(self, *, port: int | None = None, control_token: str | None = None) -> bool:
        with self._state_lock:
            if port is not None:
                self.port = int(port)
            if control_token:
                self.control_token = str(control_token)
            if self._fd is None or self._released:
                return False
            self._write_metadata()
            return True

    def release(self) -> None:
        with self._state_lock:
            if self._released:
                return
            self._released = True
            fd, self._fd = self._fd, None
        try:
            meta = read_instance_metadata(self.database)
            if meta and int(meta.get("pid") or 0) == self.pid:
                self.meta_path.unlink(missing_ok=True)
        except OSError:
            pass
        if fd is None:
            return
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass


def takeover_existing_instance(
    database: str | os.PathLike[str],
    *,
    timeout: float = 6.0,
) -> dict:
    """Stop a previous backend registered for this database and clear its record."""
    meta = read_instance_metadata(database)
    if not meta:
        return {"action": "none"}
    pid = int(meta.get("pid") or 0)
    marker = int(meta.get("pid_created") or 0)
    if pid == os.getpid():
        return {"action": "self", "pid": pid}
    alive = process_tree.is_process_alive(pid, marker) if pid > 0 else False
    if alive is False:
        try:
            instance_paths(database)[1].unlink(missing_ok=True)
        except OSError:
            pass
        return {"action": "stale", "pid": pid}

    graceful = False
    port = int(meta.get("port") or 0)
    token = str(meta.get("control_token") or "")
    if port > 0 and token:
        graceful = _request_desktop_shutdown(port, token)

    deadline = time.monotonic() + max(0.5, timeout)
    if graceful:
        while time.monotonic() < deadline:
            if process_tree.is_process_alive(pid, marker) is False:
                break
            time.sleep(0.1)

    still_alive = process_tree.is_process_alive(pid, marker) is not False
    forced = False
    if still_alive:
        if marker == 0:
            raise DatabaseInstanceBusyError(
                "同一数据库已有另一个 FlowPilot 后端实例运行，且无法确认其进程身份；"
                "请先关闭旧的 FlowPilot 窗口或结束该后端进程后重试。"
            )
        forced = True
        process_tree.terminate_process_tree(
            pid,
            expected_marker=marker,
            timeout=min(4.0, max(0.5, deadline - time.monotonic())),
        )

    try:
        current = read_instance_metadata(database)
        if not current or int(current.get("pid") or 0) == pid:
            instance_paths(database)[1].unlink(missing_ok=True)
    except OSError:
        pass
    return {
        "action": "terminated" if forced else "shutdown",
        "pid": pid,
        "graceful": graceful,
    }


def acquire_database_instance(
    database: str | os.PathLike[str],
    *,
    control_token: str = "",
    timeout: float = 0.0,
    allow_takeover: bool = False,
) -> DatabaseInstance:
    key = _database_key(database)
    with _HELD_GUARD:
        existing = _HELD.get(key)
        if (
            existing is not None
            and not existing._released
            and existing.pid == os.getpid()
        ):
            if control_token:
                existing.update(control_token=control_token)
            return existing

    if allow_takeover:
        takeover_existing_instance(database)
        timeout = max(timeout, 4.0)

    instance = DatabaseInstance(database, control_token=control_token)
    if not instance.acquire(timeout=timeout):
        raise DatabaseInstanceBusyError(
            "同一数据库已有另一个 FlowPilot 后端实例正在运行；"
            "请关闭旧窗口后重试，或确认旧实例已经退出。"
        )
    with _HELD_GUARD:
        _HELD[key] = instance
    return instance


def release_database_instance(instance: DatabaseInstance | None) -> None:
    if instance is None:
        return
    key = _database_key(instance.database)
    with _HELD_GUARD:
        if _HELD.get(key) is instance:
            _HELD.pop(key, None)
    instance.release()
