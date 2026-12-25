"""Claude Code PreToolUse hook for FlowPilot child sessions."""
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import sqlite_runtime


def reserve(conn, task_id, call, cap, allow_commands):
    name = call["tool_name"]
    args = call.get("tool_input") or {}
    tool, action = {
        "Read": ("read_file", "正在读取"),
        "Grep": ("search_code", "正在搜索"),
        "Glob": ("list_files", "正在查找文件"),
        "Bash": ("run_command", "正在运行命令"),
        "PowerShell": ("run_command", "正在运行命令"),
    }.get(name, (name, "正在调用 " + name))
    target = Path(args.get("file_path") or args.get("path") or "").name
    title = (action + " " + target).strip()
    if name == "Read" and args.get("offset") and args.get("limit"):
        start = int(args["offset"])
        title += f" · 第 {start}–{start + int(args['limit']) - 1} 行"
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT agent_id, turn_message_id FROM wb_main_agent_task WHERE id=? AND status='running'",
            (task_id,),
        ).fetchone()
        if not row:
            return "任务已结束。"
        reason = ""
        if not allow_commands and tool == "run_command":
            reason = "本轮禁止运行命令。"
        if cap is not None:
            used = conn.execute(
                "SELECT count(*) FROM wb_main_agent_event WHERE agent_id=? AND task_id=? AND kind='tool_call'",
                (row[0], task_id),
            ).fetchone()[0]
            if used >= cap:
                reason = f"已达到 {cap} 次工具限制，请用现有信息回答。"
        payload = {"name": tool, "args": {"path": target}, "call_id": call.get("tool_use_id", "")}
        conn.execute("""
            INSERT INTO wb_main_agent_event
            (id,agent_id,turn_message_id,task_id,actor,kind,title,detail,data,created)
            VALUES(?,?,?,?,'sub_agent',?,?,?,?,?)
        """, (str(uuid4()), *row, task_id, "error" if reason else "tool_call",
              reason or title, name, json.dumps(payload), datetime.now(timezone.utc).isoformat()))
    return reason


if __name__ == "__main__":
    config = json.loads(os.environ["FLOWPILOT_CHILD_POLICY"])
    try:
        with sqlite_runtime.connect(
            config["database"],
            operation="子 Agent 工具调用校验",
        ) as db:
            reason = reserve(db, config["task"], json.load(sys.stdin), config["cap"], config["commands"])
    except (sqlite3.Error, KeyError, ValueError) as exc:
        print(f"FlowPilot 工具校验失败: {exc}", file=sys.stderr)
        sys.exit(2)
    if reason:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                         "permissionDecision": "deny", "permissionDecisionReason": reason}}))
