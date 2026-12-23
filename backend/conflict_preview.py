from __future__ import annotations

import atexit
from collections import defaultdict
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4


_LOCKS = defaultdict(threading.RLock)
_PREVIEWS: dict[str, _Preview] = {}
_BUILD_TIMEOUT_SECONDS = 600
_STOP_TIMEOUT_SECONDS = 5
_ENV_NAMES = {
    "APPDATA",
    "COMSPEC",
    "HOME",
    "HOMEDRIVE",
    "HOMEPATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "LOCALAPPDATA",
    "PATH",
    "PATHEXT",
    "SYSTEMDRIVE",
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "USERPROFILE",
    "WINDIR",
}


@dataclass
class _Preview:
    process: Any
    url: str


def _value(session: Mapping[str, Any], name: str) -> Any:
    value = session.get(name)
    if value is None:
        raise RuntimeError(f"缺少候选会话字段：{name}")
    return value


def _session_id(session: Mapping[str, Any]) -> str:
    for name in ("sid", "session_id", "id"):
        value = session.get(name)
        if isinstance(value, (str, int)) and str(value).strip():
            return str(value).strip()
    raise RuntimeError("候选会话缺少有效 sid")


def _worktree(session: Mapping[str, Any]) -> Path:
    value = _value(session, "worktree_path")
    if not isinstance(value, (str, os.PathLike)) or "\x00" in os.fspath(value):
        raise RuntimeError("候选工作树路径无效")
    try:
        root = Path(value).resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise RuntimeError("候选工作树不存在") from exc
    if not root.is_dir():
        raise RuntimeError("候选工作树不是目录")
    return root


def _available_port() -> int:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            return int(listener.getsockname()[1])
    except OSError as exc:
        raise RuntimeError("无法分配候选预览端口") from exc


def _sanitized_env() -> dict[str, str]:
    environment = {
        name: value
        for name, value in os.environ.items()
        if name.upper() in _ENV_NAMES
    }
    environment["PYTHONUNBUFFERED"] = "1"
    environment["BROWSER"] = "none"
    return environment


def _state_paths(sid: str) -> tuple[Path, Path]:
    base = Path(tempfile.gettempdir()) / "flowpilot-conflict-previews"
    try:
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        token = hashlib.sha256(sid.encode("utf-8")).hexdigest()[:20]
        nonce = f"{time.time_ns()}-{uuid4().hex[:8]}"
        stem = f"{token}-{nonce}"
        return base / f"{stem}.sqlite3", base / f"{stem}.log"
    except OSError as exc:
        raise RuntimeError("无法准备候选预览状态目录") from exc


def _popen_options() -> dict[str, Any]:
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return {"creationflags": flags}
    return {"start_new_session": True}


def _start_process(
    argv: list[str],
    root: Path,
    environment: dict[str, str],
    log_path: Path,
) -> Any:
    try:
        log = log_path.open("ab")
    except OSError as exc:
        raise RuntimeError("无法创建候选预览日志") from exc
    try:
        return subprocess.Popen(
            argv,
            cwd=root,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            shell=False,
            **_popen_options(),
        )
    except OSError as exc:
        raise RuntimeError("无法启动候选版本") from exc
    finally:
        log.close()


def _is_flowpilot(root: Path) -> bool:
    return (root / "backend" / "main.py").is_file() and (
        root / "scripts" / "dev.ps1"
    ).is_file()


def _flowpilot_command(root: Path, port: int) -> list[str]:
    candidates = (
        root / ".venv" / "Scripts" / "python.exe",
        root / ".venv" / "bin" / "python",
    )
    python = next((str(path) for path in candidates if path.is_file()), sys.executable)
    return [
        python,
        "-m",
        "uvicorn",
        "main:app_factory",
        "--factory",
        "--app-dir",
        "backend",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
    ]


def _frontend_needs_build(root: Path) -> bool:
    frontend = root / "frontend"
    dist = frontend / "dist"
    try:
        if (frontend / "workbench").is_dir():
            outputs = [dist / "workbench" / name for name in ("app.js", "style.css", "index.html")]
            if not all(path.is_file() for path in outputs):
                return True
        else:
            outputs = [path for path in dist.rglob("*") if path.is_file()]
        if not outputs:
            return True
        newest_output = max(path.stat().st_mtime_ns for path in outputs)
        candidates = [root / "package.json", root / "scripts" / "build-workbench.mjs"]
        if frontend.is_dir():
            candidates.extend(frontend.rglob("*"))
        for path in candidates:
            if not path.is_file() or "node_modules" in path.parts:
                continue
            if path == dist or dist in path.parents:
                continue
            if path.stat().st_mtime_ns > newest_output:
                return True
        return False
    except OSError as exc:
        raise RuntimeError("无法检查候选前端构建状态") from exc


def _resolve_npm() -> str:
    executable = shutil.which("npm")
    if not executable:
        raise RuntimeError("未找到 npm，无法启动该候选版本")
    return executable


