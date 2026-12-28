from __future__ import annotations

import os
import re
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Any, Callable

_WRITE_LOCKS_GUARD = threading.Lock()
_WORKSPACE_WRITE_LOCKS: dict[str, threading.RLock] = {}


def workspace_write_lock(worktree_path: str) -> threading.RLock:
    try:
        key = os.path.normcase(str(Path(worktree_path).resolve(strict=False)))
    except (OSError, ValueError):
        key = os.path.normcase(str(worktree_path))
    with _WRITE_LOCKS_GUARD:
        if key not in _WORKSPACE_WRITE_LOCKS:
            _WORKSPACE_WRITE_LOCKS[key] = threading.RLock()
        return _WORKSPACE_WRITE_LOCKS[key]


class SandboxViolationError(ValueError):
    pass


def resolve_workspace_path(worktree_path: str | Path, rel_path: str, *, allow_missing: bool = False) -> Path:
    root = Path(worktree_path).resolve(strict=True)
    if not root.is_dir():
        raise SandboxViolationError(f"工作区路径无效或不是目录: {worktree_path}")

    # Handle absolute paths or relative paths safely
    p = Path(rel_path)
    if p.is_absolute():
        try:
            target = p.resolve(strict=False)
        except Exception:
            raise SandboxViolationError(f"绝对路径无法解析: {rel_path}")
    else:
        target = (root / p).resolve(strict=False)

    # Check if target is relative to root
    try:
        target.relative_to(root)
    except ValueError:
        raise SandboxViolationError(f"路径越界拒绝访问: {rel_path}")

    # Check .git restriction
    git_dir = root / ".git"
    try:
        if target == git_dir or target.is_relative_to(git_dir):
            raise SandboxViolationError("拒绝访问或写入 .git 目录内部")
    except ValueError:
        pass

    if target.exists():
        resolved = target.resolve(strict=True)
        try:
            resolved.relative_to(root)
        except ValueError:
            raise SandboxViolationError(f"解析后路径越界: {rel_path}")
        try:
            if resolved == git_dir or resolved.is_relative_to(git_dir):
                raise SandboxViolationError("拒绝访问或写入 .git 目录内部")
        except ValueError:
            pass
        return resolved
    else:
        if not allow_missing:
            raise SandboxViolationError(f"文件或目录不存在: {rel_path}")
        
        # allow_missing=True: find closest existing parent
        existing = target
        parts_to_check = []
        while not existing.exists():
            parts_to_check.append(existing.name)
            parent = existing.parent
            if parent == existing:
                break
            existing = parent

        existing_resolved = existing.resolve(strict=True)
        try:
            existing_resolved.relative_to(root)
        except ValueError:
            raise SandboxViolationError(f"父目录越界: {rel_path}")

        # Check remaining parts for '..' or symlink escape
        full_parts = Path(rel_path).parts
        for part in full_parts:
            if part == "..":
                raise SandboxViolationError("路径中包含 .. 逃逸符")

        return target


def validate_command(command: str, mode: str, *, allow_git_mutation: bool = False) -> None:
    if not isinstance(command, str) or not command.strip():
        raise SandboxViolationError("命令不能为空")
    
    cmd_lower = command.lower()

    if not allow_git_mutation:
        git_mut_patterns = [
            r"\bgit\s+(commit|push|merge|rebase|reset|clean|cherry-pick|revert|tag\s+-d|branch\s+-[dD]|checkout\s+--)\b",
            r"\brm\s+-rf\b",
            r"\brd\s+/s\b",
            r"\bremove-item\b.*-recurse\b",
        ]
        for pat in git_mut_patterns:
            if re.search(pat, cmd_lower):
                raise SandboxViolationError(f"检测到未授权的 Git 变更或高危删除操作: {command}")

    if mode == "readonly":
        ro_forbidden = [
            r">", r">>", r"\btee-object\b", r"\bset-content\b", r"\bout-file\b", r"\badd-content\b",
            r"\brm\s+", r"\bdel\s+", r"\bmv\s+", r"\bmove\s+", r"\bcp\s+", r"\bcopy\s+",
            r"\bmkdir\s+", r"\brmdir\s+", r"\btouch\s+",
            r"\bgit\s+add\b", r"\bgit\s+apply\b", r"\bgit\s+restore\b", r"\bgit\s+stash\b",
            r"\bsed\s+-i\b", r"\bnpm\s+install\b", r"\bpip\s+install\b",
        ]
        for pat in ro_forbidden:
            if re.search(pat, cmd_lower):
                raise SandboxViolationError(f"只读模式下拒绝执行写操作命令: {command}")


