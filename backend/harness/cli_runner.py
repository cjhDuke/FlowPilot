from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable

import cli_agents
from harness.sandbox import diff_worktree_snapshots, snapshot_worktree_status
from harness.types import HarnessEvent, HarnessResult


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

    if executor_id == "flowpilot-deepseek" and conn is not None:
        env_overrides = {**(env_overrides or {}),
                         "FP_DS_DB": conn.execute("PRAGMA database_list").fetchone()[2],
                         "FP_DS_AGENT": agent_id, "FP_DS_TASK": task_id, "FP_DS_TURN": turn_message_id,
                         "FP_DS_ACTOR": actor}

    before_snap = snapshot_worktree_status(worktree_path)

    output_lines: list[str] = []

    def _on_output(stream_name: str, line: str):
        output_lines.append(line)
        # Parse line for events / commands / errors
        s_low = line.lower()
        if "error:" in s_low or "exception" in s_low or "failed" in s_low:
            _emit("error", f"CLI 错误 ({stream_name})", detail=line[:200], data={"stream": stream_name, "raw_line": line})
        elif stream_name == "stderr":
            _emit("progress", "CLI stderr", detail=line[:200], data={"stream": stream_name, "raw_line": line})
        else:
            # Check for tool/command prefix
            if "running command" in s_low or "executing" in s_low:
                _emit("command", "CLI 命令执行", detail=line[:200], data={"stream": stream_name, "raw_line": line})
                commands.append({"command": line, "exit_code": 0})
            else:
                _emit("progress", "CLI 输出", detail=line[:200], data={"stream": stream_name, "raw_line": line})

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
        )
    except Exception as e:
        after_snap = snapshot_worktree_status(worktree_path)
        raw_diffs = diff_worktree_snapshots(before_snap, after_snap)
        file_changes = [{"path": d["path"], "status": d["status"]} for d in raw_diffs]
        return HarnessResult(
            ok=False,
            text="\n".join(output_lines),
            events=events,
            tool_calls=tool_calls,
            commands=commands,
            file_changes=file_changes,
            status="failed",
            exit_code=-1,
            error=str(e),
            metadata={"timed_out": True} if isinstance(e, cli_agents.CliExecutionTimeout) else {},
        )

    after_snap = snapshot_worktree_status(worktree_path)
    raw_diffs = diff_worktree_snapshots(before_snap, after_snap)
    file_changes = [{"path": d["path"], "status": d["status"]} for d in raw_diffs]

    for fc in file_changes:
        _emit("file_change", f"文件变更: {fc['path']}", detail=f"状态: {fc['status']}", data=fc)

    ok = bool(res.get("ok", True))
    exit_code = res.get("exit_code", 0)
    stdout_val = str(res.get("stdout") or "").strip()
    text = stdout_val if stdout_val else "\n".join(output_lines).strip()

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
    )