def _build_frontend(root: Path, log_path: Path) -> None:
    npm = _resolve_npm()
    process = _start_process(
        [npm, "run", "build"], root, _sanitized_env(), log_path
    )
    try:
        process.communicate(timeout=_BUILD_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as exc:
        _terminate_tree(process)
        raise RuntimeError("候选前端构建超时") from exc
    if process.returncode != 0:
        raise RuntimeError(f"候选前端构建失败（退出码 {process.returncode}）")


def _package_script(root: Path) -> tuple[str, str]:
    package_path = root / "package.json"
    try:
        package = json.loads(package_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("无法读取候选项目的 package.json") from exc
    scripts = package.get("scripts") if isinstance(package, dict) else None
    if not isinstance(scripts, dict):
        raise RuntimeError("候选项目没有可用的 npm 启动脚本")
    for name in ("dev", "start"):
        command = scripts.get(name)
        if isinstance(command, str) and command.strip():
            return name, command
    raise RuntimeError("候选项目没有 dev 或 start 启动脚本")


def _bind_arguments(command: str, port: int) -> list[str]:
    lowered = command.lower()
    if re.search(r"(^|[\s;&|])(vite|astro)([\s;&|]|$)", lowered):
        return ["--host", "127.0.0.1", "--port", str(port)]
    if re.search(r"(^|[\s;&|])next\s+(dev|start)([\s;&|]|$)", lowered):
        return ["-H", "127.0.0.1", "-p", str(port)]
    if "vue-cli-service serve" in lowered:
        return ["--host", "127.0.0.1", "--port", str(port)]
    if "webpack" in lowered and ("serve" in lowered or "dev-server" in lowered):
        return ["--host", "127.0.0.1", "--port", str(port)]
    if re.search(r"(^|[\s;&|])ng\s+serve([\s;&|]|$)", lowered):
        return ["--host", "127.0.0.1", "--port", str(port)]
    return []


def _generic_command(
    root: Path, port: int
) -> tuple[list[str], dict[str, str]]:
    script_name, script_command = _package_script(root)
    npm = _resolve_npm()
    environment = _sanitized_env()
    environment.update(
        {
            "HOST": "127.0.0.1",
            "PORT": str(port),
            "BROWSER": "none",
            "NODE_ENV": "development",
        }
    )
    argv = [npm, "start"] if script_name == "start" else [npm, "run", script_name]
    arguments = _bind_arguments(script_command, port)
    if arguments:
        argv.extend(["--", *arguments])
    return argv, environment


def _wait_ready(process, port, log_path):
    deadline = time.monotonic() + 30
    while process.poll() is None and time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.4):
                return
        except OSError:
            time.sleep(0.2)
    _terminate_tree(process)
    raise RuntimeError(f"候选版本未能监听本机端口 {port}，请检查启动日志 {log_path}")


def launch(session: Mapping[str, Any]) -> dict[str, str]:
    if not isinstance(session, Mapping):
        raise RuntimeError("候选会话格式无效")
    sid = _session_id(session)
    root = _worktree(session)

    with _LOCKS[sid]:
        current = _PREVIEWS.get(sid)
        if current is not None:
            try:
                running = current.process.poll() is None
            except (OSError, AttributeError):
                running = False
            if running:
                return {"message": "候选版本已在运行。", "url": current.url}
            _PREVIEWS.pop(sid, None)

        port = _available_port()
        database_path, log_path = _state_paths(sid)
        if _is_flowpilot(root):
            if _frontend_needs_build(root):
                _build_frontend(root, log_path)
            argv = _flowpilot_command(root, port)
            environment = _sanitized_env()
            environment.update(
                {
                    "FLOWPILOT_DB": str(database_path),
                    "FLOWPILOT_GITHUB_AUTO_SYNC": "0",
                    "FLOWPILOT_CHANGES": "0",
                    "FLOWPILOT_PREVIEW": "1",
                }
            )
        else:
            argv, environment = _generic_command(root, port)

        process = _start_process(argv, root, environment, log_path)
        if process.poll() is not None:
            raise RuntimeError(
                f"候选版本启动后立即退出（退出码 {process.returncode}）"
            )
        _wait_ready(process, port, log_path)
        url = f"http://127.0.0.1:{port}/"
        _PREVIEWS[sid] = _Preview(process=process, url=url)
        return {"message": "候选版本已启动。", "url": url}


def _wait(process: Any, seconds: float) -> None:
    try:
        process.wait(timeout=seconds)
    except (AttributeError, subprocess.TimeoutExpired, OSError):
        pass


def _terminate_tree(process: Any) -> None:
    try:
        if process.poll() is not None:
            return
    except (OSError, AttributeError):
        return

    pid = getattr(process, "pid", None)
    if os.name == "nt" and isinstance(pid, int):
        try:
            result = subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=_STOP_TIMEOUT_SECONDS,
                env=_sanitized_env(),
                shell=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode == 0:
                _wait(process, 1)
                return
        except (OSError, subprocess.TimeoutExpired):
            pass
    elif isinstance(pid, int):
        try:
            os.killpg(pid, signal.SIGTERM)
        except (OSError, ProcessLookupError):
            pass
        else:
            _wait(process, _STOP_TIMEOUT_SECONDS)
            try:
                if process.poll() is None:
                    os.killpg(pid, signal.SIGKILL)
                    _wait(process, 1)
            except (OSError, ProcessLookupError):
                pass

    try:
        if process.poll() is None:
            process.terminate()
            _wait(process, 2)
        if process.poll() is None:
            process.kill()
            _wait(process, 1)
    except (OSError, AttributeError):
        pass


def stop(sid: str) -> dict[str, str]:
    if not isinstance(sid, (str, int)) or not str(sid).strip():
        raise RuntimeError("候选会话缺少有效 sid")
    sid = str(sid).strip()
    with _LOCKS[sid]:
        preview = _PREVIEWS.pop(sid, None)
        if preview is None:
            return {"message": "没有运行中的候选版本。"}
        try:
            already_stopped = preview.process.poll() is not None
        except (OSError, AttributeError):
            already_stopped = True
        if already_stopped:
            return {"message": "候选版本已经停止。"}
        _terminate_tree(preview.process)
        try:
            stopped = preview.process.poll() is not None
        except (OSError, AttributeError):
            stopped = True
        if not stopped:
            _PREVIEWS[sid] = preview
            raise RuntimeError("无法停止候选版本")
        return {"message": "候选版本已停止。"}


@atexit.register
def _stop_previews():
    for preview in list(_PREVIEWS.values()):
        _terminate_tree(preview.process)
