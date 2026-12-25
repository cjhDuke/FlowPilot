from __future__ import annotations

from typing import Any, Callable

import cli_agents
import sqlite_runtime
from harness.sandbox import diff_worktree_snapshots, snapshot_worktree_status
from harness.types import HarnessEvent, HarnessResult


_MAX_EVENT_DETAIL = 4000
_MAX_RAW_LOG = 16000


def _clip(text: Any, limit: int) -> str:
    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    return value[:limit].rstrip() + "\n…（已截断）"


def _tail(text: Any, *, max_lines: int = 40, max_chars: int = 4000) -> str:
    value = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = value.splitlines()
    tail = "\n".join(lines[-max_lines:]).strip()
    if len(tail) > max_chars:
        tail = tail[-max_chars:]
    return tail


def _raw_log(text: Any) -> dict[str, Any]:
    value = str(text or "")
    bounded = value[:_MAX_RAW_LOG]
    return {
        "raw": bounded,
        "truncated": len(value) > len(bounded),
        "chars": len(value),
    }


def _event_group_key(event: dict[str, Any]) -> tuple[str, ...]:
    kind = str(event.get("kind") or "progress")
    if kind in ("command", "file_change", "tool_call"):
        return (kind,)
    return (kind, str(event.get("title") or ""))


