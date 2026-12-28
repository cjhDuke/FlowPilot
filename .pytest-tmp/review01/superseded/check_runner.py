"""Run one checklist command against an immutable Git commit copy.

This is isolation from workspace mutation, not a security sandbox: the command
can still use the host network and any host resources allowed to its account.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

import worktree_env
from process_tree import managed_process

_OUTPUT_LIMIT = 16_000
_ENV_KEYS = ("PATH", "PATHEXT", "SystemRoot", "WINDIR", "COMSPEC", "HOME", "USERPROFILE",
             "LANG", "LC_ALL", "TMP", "TEMP", "VIRTUAL_ENV",
             "ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "HOMEDRIVE")


class _TailCapture:
    """Drain a child pipe continuously while retaining only its last N bytes."""
    def __init__(self, pipe):
        self.pipe = pipe
        self.data = bytearray()
        self.completed = 0
        self.skipped = 0
        self.pytest_passed_cases = []
        self.node_passed_cases = []
        self.node_names = set()
        self.node_duplicate = False
        self.partial = b""
        self.thread = threading.Thread(target=self._read, daemon=True)

    def _read(self):
        while True:
            chunk = self.pipe.read1(4096)
            if not chunk:
                break
            lines = (self.partial + chunk).split(b"\n")
            self.partial = lines.pop()[-4096:]
            for line in lines:
                node_skipped = bool(re.match(
                    rb"^ok \d+ - .+ # (?:SKIP|TODO)\b", line.rstrip(b"\r"),
                ))
                if (node_skipped or re.search(rb"::.+?\s+(?:SKIPPED|XFAIL)\b", line)
                        or re.search(rb"^\s*ok \d+ - .+ # (?:SKIP|TODO)\b", line)):
                    self.skipped += 1
                if (not node_skipped
                        and (line.startswith((b"ok ", b"not ok ", "✔ ".encode(), "✖ ".encode()))
                             or (b"::" in line and re.search(
                                 rb" (PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b", line,
                             )))):
                    self.completed += 1
                if b"::" in line:
                    passed = re.match(rb"^\s*(.+?::.+?)\s+PASSED\b", line.rstrip(b"\r"))
                    if passed:
                        case = passed.group(1).decode("utf-8", "replace")
                        if case not in self.pytest_passed_cases:
                            self.pytest_passed_cases.append(case)
                passed_node = re.match(rb"^ok \d+ - (.+?)\s*$", line.rstrip(b"\r"))
                if passed_node and b" # " not in passed_node.group(1):
                    name = passed_node.group(1).decode("utf-8", "replace")
                    if name in self.node_names:
                        self.node_duplicate = True
                    else:
                        self.node_names.add(name)
                        self.node_passed_cases.append(name)
            self.data.extend(chunk)
            if len(self.data) > _OUTPUT_LIMIT:
                del self.data[:-_OUTPUT_LIMIT]

    def start(self):
        self.thread.start()

    def finish(self):
        self.thread.join(timeout=5)
        self.pipe.close()
        return bytes(self.data)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _normalize_argv(argv):
    if os.name != "nt" or not argv:
        return argv
    found = shutil.which(argv[0])
    if not found:
        return argv
    wrapper = Path(found)
    if wrapper.suffix.lower() not in {".cmd", ".bat"} or wrapper.stem.lower() != "npm":
        return argv
    script = wrapper.parent / "node_modules" / "npm" / "bin" / "npm-cli.js"
    node = wrapper.parent / "node.exe"
    if not node.is_file():
        resolved_node = shutil.which("node")
        if not resolved_node:
            return argv
        node = Path(resolved_node)
    if not script.is_file():
        return argv
    return [str(node.resolve()), str(script.resolve()), *argv[1:]]


def _resolve(argv):
    if not argv:
        return ""
    program = argv[0]
    if program in ("python", "python3"):
        return str(Path(sys.executable).resolve())
    found = shutil.which(program)
    if found and os.name == "nt" and Path(found).suffix.lower() in {".cmd", ".bat"}:
        return ""
    return str(Path(found).resolve()) if found else ""


def environment_problem(output):
    """Only match startup failures. A missing project-relative import may be a regression."""
    for pattern, reason in (
        (r"distribution ['\u0022]msedge['\u0022] is not found|browserType\.launch: Executable doesn't exist", "浏览器启动失败，未定位到 Edge 或浏览器可执行文件"),
        (r"\bEADDRINUSE\b|address already in use|WinError 10048", "测试端口已被占用"),
        (r"\b(?:EBUSY|ENOSPC)\b|No space left on device|临时目录清理失败", "临时目录或磁盘不可用"),
        (r"(?:Cannot find (?:module|package)|No module named) ['\u0022](?:playwright(?:-core)?|uvicorn|fastapi|pytest)['\u0022]", "测试依赖缺失"),
        (r"(?m)^(?:npm|node|python|pytest): (?:command )?not found", "测试程序不可用"),
    ):
        if re.search(pattern, output, re.I):
            return reason
    return ""


def _environment(program, item):
    env = {k: os.environ[k] for k in _ENV_KEYS if os.environ.get(k)}
    executable_digest = ""
    if program:
        digest = hashlib.sha256()
        with open(program, "rb") as executable:
            while block := executable.read(1024 * 1024):
                digest.update(block)
        executable_digest = digest.hexdigest()
    payload = {"executable": program, "executable_sha256": executable_digest,
               "environment": env, "platform": sys.platform}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def describe(item: dict) -> dict:
    """Describe the executable and host environment for a checklist item."""
    argv = _normalize_argv(item.get("argv") or [])
    program = _resolve(argv) if item.get("kind") != "manual" else ""
    if item.get("kind") == "manual":
        permissions = "人工检查；不会启动程序。"
    elif program:
        permissions = "将在临时提交副本中执行；不是安全沙箱，程序仍可访问本机网络及当前账户可访问的资源。不会自动安装依赖。"
    else:
        permissions = "找不到可执行程序；不会启动。"
    return {"program": program, "permissions": permissions,
            "environment": _environment(program, item)}


def _safe_member(name):
    if not name or "\\" in name or "\x00" in name or any(ord(ch) < 32 for ch in name):
        return False
    p = PurePosixPath(name)
    if p.is_absolute() or not all(part.lower() not in ("", ".", "..", ".git", "git~1") for part in name.split("/")):
        return False
    # Reject names that alias paths or special devices on Windows even if the
    # exporter happens to run on POSIX.
    return all(":" not in part and not part.endswith((".", " ")) and
               part.split(".")[0].upper() not in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
               for part in p.parts)


_export_batch = ContextVar("check_export_batch", default=None)


@contextmanager
def share_export():
    """One immutable Git snapshot per batch. Workers always write private copies."""
    token = _export_batch.set((threading.Lock(), {}))
    try:
        yield
    finally:
        _export_batch.reset(token)


def _read_export(root, commit):
    import repositories
    tree = repositories._git(root, "ls-tree", "-r", "-z", "-l", "--full-tree", commit)
    entries = []
    seen = set()
    total = 0
    for row in tree.split(b"\0"):
        if not row:
            continue
        try:
            metadata, raw_name = row.split(b"\t", 1)
            mode, kind, oid, size = metadata.decode("ascii").split()
            name = raw_name.decode("utf-8", "strict")
            size = int(size)
        except (ValueError, UnicodeError):
            raise ValueError("提交文件清单格式无效，已拒绝执行。") from None
        if (not _safe_member(name) or name in seen or kind != "blob"
                or mode not in ("100644", "100755")):
            raise ValueError("提交包含不安全路径、链接或特殊文件，已拒绝执行。")
        seen.add(name)
        total += size
        if size > 512 * 1024 * 1024 or total > 2 * 1024 * 1024 * 1024:
            raise ValueError("提交超过安全导出大小限制。")
        entries.append((name, mode, oid, size))
    # Batch-read the raw blob objects. No checkout filters or archive attributes
    # (export-ignore/export-subst) can alter the commit's byte content.
    objects = repositories._git(root, "cat-file", "--batch",
                                input_bytes=("".join(oid + "\n" for _, _, oid, _ in entries)).encode("ascii"))
    return tuple(entries), objects


def _export_source(root, commit):
    batch = _export_batch.get()
    if not batch or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
        return _read_export(root, commit)
    lock, cache = batch
    key = (root, commit)
    with lock:
        if cache.get(key) is not None:
            return cache[key]
        if not cache:
            snapshot = _read_export(root, commit)
            # Limit retention to one small snapshot per running batch.
            cache[key] = snapshot if len(snapshot[1]) <= 64 * 1024 * 1024 else None
            return snapshot
    return _read_export(root, commit)


def _export(root, commit, destination):
    entries, objects = _export_source(root, commit)
    cursor = 0
    for name, mode, oid, size in entries:
        line_end = objects.find(b"\n", cursor)
        if line_end < 0:
            raise ValueError("Git blob 响应不完整。")
        fields = objects[cursor:line_end].decode("ascii", "strict").split()
        if len(fields) != 3 or fields != [oid, "blob", str(size)]:
            raise ValueError("Git blob 清单与提交不符。")
        cursor = line_end + 1
        blob = objects[cursor:cursor + size]
        if len(blob) != size or objects[cursor + size:cursor + size + 1] != b"\n":
            raise ValueError("Git blob 字节数不符。")
        cursor += size + 1
        target = destination.joinpath(*PurePosixPath(name).parts)
        resolved_parent = target.parent.resolve()
        if not resolved_parent.is_relative_to(destination.resolve()):
            raise ValueError("提交路径越界，已拒绝执行。")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as output:
            output.write(blob)
        target.chmod(0o755 if mode == "100755" else 0o644)
    if cursor != len(objects):
        raise ValueError("Git blob 响应包含未请求数据。")


def _make_tree_writable(root: Path) -> None:
    """Clear read-only attributes so Windows can remove a check temp tree."""
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        for name in (*filenames, *dirnames):
            path = os.path.join(dirpath, name)
            if os.path.islink(path) or os.path.isjunction(path):
                continue
            try:
                os.chmod(path, 0o700)
            except OSError:
                pass


def _remove_temp_tree(target: Path) -> None:
    """Remove a check copy even when the check left read-only files behind."""
    def _retry_writable(func, path, _exc):
        os.chmod(path, 0o700)
        func(path)

    shutil.rmtree(target, onexc=_retry_writable)


def _redact(text):
    text = re.sub(r"(?i)(password|passwd|token|secret|api[_-]?key)(\s*[=:]\s*)[^\s,;]+",
                  r"\1\2[已隐藏]", text)
    text = re.sub(r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1[已隐藏]", text)
    text = re.sub(r'(?i)(["\'](?:password|secret|token|api[_-]?key)["\']\s*:\s*)["\'][^"\']*["\']', r'\1"[已隐藏]"', text)
    return text[-_OUTPUT_LIMIT:]


def _test_counts(argv, output):
    executable = Path(argv[0]).stem.lower()
    if executable in {"pytest", "py.test"} or (executable.startswith("python") and argv[1:3] == ["-m", "pytest"]):
        matches = re.findall(r"(?m)(\d+) passed(?:,\s*[^\n]*)?(?:\s+in\s+[\d.]+s(?: \([\d:]+\))?)?\s*=*\s*$", output)
        return int(matches[-1]) if matches else None
    npm_test = (Path(argv[0]).name in ("npm", "npm-cli.js") and argv[1:] == ["test"]
                or executable == "node" and len(argv) == 3 and Path(argv[1]).name == "npm-cli.js" and argv[2] == "test")
    if npm_test or ("--test" in argv and Path(argv[0]).name.lower().startswith("node")):
        # Node 24 emits spec reporter ℹ lines or TAP # lines.
        passes = re.findall(r"(?m)^# pass (\d+)\s*$", output)
        if passes:
            return int(passes[-1])
        spec_passes = re.findall(r"(?m)^ℹ pass (\d+)\s*$", output)
        if spec_passes:
            return int(spec_passes[-1])
        ok = re.findall(r"(?m)^ok \d+ - .+$", output)
        plans = re.findall(r"(?m)^1\.\.(\d+)\s*$", output)
        if plans and int(plans[-1]) == len(ok):
            return len(ok)
    return None


def _is_pytest(argv):
    executable = Path(argv[0]).stem.lower() if argv else ""
    return executable in {"pytest", "py.test"} or (
        executable.startswith("python") and argv[1:3] == ["-m", "pytest"]
    )


def _is_node_test(argv):
    executable = Path(argv[0]).name.lower() if argv else ""
    return executable.startswith("node") and "--test" in argv


def _failure_ids(argv, output):
    if "pytest" in " ".join(argv):
        found = re.findall(r"(?m)^(?:FAILED|ERROR)\s+(.+?)(?:\s+-\s+.*)?\s*$", output)
    elif "--test" in argv:
        found = re.findall(r"(?m)^not ok \d+ - (.+)$", output)
        found += re.findall(r"(?m)^✖\s+(.+)$", output)
    else:
        found = []
    # Node spec reporter appends elapsed time and repeats failing names at the end.
    return list(dict.fromkeys(re.sub(r"\s+\([\d.]+ms\)$", "", value.strip())
                              for value in found if value.strip() and not value.startswith("failing tests:")))


def run(root: str, commit: str, item: dict, description: dict, *, on_process=None,
        progress=None, case_progress=None, cancelled=None) -> dict:
    start_time = time.monotonic()
    timed_out = False
    interrupted = False
    completed = 0
    skipped = 0
    started, ended = _now(), ""
    cwd = ""
    output = ""
    exit_code = None
    failures = []
    passed_cases = []
    status, reason = "blocked", "检查未能安全启动。"
    no_tests = False
    temp = None
    runtime = {}
    try:
        if item.get("kind") == "manual":
            status, reason = "skipped", "人工检查不由运行器执行。"
        elif not isinstance(item.get("argv"), list) or not item["argv"]:
            status, reason = "blocked", "检查命令无效。"
        else:
            current = describe(item)
            if not description or current["program"] != description.get("program") or current["environment"] != description.get("environment"):
                status, reason = "blocked", "程序或运行环境与描述时不一致。"
            elif not current["program"]:
                status, reason = "blocked", "找不到检查程序。"
                no_tests = item.get("kind") == "test"
            else:
                temp = tempfile.mkdtemp(prefix="flowpilot-check-")
                checkout = Path(temp) / "source"
                checkout.mkdir()
                _export(str(Path(root).resolve()), commit, checkout)
                worktree_env.link_shared_env(root, checkout)
                runtime = {name: (checkout / name).is_dir() for name in worktree_env.SHARED_DIRS}
                relative_cwd = item.get("cwd", ".")
                if not _safe_member(relative_cwd) and relative_cwd != ".":
                    raise ValueError("检查工作目录不安全。")
                actual_cwd = checkout.joinpath(*PurePosixPath(relative_cwd).parts) if relative_cwd != "." else checkout
                if not actual_cwd.is_dir() or actual_cwd.resolve().is_relative_to(Path(temp).resolve()) is False:
                    raise ValueError("检查工作目录不存在或越界。")
                cwd = str(actual_cwd)
                argv = _normalize_argv(list(item["argv"]))
                argv[0] = current["program"]
                env = {k: os.environ[k] for k in _ENV_KEYS if os.environ.get(k)}
                scratch = Path(temp) / "tmp"
                scratch.mkdir()
                env.update(TEMP=str(scratch), TMP=str(scratch), TMPDIR=str(scratch))
                env["PYTHONDONTWRITEBYTECODE"] = "1"
                env["PYTHONIOENCODING"] = "utf-8"
                if progress or case_progress:
                    env["PYTHONUNBUFFERED"] = "1"
                flags = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW) if os.name == "nt" else 0
                with managed_process(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     creationflags=flags) as proc:
                    if on_process:
                        on_process(proc)
                    try:
                        import scheduler
                        q_id = scheduler.current_queue_id.get()
                        sched = scheduler.current_scheduler.get()
                        if q_id and sched:
                            sched.register_process(q_id, pid=proc.pid, proc=proc, stop_fn=proc.kill, reliable=True)
                    except Exception:
                        pass
                    capture = _TailCapture(proc.stdout)
                    capture.start()
                    deadline = time.monotonic() + item.get("timeout", 60)
                    while proc.poll() is None:
                        if cancelled and cancelled():
                            interrupted = True
                            break
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            timed_out = True
                            break
                        try:
                            proc.wait(timeout=min(1, remaining))
                        except subprocess.TimeoutExpired:
                            if progress:
                                progress(capture.completed, _redact(bytes(capture.data).decode("utf-8", "replace")))
                            if case_progress:
                                cases = (
                                    list(capture.node_passed_cases)
                                    if _is_node_test(argv)
                                    else list(capture.pytest_passed_cases)
                                )
                                if cases:
                                    case_progress(cases)
                raw = capture.finish()
                completed = capture.completed
                skipped = capture.skipped
                if _is_node_test(argv) and not capture.node_duplicate:
                    passed_cases = list(capture.node_passed_cases)
                elif _is_pytest(argv) or (timed_out and not _is_node_test(argv)):
                    passed_cases = list(capture.pytest_passed_cases)
                if progress:
                    progress(completed, _redact(raw.decode("utf-8", "replace")))
                if case_progress and passed_cases:
                    case_progress(passed_cases)
                output = _redact(raw.decode("utf-8", "replace"))
                if item.get("kind") == "test":
                    completed = max(completed, _test_counts(argv, output) or 0)
                exit_code = proc.returncode
                if interrupted:
                    status, reason = "blocked", "验证已停止，已终止整个进程树。"
                elif timed_out:
                    status, reason = "blocked", "检查超时，已终止整个进程树。"
                elif exit_code != 0:
                    if item.get("kind") == "test" and "pytest" in " ".join(argv) and exit_code == 5:
                        status, reason = "blocked", "pytest 未收集到测试用例。"
                        no_tests = True
                    elif problem := environment_problem(output):
                        status, reason = "blocked", problem
                    elif item.get("kind") == "test" and re.search(
                            r"(?i)(no module named|modulenotfounderror|cannot find module|err_module_not_found|command not found)", output):
                        status, reason = "blocked", "测试依赖或运行程序缺失。"
                    else:
                        status, reason = "failed", "检查命令退出码非零。"
                        failures = _failure_ids(argv, output)
                elif item.get("kind") == "test":
                    count = _test_counts(argv, output)
                    if count is None:
                        status, reason = "blocked", "无法识别测试通过用例数，拒绝判定通过。"
                    elif count <= 0:
                        status, reason = "blocked", "未发现实际通过的测试用例。"
                        no_tests = True
                    else:
                        status, reason = "passed", f"测试通过 {count} 个用例。"
                else:
                    status, reason = "passed", "构建命令成功退出。"
    except FileNotFoundError:
        status, reason = "blocked", "运行所需程序或 Git 不可用。"
    except subprocess.TimeoutExpired:
        status, reason = "blocked", "导出 Git 提交超时。"
    except (ValueError, OSError) as exc:
        status, reason = "blocked", str(exc) or "无法安全准备检查副本。"
    finally:
        if temp:
            try:
                worktree_env.unlink_shared_env(Path(temp) / "source")
                _remove_temp_tree(Path(temp))
            except OSError as exc:
                reason += f" 临时目录清理失败：{temp}（{exc.strerror or '未知原因'}）。"
                if status == "passed":
                    status = "blocked"
        ended = _now()
    exit_kind = _exit_kind(
        exit_code, status, item.get("kind") or "", timed_out=timed_out,
        interrupted=interrupted, output=output,
    )
    return {"status": status, "reason": reason, "output": output,
            "timed_out": timed_out, "completed_cases": completed,
            "elapsed_seconds": round(time.monotonic() - start_time, 2),
            "exit_code": exit_code, "runtime": runtime, "started": started, "ended": ended,
            "cwd": cwd, "failures": failures, "no_tests": no_tests,
            "passed_cases": passed_cases, "skipped_cases": skipped,
            "exit_kind": exit_kind}


_CRASH_CODES = {
    -11, -6, -7, -8, 139, 134, 135, 136,
    0xC0000005, 0xC00000FD, 0xC0000409, 0xC000001D,
    0xC0000094, 0xC0000006, 0xC0000002, 0xC0000017,
}
_CRASH_OUTPUT = re.compile(
    r"(?im)(?:^|\n)\s*(?:INTERNALERROR>|fatal python error:|fatal error:"
    r"|segmentation fault|access violation)"
    r"|worker ['\"][^'\"]+['\"] crashed|node down",
)
_TERMINATED_OUTPUT = re.compile(
    r"(?im)keyboardinterrupt|interrupted by (?:signal|user)|terminated by signal",
)


def _exit_kind(exit_code, status, kind, *, timed_out=False, interrupted=False,
               output=""):
    """Classify why a check process ended without guessing success."""
    if timed_out:
        return "timeout"
    if interrupted:
        return "cancelled"
    if exit_code is None:
        return "not_started"
    try:
        code = int(exit_code)
    except (TypeError, ValueError):
        return "unknown"
    if status == "passed" and code == 0:
        return "success"
    if code in _CRASH_CODES or _CRASH_OUTPUT.search(output or ""):
        return "crash"
    if (code < 0 or 128 <= code < 160
            or _TERMINATED_OUTPUT.search(output or "")):
        return "process_terminated"
    if status == "failed":
        if kind == "test":
            if code == 1:
                return "assertion_or_test_failure"
            if code == 2:
                return "process_terminated"
            if code in (3, 4, 5):
                return "environment"
            return "process_terminated"
        return "command_failed"
    if status == "blocked":
        return "environment"
    return "unknown"