def snapshot_worktree_status(worktree_path: str | Path) -> dict[str, str]:
    root = Path(worktree_path)
    if not (root / ".git").is_dir():
        return {}
    try:
        res = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=10,
        )
        if res.returncode != 0:
            return {}
        status_map = {}
        for line in res.stdout.splitlines():
            if len(line) > 3:
                code = line[:2].strip()
                path_str = line[3:].strip().strip('"')
                status_map[path_str] = code
        return status_map
    except Exception:
        return {}


def diff_worktree_snapshots(before: dict[str, str], after: dict[str, str]) -> list[dict[str, str]]:
    changes = []
    all_paths = sorted(set(before.keys()) | set(after.keys()))
    for p in all_paths:
        b_val = before.get(p)
        a_val = after.get(p)
        if b_val != a_val:
            st = a_val or "D"
            changes.append({"path": p, "status": st})
    return changes


def _test_summary(command: str, output: str) -> dict | None:
    # None 表示普通命令，空字典表示测试启动了但没有可用的统计，不沿用上次的数字。
    if re.search(r"\bunittest\b", command):
        match = re.search(r"(?m)^Ran (\d+) tests? in .+\n\s*(OK|FAILED)(?: \(([^)]*)\))?\s*$", output)
        if match:
            total = int(match[1])
            other = sum(map(int, re.findall(r"=(\d+)", match[3] or "")))
            if total >= other and (other or match[2] == "OK"):
                return {"total": total, "passed": total - other}
        return {}
    if re.search(r"\bpytest\b", command):
        lines = re.findall(r"(?m)^=* *([\d\w ,]+) in [\d.]+s.*$", output)
        if lines:
            counts = {k: int(n) for n, k in re.findall(r"(\d+) (\w+)", lines[-1])}
            total = sum(counts.get(k, 0) for k in ("passed", "failed", "error", "errors", "skipped", "xfailed", "xpassed"))
            if total:
                return {"total": total, "passed": counts.get("passed", 0)}
        return {}
    if ("--test" in command and "node" in command) or re.search(r"\b(?:npm|pnpm|yarn)\s+(?:run\s+)?test\b", command):
        counts = dict(re.findall(r"(?m)^[#ℹ] (tests|pass) (\d+)\s*$", output))
        if "tests" in counts and "pass" in counts:
            return {"total": int(counts["tests"]), "passed": int(counts["pass"])}
        return {}
    return None


def _write_source(target: Path, content: str, original: str) -> int:
    # Python 的默认文本模式会在 Windows 上把 LF 隐式改成 CRLF。
    first = re.search(r"\r\n|\n|\r", original)
    newline = first.group() if first else "\n"
    text = content.replace("\r\n", "\n").replace("\r", "\n")
    if original.endswith(("\n", "\r")) and text and not text.endswith("\n"):
        text += "\n"
    if original.startswith("\ufeff") and not text.startswith("\ufeff"):
        text = "\ufeff" + text
    return target.write_bytes(text.replace("\n", newline).encode("utf-8"))


