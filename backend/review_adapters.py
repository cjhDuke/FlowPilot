"""Unified read-only independent review adapter layer."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

import aliyun_adapter
import codex_adapter


class ReviewAdapterError(RuntimeError):
    """Safe, non-secret review adapter failure."""


class ReviewFindingItem(BaseModel, extra="forbid"):
    severity: Literal["blocker", "major", "minor", "question"]
    path: str
    line_start: int | None = None
    line_end: int | None = None
    title: str
    evidence: str
    impact: str
    suggestion: str


class ReviewOutput(BaseModel, extra="forbid"):
    verdict: Literal["approve", "request_changes", "comment"]
    summary: str
    findings: list[ReviewFindingItem]
    missed_requirements: list[str]
    dev_summary_check: str


def redact_text(text: str) -> str:
    if not isinstance(text, str):
        return str(text)
    # Redact Bearer tokens
    text = re.sub(r"(?i)bearer\s+[a-zA-Z0-9_\-\.]+", "Bearer [REDACTED]", text)
    # Redact api_key / token / secret key assignments
    text = re.sub(r"(?i)(api[_\-]?key|token|secret|password)\s*[:=]\s*['\"]?[a-zA-Z0-9_\-\.]{8,}['\"]?", r"\1=[REDACTED]", text)
    # Redact Windows user paths (e.g., C:\Users\Username or C:/Users/Username)
    text = re.sub(r"(?i)[a-z]:[/\\]users[/\\][a-zA-Z0-9_\-\.]+", "[REDACTED_USER_PATH]", text)
    # Redact Linux / Mac user paths (/home/username or /Users/username)
    text = re.sub(r"/(?:home|Users)/[a-zA-Z0-9_\-\.]+", "[REDACTED_USER_PATH]", text)
    return text


def validate_review_output(raw_obj: dict | Any, changed_files: set[str]) -> ReviewOutput:
    if isinstance(raw_obj, str):
        try:
            raw_obj = json.loads(raw_obj)
        except Exception:
            raise ReviewAdapterError("审查输出不是有效的 JSON 对象。")
    if not isinstance(raw_obj, dict):
        raise ReviewAdapterError("审查输出必须是字典对象。")

    # Normalize fields or validate via ReviewOutput model
    try:
        # First pass parse
        parsed = ReviewOutput.model_validate(raw_obj)
    except Exception as exc:
        raise ReviewAdapterError(f"审查输出不符合严格结构要求: {exc}")

    # Further validation & sanitization
    sanitized_findings = []
    for f in parsed.findings:
        path = f.path.strip()
        # Reject absolute paths or paths containing .. or leading/trailing issues
        if os.path.isabs(path) or ".." in Path(path).parts or not path:
            raise ReviewAdapterError(f"非法的审查文件路径: {f.path}")
        # Normalize backslashes to forward slashes
        path = path.replace("\\", "/")
        if path.startswith("/"):
            path = path.lstrip("/")

        line_start = f.line_start
        line_end = f.line_end
        if line_start is not None and line_end is not None and line_end < line_start:
            line_end = line_start

        sanitized_findings.append(
            ReviewFindingItem(
                severity=f.severity,
                path=path,
                line_start=line_start,
                line_end=line_end,
                title=redact_text(f.title),
                evidence=redact_text(f.evidence),
                impact=redact_text(f.impact),
                suggestion=redact_text(f.suggestion),
            )
        )

    return ReviewOutput(
        verdict=parsed.verdict,
        summary=redact_text(parsed.summary),
        findings=sanitized_findings,
        missed_requirements=[redact_text(m) for m in parsed.missed_requirements],
        dev_summary_check=redact_text(parsed.dev_summary_check),
    )


def build_review_prompt(package: dict) -> tuple[str, str]:
    goal = package.get("goal", "")
    acceptance = package.get("acceptance", "")
    diff = package.get("diff", "")
    changed_files = package.get("diff_files", [])
    dev_summary = package.get("dev_summary", "")

    files_str = "\n".join(f"- `{f}`" for f in changed_files) if changed_files else "无"

    system_prompt = (
        "你是一个极其严苛、独立且专业的代码审查专家。你的任务是：\n"
        "1. 先独立依据任务目标、验收条件与完整 Diff 形成问题判断，再核对开发者自述说明是否遗漏或矛盾。\n"
        "2. 严格检查是否存在 bug、安全漏洞、边界条件遗漏、类型错误或未满足的验收条件。\n"
        "3. 必须输出严格符合指定 JSON Schema 的对象，决不包含任何额外未定义的属性（extra='forbid'）。\n"
        "4. 所有 findings 中的 path 必须是仓库相对路径（使用正斜杠 /），且必须存在于变更文件列表中。\n"
    )

    user_prompt = (
        f"【任务目标】\n{goal}\n\n"
        f"【验收条件】\n{acceptance}\n\n"
        f"【变更文件列表】\n{files_str}\n\n"
        f"【开发者自述说明】\n{dev_summary}\n\n"
        f"【完整 Git Diff】\n{diff}\n\n"
        "请基于上述信息进行独立严密审查，并按要求的 JSON 结构输出审查结果。"
    )
    return system_prompt, user_prompt


def build_aliyun_body(model: str, package: dict) -> dict:
    system_prompt, user_prompt = build_review_prompt(package)
    
    # Check total diff size and safely truncate if > 64 KiB
    max_bytes = 64 * 1024
    diff = package.get("diff", "")
    if len(diff.encode("utf-8")) > max_bytes:
        truncated_diff = diff.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")
        package_copy = dict(package)
        package_copy["diff"] = truncated_diff + "\n\n[注: Diff 过长已进行安全截断]"
        system_prompt, user_prompt = build_review_prompt(package_copy)

    schema = ReviewOutput.model_json_schema()
    # Ensure additionalProperties is False recursively
    def _make_strict(s):
        if isinstance(s, dict):
            if s.get("type") == "object" or "properties" in s:
                s["additionalProperties"] = False
            for v in s.values():
                _make_strict(v)
        elif isinstance(s, list):
            for item in s:
                _make_strict(item)
        return s
    _make_strict(schema)

    user_prompt_with_schema = (
        f"{user_prompt}\n\n"
        f"请确保返回的 JSON 对象严格符合以下 Schema 定义：\n{json.dumps(schema, ensure_ascii=False)}"
    )

    return {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt_with_schema},
        ],
        "max_tokens": 1600,
        "stream": False,
        "enable_thinking": False,
        "response_format": {"type": "json_object"},
    }


def _kill_process_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def _run_probe_cmd(cmd: list[str], cwd: str, timeout: float = 4.0) -> tuple[int, bytes, bytes]:
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out or b"", err or b""
    except subprocess.TimeoutExpired:
        try:
            _kill_process_tree(proc.pid)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
        except Exception:
            pass
        raise


def probe_claude() -> dict:
    binary = shutil.which("claude.exe") or shutil.which("claude")
    result = dict(
        installed=bool(binary),
        version="",
        auth="未核验",
        ready=False,
        reason="未找到 Claude CLI，请检查本机安装。",
    )
    if not binary:
        return result
    try:
        with tempfile.TemporaryDirectory() as cwd:
            rc, out, _ = _run_probe_cmd([binary, "--version"], cwd, timeout=4.0)
            if rc != 0:
                result.update(reason="无法识别 Claude 版本。")
                return result
            result["version"] = out.decode(errors="replace").strip()[:80]

            auth_rc, auth_out_b, auth_err_b = _run_probe_cmd([binary, "auth", "status"], cwd, timeout=4.0)
            auth_out = (auth_out_b + auth_err_b).decode(errors="replace")
            logged_in = False
            try:
                parsed = json.loads(auth_out)
                if isinstance(parsed, dict):
                    logged_in = parsed.get("loggedIn") is True
            except Exception:
                logged_in = auth_rc == 0 and "logged in" in auth_out.lower() and "false" not in auth_out.lower()
            if auth_rc == 0 and logged_in:
                result.update(auth="已登录", ready=True, reason="")
            else:
                result.update(auth="未登录或状态未知", reason="Claude CLI 未登录或未授权（可在终端执行 claude auth login）。")
    except (OSError, subprocess.TimeoutExpired):
        result.update(reason="Claude CLI 检测失败或超时。")
    return result


def probe_reviewers(conn: sqlite3.Connection) -> dict:
    aliyun_res = aliyun_adapter.probe(conn)
    aliyun_public = {
        "id": "aliyun",
        "label": "阿里云模型（跨工具只读审查）",
        "cross_tool": True,
        "installed": True,
        "version": "",
        "auth": "已绑定密钥" if aliyun_res.get("ready") else "未配置",
        "ready": bool(aliyun_res.get("ready")),
        "model": aliyun_res.get("model", ""),
        "usage_known": True,
        "destination": aliyun_res.get("destination", aliyun_adapter.DESTINATION),
        "reason": aliyun_res.get("reason", ""),
    }

    claude_raw = probe_claude()
    claude_public = {
        "id": "claude",
        "label": "Claude Code CLI（跨工具只读审查）",
        "cross_tool": True,
        "installed": bool(claude_raw.get("installed")),
        "version": claude_raw.get("version", ""),
        "auth": claude_raw.get("auth", "未核验"),
        "ready": bool(claude_raw.get("ready")),
        "model": "本机订阅默认模型（运行时确认）",
        "usage_known": False,
        "destination": "本机 Claude Code CLI（独立只读工作树，禁用写与命令工具）",
        "reason": claude_raw.get("reason", ""),
    }

    codex_raw = codex_adapter.probe()
    codex_independent = {
        "id": "codex_independent",
        "label": "Codex 独立会话（同工具对照）",
        "cross_tool": False,
        "installed": bool(codex_raw.get("installed")),
        "version": codex_raw.get("version", ""),
        "auth": codex_raw.get("auth", "未核验"),
        "ready": bool(codex_raw.get("ready")),
        "model": "本机订阅默认模型（运行时确认）",
        "usage_known": False,
        "destination": "本机 Codex 独立只读工作树（同工具对照，不替代跨工具验收）",
        "reason": codex_raw.get("reason", ""),
    }

    return {
        "aliyun": aliyun_public,
        "claude": claude_public,
        "codex_independent": codex_independent,
    }


def _probe_aliyun_with_fingerprint(conn: sqlite3.Connection) -> dict:
    return aliyun_adapter.probe(conn)


def execute_claude_review(
    root: str,
    candidate_commit: str,
    package: dict,
    *,
    timeout: int = 240,
    register_proc=None,
) -> dict:
    binary = shutil.which("claude.exe") or shutil.which("claude")
    if not binary:
        raise ReviewAdapterError("未找到 Claude CLI。")

    from uuid import uuid4
    wt_parent = Path.home() / ".claude" / "worktrees" / f"flowpilot-ro-{uuid4().hex}"
    wt_parent.mkdir(parents=True, exist_ok=True)
    wt = wt_parent / "repo"

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        schema_path = Path(td) / "schema.json"
        out_path = Path(td) / "out.json"

        schema_data = ReviewOutput.model_json_schema()
        schema_path.write_text(json.dumps(schema_data, ensure_ascii=False), encoding="utf-8")

        subprocess.run(
            ["git", "-C", str(root), "worktree", "add", "--detach", "--force", str(wt), candidate_commit],
            capture_output=True,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

        try:
            system_prompt, user_prompt = build_review_prompt(package)
            full_prompt = f"{system_prompt}\n\n{user_prompt}"
            schema_inline = json.dumps(schema_data, ensure_ascii=False, separators=(",", ":"))

            cmd = [
                binary,
                "-p",
                "--output-format",
                "json",
                "--json-schema",
                schema_inline,
                "--restricted",
                "--tools",
                "Read,Grep,Glob",
                "--strict-mcp-config",
                "--permission-prompts",
                "none",
                "--no-session-persistence",
                "--disable-slash-commands",
                "--safe-mode",
            ]

            env = os.environ.copy()
            proc = subprocess.Popen(
                cmd,
                cwd=str(wt),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if register_proc is not None:
                try:
                    register_proc(proc, reliable=True)
                except Exception:
                    pass

            try:
                stdout_data, stderr_data = proc.communicate(input=full_prompt.encode("utf-8"), timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except Exception:
                    pass
                raise TimeoutError("Claude 审查执行超时。")

            if proc.returncode != 0:
                err_msg = redact_text(stderr_data.decode(errors="replace").strip()[:300])
                raise ReviewAdapterError(f"Claude 审查执行失败 (exit code {proc.returncode}): {err_msg}")

            output_text = stdout_data.decode(errors="replace").strip()
            if not output_text:
                raise ReviewAdapterError("Claude 审查输出为空。")

            try:
                envelope = json.loads(output_text)
            except Exception:
                envelope = output_text

            usage = None
            model_name = "claude-code"
            payload = envelope
            if isinstance(envelope, dict):
                if isinstance(envelope.get("usage"), dict):
                    usage = envelope["usage"]
                if isinstance(envelope.get("model"), str) and envelope["model"]:
                    model_name = envelope["model"]
                if "structured_output" in envelope and envelope["structured_output"] is not None:
                    payload = envelope["structured_output"]
                elif "result" in envelope and envelope["result"] is not None:
                    payload = envelope["result"]

            changed_files = set(package.get("diff_files", []))
            validated_output = validate_review_output(payload, changed_files)

            return {
                "output": validated_output.model_dump(),
                "model": model_name,
                "usage": usage,
                "cross_tool": True,
            }
        finally:
            subprocess.run(
                ["git", "-C", str(root), "worktree", "remove", "--force", str(wt)],
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            shutil.rmtree(wt_parent, ignore_errors=True)


def execute_aliyun_review(conn: sqlite3.Connection, expected_fingerprint: str, package: dict) -> dict:
    profile = aliyun_adapter._profile(conn)
    if profile is None:
        raise ReviewAdapterError("未找到唯一且有效的已保存 aliyun 配置。")
    body = build_aliyun_body(profile["model"], package)
    raw, usage = aliyun_adapter.execute(conn, expected_fingerprint, body)
    changed_files = set(package.get("diff_files", []))
    validated_output = validate_review_output(raw, changed_files)
    return {
        "output": validated_output.model_dump(),
        "model": profile["model"],
        "usage": usage,
        "cross_tool": True,
    }


def execute_codex_independent_review(
    root: str,
    candidate_commit: str,
    package: dict,
    *,
    timeout: int = 240,
    register_proc=None,
) -> dict:
    state = codex_adapter.probe()
    if not state["ready"]:
        raise ReviewAdapterError(state["reason"] or "Codex 当前不可执行。")
    binary = codex_adapter.executable()
    if not binary:
        raise ReviewAdapterError("未找到 Codex。")

    from uuid import uuid4
    wt_parent = Path.home() / ".codex" / "worktrees" / f"flowpilot-ro-{uuid4().hex}"
    wt_parent.mkdir(parents=True, exist_ok=True)
    wt = wt_parent / "repo"

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        schema_path = Path(td) / "schema.json"
        out_path = Path(td) / "out.json"

        schema_data = codex_adapter._strict_schema(ReviewOutput.model_json_schema())
        schema_path.write_text(json.dumps(schema_data, ensure_ascii=False), encoding="utf-8")

        subprocess.run(
            ["git", "-C", str(root), "worktree", "add", "--detach", "--force", str(wt), candidate_commit],
            capture_output=True,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

        try:
            system_prompt, user_prompt = build_review_prompt(package)
            full_prompt = f"{system_prompt}\n\n{user_prompt}"

            cmd = [
                binary,
                "exec",
                "-s",
                "read-only",
                "--ephemeral",
                "--skip-git-repo-check",
                "--color",
                "never",
                "-C",
                str(wt),
                "--output-schema",
                str(schema_path),
                "-o",
                str(out_path),
                "-",
            ]

            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=codex_adapter._clean_codex_env(),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if register_proc is not None:
                try:
                    register_proc(proc, reliable=True)
                except Exception:
                    pass

            try:
                stdout_data, stderr_data = proc.communicate(input=full_prompt.encode("utf-8"), timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except Exception:
                    pass
                raise TimeoutError("Codex 独立审查超时。")

            if proc.returncode != 0:
                err_msg = stderr_data.decode(errors="replace").strip()[:300]
                raise ReviewAdapterError(f"Codex 审查执行失败 (exit code {proc.returncode}): {err_msg}")

            if not out_path.is_file():
                raise ReviewAdapterError("Codex 审查未输出结果文件。")

            output_text = out_path.read_text(encoding="utf-8").strip()
            if not output_text:
                raise ReviewAdapterError("Codex 审查输出为空。")

            changed_files = set(package.get("diff_files", []))
            validated_output = validate_review_output(output_text, changed_files)

            return {
                "output": validated_output.model_dump(),
                "model": "codex-independent",
                "usage": None,
                "cross_tool": False,
            }
        finally:
            subprocess.run(
                ["git", "-C", str(root), "worktree", "remove", "--force", str(wt)],
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            shutil.rmtree(wt_parent, ignore_errors=True)


def execute_offline_review(package: dict, *, simulate_mode: str = "") -> dict:
    if simulate_mode == "fail_tool":
        raise ReviewAdapterError("模拟审查工具不可用")

    diff_files = package.get("diff_files", [])
    target_path = diff_files[0] if diff_files else "README.md"
    goal = package.get("goal", "完成代码改动")
    diff_text = package.get("diff", "")
    acceptance = package.get("acceptance", "")

    findings: list[ReviewFindingItem] = []
    missed_requirements: list[str] = []

    if "todo" in diff_text.lower() or "missing" in diff_text.lower():
        missed_requirements.append("候选变更中仍含未完成标记（TODO/MISSING），存在漏测需求风险。")
        findings.append(
            ReviewFindingItem(
                severity="blocker",
                path=target_path,
                line_start=1,
                line_end=10,
                title="检测到未完成的必需逻辑（漏测需求）",
                evidence=f"在 {target_path} 的 Diff 中发现未完成标记，尚未覆盖验收要求：{acceptance[:120] or goal[:120]}。",
                impact="会导致核心验收场景失效或遗漏边界处理。",
                suggestion="补全完整逻辑并移除未完成标记后重新通过 S3 检查。",
            )
        )
    else:
        findings.append(
            ReviewFindingItem(
                severity="major",
                path=target_path,
                line_start=1,
                line_end=5,
                title="建议补齐边界条件校验",
                evidence=f"针对目标「{goal[:80]}」的变更已修改 {target_path}，但未见显式异常输入边界处理。",
                impact="异常输入下可能出现非预期行为。",
                suggestion="在入口处补充空值与边界参数校验并增加回归测试。",
            )
        )

    findings.append(
        ReviewFindingItem(
            severity="question",
            path=target_path,
            line_start=1,
            line_end=3,
            title="是否需要同步更新调用方文档说明",
            evidence=f"本次仅修改了 {target_path}，未观察到配套使用说明变更。",
            impact="若属内部实现细节可忽略，否则可能影响后续维护。",
            suggestion="请负责人确认是否需要补充注释或说明；若无需调整可拒绝并记录理由。",
        )
    )

    verdict = "request_changes" if any(f.severity in ("blocker", "major") for f in findings) else "comment"
    output = ReviewOutput(
        verdict=verdict,
        summary=f"离线确定性审查完成，针对快照 {str(package.get('snapshot', ''))[:12]} 产出 {len(findings)} 条结构化意见。",
        findings=findings,
        missed_requirements=missed_requirements,
        dev_summary_check="已独立核对 Diff 与需求后对照开发者说明，未见越权写入。",
    )

    return {
        "output": output.model_dump(),
        "model": "offline-deterministic",
        "usage": None,
        "cross_tool": False,
    }