def aggregate_cli_events(raw_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    order: list[tuple[str, ...]] = []
    for raw in raw_events:
        if not isinstance(raw, dict):
            continue
        event = {
            "kind": str(raw.get("kind") or "progress"),
            "title": str(raw.get("title") or ""),
            "detail": str(raw.get("detail") or ""),
            "data": raw.get("data") if isinstance(raw.get("data"), dict) else {},
        }
        key = _event_group_key(event)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(event)

    aggregated: list[dict[str, Any]] = []
    for key in order:
        items = groups[key]
        kind = items[0]["kind"]
        base_title = items[0]["title"] or "CLI 事件"
        lines: list[str] = []
        for item in items:
            detail = item["detail"].strip()
            if len(items) > 1 or kind in ("command", "file_change", "tool_call"):
                label = item["title"] or base_title
                lines.append(f"{label}: {detail}" if detail else label)
            elif detail:
                lines.append(detail)

        if kind == "command":
            command_ids = {
                str((item.get("data") or {}).get("item_id"))
                for item in items
                if (item.get("data") or {}).get("item_id")
            }
            command_names = {
                str((item.get("data") or {}).get("command") or "")
                for item in items
                if (item.get("data") or {}).get("command")
            }
            count = len(command_ids) or len(command_names) or len(items)
            title = f"命令执行 × {count}"
        elif kind == "file_change":
            paths = {
                str(change.get("path") or "")
                for item in items
                for change in ((item.get("data") or {}).get("changes") or [])
                if isinstance(change, dict) and change.get("path")
            }
            count = len(paths) or len(items)
            title = f"文件变更 × {count}"
        elif len(items) > 1:
            title = f"{base_title} × {len(items)}"
        else:
            title = base_title

        summary_items = []
        for item in items[:12]:
            item_data = dict(item.get("data") or {})
            if "output" in item_data:
                item_data["output"] = _clip(item_data["output"], 400)
            if isinstance(item_data.get("changes"), list):
                item_data["changes"] = item_data["changes"][:20]
            summary_items.append({
                "title": item["title"],
                "detail": _clip(item["detail"], 800),
                "data": item_data,
            })
        aggregated.append({
            "kind": kind,
            "title": title,
            "detail": _clip("\n".join(lines), _MAX_EVENT_DETAIL),
            "data": {
                "count": len(items),
                "items": summary_items,
            },
        })
    return aggregated


def _commands_from_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    commands: list[dict[str, Any]] = []
    seen: set[str] = set()
    for event in events:
        if event.get("kind") != "command":
            continue
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        if data.get("phase") != "completed":
            continue
        command = str(data.get("command") or event.get("detail") or "")
        item_id = str(data.get("item_id") or command)
        if item_id in seen:
            continue
        seen.add(item_id)
        commands.append({
            "command": command,
            "exit_code": data.get("exit_code"),
            "status": data.get("status") or "",
        })
    return commands


def run_cli_harness(
    agent_id: str,
    task_id: str,
    turn_message_id: str,
    actor: str,
    executor_id: str,
    prompt: str,
    worktree_path: str,
    mode: str = "code",
    model: str = "",
    reasoning_effort: str = "",
    timeout: int = 300,
    conn: Any | None = None,
    on_event: Callable[[Any], None] | None = None,
    on_process: Callable[[Any], None] | None = None,
    extra_args: list[str] | None = None,
    env_overrides: dict[str, str] | None = None,
    resume_session_id: str = "",
    include_codex_stderr: bool = False,
) -> HarnessResult:
    events: list[dict[str, Any]] = []
    tool_calls: list[dict[str, Any]] = []
    commands: list[dict[str, Any]] = []

    def _emit(kind: str, title: str, detail: str = "", data: dict[str, Any] | None = None):
        ev = HarnessEvent(
            id=str(__import__("uuid").uuid4()),
            kind=kind,
            actor=actor,
            agent_id=agent_id,
            task_id=task_id,
            turn_message_id=turn_message_id,
            title=title,
            detail=detail,
            data=data or {},
        )
        d = ev.to_dict()
        events.append(d)
        if len(events) > 120:
            events.pop(0)  # keep recent 120
        if on_event:
            try:
                on_event(d)
            except Exception:
                pass

    def _emit_structured(raw_events: list[dict[str, Any]], *, skip_file_change: bool = False):
        for event in aggregate_cli_events(raw_events):
            if skip_file_change and event.get("kind") == "file_change":
                continue
            _emit(
                str(event.get("kind") or "progress"),
                str(event.get("title") or ""),
                str(event.get("detail") or ""),
                event.get("data") if isinstance(event.get("data"), dict) else {},
            )

    def _emit_cli_log(stderr_text: str, *, failure: bool = False):
        if not stderr_text.strip():
            return
        _emit(
            "progress",
            "CLI 日志",
            _tail(stderr_text, max_lines=40 if failure else 60, max_chars=4000),
            {"stream": "stderr", **_raw_log(stderr_text)},
        )

    if executor_id == "flowpilot-deepseek" and conn is not None:
        env_overrides = {**(env_overrides or {}),
                         "FP_DS_DB": conn.execute("PRAGMA database_list").fetchone()[2],
                         "FP_DS_AGENT": agent_id, "FP_DS_TASK": task_id, "FP_DS_TURN": turn_message_id,
                         "FP_DS_ACTOR": actor}

    if conn is not None:
        sqlite_runtime.release_write_transaction(conn, f"启动 CLI 执行器 {executor_id}")
    before_snap = snapshot_worktree_status(worktree_path)

    stdout_lines: list[str] = []
    stderr_lines: list[str] = []

    def _on_output(stream_name: str, line: str):
        if stream_name == "stderr":
            stderr_lines.append(line)
        else:
            stdout_lines.append(line)

    _emit("progress", "CLI 执行", f"{executor_id} · {mode}")
    conflict_codex = actor == "conflict_agent" and executor_id == "codex"
    codex_options = {"conflict_codex": True} if conflict_codex else {}
    try:
        res = cli_agents.execute_cli_agent(
            executor_id,
            prompt,
            worktree_path,
            timeout=timeout,
            conn=conn,
            mode=mode,
            model=model,
            reasoning_effort=reasoning_effort,
            on_output=_on_output,
            on_process=on_process,
            extra_args=extra_args,
            env_overrides=env_overrides,
            resume_session_id=resume_session_id,
            include_codex_stderr=include_codex_stderr,
            **codex_options,
        )
    except Exception as e:
        after_snap = snapshot_worktree_status(worktree_path)
        raw_diffs = diff_worktree_snapshots(before_snap, after_snap)
        file_changes = [{"path": d["path"], "status": d["status"]} for d in raw_diffs]
        raw_stdout = "\n".join(stdout_lines)
        raw_stderr = "\n".join(stderr_lines)
        codex_parsed = None
        structured_events: list[dict[str, Any]] = []
        result_text = raw_stdout.strip()
        if executor_id == "codex":
            codex_parsed = cli_agents.parse_codex_output(raw_stdout, **codex_options)
            result_text = str(codex_parsed.get("text") or "").strip()
            structured_events = list(codex_parsed.get("events") or [])
        commands = _commands_from_events(structured_events)
        _emit_structured(structured_events, skip_file_change=bool(file_changes))
        if file_changes:
            _emit(
                "file_change",
                f"文件变更 × {len(file_changes)}",
                "\n".join(f"{item['status']} {item['path']}" for item in file_changes),
                {"count": len(file_changes), "changes": file_changes},
            )
        _emit_cli_log(raw_stderr, failure=True)
        if not any(event.get("kind") == "error" for event in events):
            _emit("error", "CLI 执行失败", _clip(str(e), _MAX_EVENT_DETAIL), {"fatal": True})
        metadata: dict[str, Any] = {}
        if isinstance(e, cli_agents.CliExecutionTimeout):
            metadata["timed_out"] = True
        if codex_parsed:
            if conflict_codex and codex_parsed.get("session_id"):
                metadata["external_session_id"] = codex_parsed["session_id"]
            metadata["structured"] = bool(codex_parsed.get("structured"))
            metadata["usage"] = codex_parsed.get("usage") or {}
        return HarnessResult(
            ok=False,
            text=result_text,
            events=events,
            tool_calls=tool_calls,
            commands=commands,
            file_changes=file_changes,
            status="failed",
            exit_code=-1,
            error=str(e),
            metadata=metadata,
        )

    after_snap = snapshot_worktree_status(worktree_path)
    raw_diffs = diff_worktree_snapshots(before_snap, after_snap)
    file_changes = [{"path": d["path"], "status": d["status"]} for d in raw_diffs]

    ok = bool(res.get("ok", True))
    exit_code = res.get("exit_code", 0)
    stdout_val = str(res.get("stdout") or "")
    raw_stdout = res.get("raw_stdout")
    if raw_stdout is None:
        raw_stdout = "\n".join(stdout_lines) if stdout_lines else stdout_val
    raw_stderr = res.get("stderr")
    if raw_stderr is None:
        raw_stderr = "\n".join(stderr_lines)
    structured_events = list(res.get("structured_events") or [])
    structured = bool(res.get("structured", bool(structured_events)))
    usage = res.get("usage") if isinstance(res.get("usage"), dict) else {}
    if executor_id == "codex" and not structured_events:
        parsed = cli_agents.parse_codex_output(str(raw_stdout or ""), **codex_options)
        structured_events = list(parsed.get("events") or [])
        structured = structured or bool(parsed.get("structured"))
        usage = usage or parsed.get("usage") or {}
        if structured:
            text = str(parsed.get("text") or "").strip()
        else:
            text = str(res.get("text") or stdout_val).strip()
    else:
        text = str(res.get("text") or stdout_val).strip()

    commands = _commands_from_events(structured_events)
    _emit_structured(structured_events, skip_file_change=bool(file_changes))
    if file_changes:
        _emit(
            "file_change",
            f"文件变更 × {len(file_changes)}",
            "\n".join(f"{item['status']} {item['path']}" for item in file_changes),
            {"count": len(file_changes), "changes": file_changes},
        )
    if include_codex_stderr or not structured or not ok:
        _emit_cli_log(str(raw_stderr), failure=not ok)
    if not ok and not any(event.get("kind") == "error" for event in events):
        error = str(res.get("error") or f"CLI 退出码 {exit_code}")
        _emit("error", "CLI 执行失败", _clip(error, _MAX_EVENT_DETAIL), {"fatal": True})

    metadata = {
        "structured": structured,
        "usage": usage,
    }
    if raw_stderr and (not structured or not ok):
        metadata["stderr_tail"] = _tail(raw_stderr, max_lines=20, max_chars=1200)
    external_session_id = str(res.get("external_session_id") or "")
    if not external_session_id and executor_id == "claude":
        for line in str(raw_stdout or "").splitlines():
            try:
                item = __import__("json").loads(line)
                if item.get("session_id"):
                    external_session_id = str(item["session_id"])
            except Exception:
                pass
    if external_session_id:
        metadata["external_session_id"] = external_session_id

    return HarnessResult(
        ok=ok,
        text=text,
        events=events,
        tool_calls=tool_calls,
        commands=commands,
        file_changes=file_changes,
        status="done" if ok else "failed",
        exit_code=exit_code,
        error=res.get("error", ""),
        metadata=metadata,
    )