class WorkspaceSandbox:
    def __init__(
        self,
        agent_id: str,
        worktree_path: str,
        mode: str = "readonly",
        actor: str = "main_agent",
        task_id: str = "",
        turn_message_id: str = "",
        scope: str = "",
        allow_git_mutation: bool = False,
        on_event: Callable[[Any], None] | None = None,
    ):
        self.agent_id = agent_id
        self.worktree_path = str(Path(worktree_path).resolve())
        self.mode = mode
        self.actor = actor
        self.task_id = task_id
        self.turn_message_id = turn_message_id
        self.scope = scope
        self.allow_git_mutation = allow_git_mutation
        self.on_event = on_event

        self.events: list[dict[str, Any]] = []
        self.tool_calls: list[dict[str, Any]] = []
        self.commands: list[dict[str, Any]] = []
        self.file_changes: list[dict[str, Any]] = []

    def _emit(self, kind: str, title: str, detail: str = "", data: dict[str, Any] | None = None) -> dict[str, Any]:
        from harness.types import HarnessEvent
        ev = HarnessEvent(
            id=str(uuid.uuid4()),
            kind=kind,
            actor=self.actor,
            agent_id=self.agent_id,
            task_id=self.task_id,
            turn_message_id=self.turn_message_id,
            title=title,
            detail=detail,
            data=data or {},
        )
        d = ev.to_dict()
        self.events.append(d)
        if self.on_event:
            try:
                self.on_event(d)
            except Exception:
                pass
        return d

    def list_files(self, path: str = ".", max_depth: int = 3, limit: int = 200) -> dict[str, Any]:
        try:
            root = resolve_workspace_path(self.worktree_path, path)
            ignored_dirs = {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache"}
            results = []
            
            for current_root, dirs, files in os.walk(str(root)):
                current_p = Path(current_root)
                try:
                    rel_depth = len(current_p.relative_to(root).parts)
                except ValueError:
                    rel_depth = 0
                if rel_depth >= max_depth:
                    dirs.clear()
                    continue

                # Filter ignored dirs in place
                dirs[:] = [d for d in dirs if d not in ignored_dirs]

                for f in files:
                    fp = current_p / f
                    try:
                        rel = fp.relative_to(root).as_posix()
                        results.append(rel)
                        if len(results) >= limit:
                            break
                    except ValueError:
                        pass
                if len(results) >= limit:
                    break

            return {"ok": True, "files": results, "count": len(results)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def read_file(self, path: str, start_line: int = 1, end_line: int = 200) -> dict[str, Any]:
        try:
            target = resolve_workspace_path(self.worktree_path, path)
            if not target.is_file():
                return {"ok": False, "error": f"不是文件: {path}"}
            
            with open(target, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()

            total_lines = len(lines)
            s_idx = max(0, start_line - 1)
            e_idx = min(total_lines, end_line)
            selected = lines[s_idx:e_idx]

            # Limit check: 400 lines / 24000 chars
            if len(selected) > 400:
                selected = selected[:400]
                e_idx = s_idx + 400

            text_content = "".join(selected)
            if len(text_content) > 24000:
                text_content = text_content[:24000]

            numbered = "".join(f"{s_idx + i + 1:4d} | {line}" for i, line in enumerate(selected))
            return {
                "ok": True,
                "path": path,
                "content": numbered,
                "total_lines": total_lines,
                "start_line": s_idx + 1,
                "end_line": e_idx,
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def search_code(self, query: str, path: str = ".", file_glob: str = "", max_results: int = 50) -> dict[str, Any]:
        try:
            root = resolve_workspace_path(self.worktree_path, path)
            ignored_dirs = {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache"}
            results = []
            q_lower = query.lower()

            single_file = root.is_file()
            entries = [(root.parent, [], [root.name])] if single_file else os.walk(str(root))
            for current_root, dirs, files in entries:
                dirs[:] = [d for d in dirs if d not in ignored_dirs]
                current_p = Path(current_root)

                for f in files:
                    if file_glob and not Path(f).match(file_glob):
                        continue
                    fp = current_p / f
                    try:
                        # Skip binary / large files > 1MB
                        if fp.stat().st_size > 1024 * 1024:
                            continue
                        with open(fp, "r", encoding="utf-8", errors="strict") as file_obj:
                            for idx, line in enumerate(file_obj, 1):
                                if q_lower in line.lower():
                                    rel = fp.relative_to(self.worktree_path if single_file else root).as_posix()
                                    results.append({"file": rel, "line": idx, "text": line.strip()})
                                    if len(results) >= max_results:
                                        return {"ok": True, "results": results}
                    except Exception:
                        continue
            return {"ok": True, "results": results}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def git_diff(self, path: str = "", staged: bool = False) -> dict[str, Any]:
        try:
            root = Path(self.worktree_path)
            cmd_status = ["git", "status", "--short"]
            res_status = subprocess.run(
                cmd_status, cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
                stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10
            )

            cmd_diff = ["git", "diff"]
            if staged:
                cmd_diff.append("--cached")
            if path:
                cmd_diff.append(path)

            res_diff = subprocess.run(
                cmd_diff, cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
                stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10
            )

            diff_text = res_diff.stdout
            if len(diff_text) > 16000:
                diff_text = diff_text[:16000] + "\n...[diff truncated]"

            return {
                "ok": True,
                "status": res_status.stdout,
                "diff": diff_text,
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def write_file(self, path: str, content: str) -> dict[str, Any]:
        if self.mode != "code":
            return {"ok": False, "error": "只读模式下不允许写入文件"}
        try:
            target = resolve_workspace_path(self.worktree_path, path, allow_missing=True)
            with workspace_write_lock(self.worktree_path):
                target.parent.mkdir(parents=True, exist_ok=True)
                original = target.read_bytes().decode("utf-8") if target.exists() else ""
                size = _write_source(target, content, original)

            rel = Path(target).relative_to(Path(self.worktree_path)).as_posix()
            fc = {"path": rel, "action": "write"}
            self.file_changes.append(fc)
            self._emit("file_change", f"写入文件: {rel}", detail=f"大小: {size} 字节", data=fc)
            return {"ok": True, "path": rel, "bytes_written": size}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def edit_file(self, path: str, old_text: str, new_text: str) -> dict[str, Any]:
        if self.mode != "code":
            return {"ok": False, "error": "只读模式下不允许修改文件"}
        try:
            target = resolve_workspace_path(self.worktree_path, path)
            if not target.is_file():
                return {"ok": False, "error": f"文件不存在: {path}"}

            with workspace_write_lock(self.worktree_path):
                original = target.read_bytes().decode("utf-8")
                content = original.replace("\r\n", "\n")
                old_text = old_text.replace("\r\n", "\n")
                count = content.count(old_text)
                if count == 0:
                    return {"ok": False, "error": "未找到需要替换的文本 (old_text)"}
                if count > 1:
                    return {"ok": False, "error": f"old_text 匹配到 {count} 处，必须提供足够的上下文使其唯一"}

                new_content = content.replace(old_text, new_text, 1)
                _write_source(target, new_content, original)

            rel = Path(target).relative_to(Path(self.worktree_path)).as_posix()
            fc = {"path": rel, "action": "edit"}
            self.file_changes.append(fc)
            self._emit("file_change", f"修改文件: {rel}", detail=f"替换长度: {len(old_text)} -> {len(new_text)}", data=fc)
            return {"ok": True, "path": rel}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def run_command(self, command: str, timeout: int = 60) -> dict[str, Any]:
        try:
            validate_command(command, self.mode, allow_git_mutation=self.allow_git_mutation)
            t_sec = max(1, min(180, timeout))

            if self.mode == "code":
                lock = workspace_write_lock(self.worktree_path)
            else:
                lock = None

            def _do_run():
                p = subprocess.Popen(
                    command,
                    shell=True,
                    cwd=self.worktree_path,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    stdin=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                try:
                    stdout, stderr = p.communicate(timeout=t_sec)
                    return p.returncode, stdout, stderr
                except subprocess.TimeoutExpired:
                    # Kill process tree on Windows
                    try:
                        subprocess.run(
                            ["taskkill", "/F", "/T", "/PID", str(p.pid)],
                            capture_output=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        )
                    except Exception:
                        p.kill()
                    return -999, "", f"命令执行超时 (>{t_sec}s)"

            if lock:
                with lock:
                    code, out, err = _do_run()
            else:
                code, out, err = _do_run()

            tests = _test_summary(command, out[-4096:] + "\n" + err[-4096:])
            if len(out) > 12000:
                out = out[:12000] + "\n...[stdout truncated]"
            if len(err) > 12000:
                err = err[:12000] + "\n...[stderr truncated]"

            cmd_info = {"command": command, "exit_code": code}
            self.commands.append(cmd_info)
            self._emit("command", f"执行命令: {command}", detail=f"退出码: {code}",
                       data={**cmd_info, "tests": tests})

            return {
                "ok": code == 0,
                "exit_code": code,
                "stdout": out,
                "stderr": err,
            }
        except Exception as e:
            return {"ok": False, "exit_code": -1, "stdout": "", "stderr": str(e)}

    def tool_schemas(self) -> list[dict[str, Any]]:
        schemas = [
            {
                "type": "function",
                "function": {
                    "name": "list_files",
                    "description": "列出工作区中的文件与目录",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "default": "."},
                            "max_depth": {"type": "integer", "default": 3},
                            "limit": {"type": "integer", "default": 200},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "读取文件指定行范围的内容（带行号）",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "start_line": {"type": "integer", "default": 1},
                            "end_line": {"type": "integer", "default": 200},
                        },
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "search_code",
                    "description": "按关键字搜索代码，path 可以是工作区内的单个文件或目录",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string"},
                            "path": {"type": "string", "default": "."},
                            "file_glob": {"type": "string", "default": ""},
                            "max_results": {"type": "integer", "default": 50},
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "git_diff",
                    "description": "获取 git status 及 git diff 变更摘要",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "default": ""},
                            "staged": {"type": "boolean", "default": False},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "run_command",
                    "description": "在沙箱工作区中执行安全的 shell 命令",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "command": {"type": "string"},
                            "timeout": {"type": "integer", "default": 60},
                        },
                        "required": ["command"],
                    },
                },
            },
        ]

        if self.mode == "code":
            schemas.extend([
                {
                    "type": "function",
                    "function": {
                        "name": "write_file",
                        "description": "向工作区写入或创建文件",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string"},
                                "content": {"type": "string"},
                            },
                            "required": ["path", "content"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "edit_file",
                        "description": "精准替换文件中的文本片段（要求唯一匹配）",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string"},
                                "old_text": {"type": "string"},
                                "new_text": {"type": "string"},
                            },
                            "required": ["path", "old_text", "new_text"],
                        },
                    },
                },
            ])

        return schemas

    def execute_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.tool_calls.append({"name": name, "args": args})
        self._emit("tool_call", f"调用工具: {name}", detail=str(args), data={"name": name, "args": args})
        try:
            if name == "list_files":
                res = self.list_files(**args)
            elif name == "read_file":
                res = self.read_file(**args)
            elif name == "search_code":
                res = self.search_code(**args)
            elif name == "git_diff":
                res = self.git_diff(**args)
            elif name == "run_command":
                res = self.run_command(**args)
            elif name == "write_file":
                res = self.write_file(**args)
            elif name == "edit_file":
                res = self.edit_file(**args)
            else:
                res = {"ok": False, "error": f"未知工具: {name}"}

            self._emit("tool_result", f"工具结果: {name}", detail=f"ok={res.get('ok')}", data={"name": name, "result": res})
            return res
        except SandboxViolationError as sve:
            err_res = {"ok": False, "error": f"沙箱违规: {sve}"}
            self._emit("error", f"沙箱违规: {name}", detail=str(sve), data={"error": str(sve)})
            return err_res
        except Exception as e:
            err_res = {"ok": False, "error": str(e)}
            self._emit("error", f"工具执行异常: {name}", detail=str(e), data={"error": str(e)})
            return err_res
