"""Collaboration hub backend: real-time worktree diff, inline comments & dispatch, decision gates, and agent message board."""
from datetime import datetime, timezone
import json
import os
import subprocess
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

import pty_manager

SCHEMA = """
CREATE TABLE IF NOT EXISTS wb_diff_comment(
    id TEXT PRIMARY KEY,
    workstream_id TEXT,
    plan_id TEXT,
    file_path TEXT,
    line_num INTEGER,
    side TEXT,
    content TEXT,
    status TEXT DEFAULT 'open',
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS wb_decision_gate(
    id TEXT PRIMARY KEY,
    plan_id TEXT,
    workstream_id TEXT,
    title TEXT,
    reason TEXT,
    severity TEXT,
    options TEXT,
    status TEXT DEFAULT 'pending',
    resolution TEXT,
    note TEXT,
    resolved_at TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS wb_agent_message(
    id TEXT PRIMARY KEY,
    plan_id TEXT,
    sender TEXT,
    recipient TEXT,
    msg_type TEXT,
    content TEXT,
    read INTEGER DEFAULT 0,
    created_at TEXT
);
"""


def init_tables(conn):
    conn.executescript(SCHEMA)


def now():
    return datetime.now(timezone.utc).isoformat()


# Pydantic models
class CommentCreate(BaseModel, extra="forbid"):
    plan_id: str
    file_path: str
    line_num: int
    side: str = "new"
    content: str = Field(min_length=1, max_length=2000)


class CommentDispatch(BaseModel, extra="forbid"):
    comment_ids: list[str] | None = None
    extra_instruction: str = ""


class GateCreate(BaseModel, extra="forbid"):
    workstream_id: str = ""
    title: str = Field(min_length=1, max_length=255)
    reason: str = ""
    severity: Literal["info", "warning", "critical"] = "warning"
    options: list[str] = Field(default_factory=lambda: ["approve", "reject", "takeover"])


class GateResolve(BaseModel, extra="forbid"):
    action: Literal["approve", "reject", "takeover"]
    note: str = ""
    inject_pty: bool = True


class MessageCreate(BaseModel, extra="forbid"):
    sender: str = "user"
    recipient: str = "@all"
    msg_type: str = "info"
    content: str = Field(min_length=1, max_length=5000)
    inject_pty: bool = False


def get_unread_context_for_workstream(conn, plan_id: str, ws_key: str) -> str:
    ws_tag = f"@ws:{ws_key}"
    rows = conn.execute(
        """SELECT sender, recipient, msg_type, content, created_at FROM wb_agent_message
           WHERE plan_id=? AND read=0 AND (recipient=? OR recipient=? OR recipient='@all')
           ORDER BY created_at ASC""",
        (plan_id, ws_key, ws_tag)
    ).fetchall()
    if not rows:
        return ""
    
    # Mark as read
    conn.execute(
        """UPDATE wb_agent_message SET read=1
           WHERE plan_id=? AND read=0 AND (recipient=? OR recipient=? OR recipient='@all')""",
        (plan_id, ws_key, ws_tag)
    )
    conn.commit()

    lines = ["[未读协作消息同步]"]
    for r in rows:
        lines.append(f"- [{r['sender']} -> {r['recipient']}] ({r['msg_type']}): {r['content']}")
    return "\n".join(lines)


def register_routes(router, connect):
    @router.get("/collab/workstreams/{ws_id}/diff")
    def get_workstream_diff(ws_id: str):
        with connect() as conn:
            ws = conn.execute("SELECT * FROM wb_workstream WHERE id=?", (ws_id,)).fetchone()
            if not ws:
                raise HTTPException(404, "工作流分支不存在")
            worktree_path = ws["worktree_path"]
            plan_id = ws["plan_id"]
            
        if not worktree_path or not os.path.exists(worktree_path):
            return {"files": [], "comments": []}

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            # git status --porcelain
            status_res = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=worktree_path,
                capture_output=True,
                text=True,
                encoding="utf-8",
                stdin=subprocess.DEVNULL,
                creationflags=creationflags
            )
            status_map = {}
            for line in status_res.stdout.splitlines():
                if len(line) > 3:
                    st = line[:2].strip()
                    fpath = line[3:].strip().strip('"')
                    status_map[fpath] = st

            # git diff HEAD
            diff_res = subprocess.run(
                ["git", "diff", "HEAD"],
                cwd=worktree_path,
                capture_output=True,
                text=True,
                encoding="utf-8",
                stdin=subprocess.DEVNULL,
                creationflags=creationflags
            )
            raw_diff = diff_res.stdout
        except Exception:
            raw_diff = ""
            status_map = {}

        # Parse unified diff into structured files / hunks
        files_dict = {}
        current_file = None
        current_hunk = None

        for line in raw_diff.splitlines():
            if line.startswith("diff --git"):
                parts = line.split(" b/")
                if len(parts) == 2:
                    fpath = parts[1]
                else:
                    fpath = "unknown"
                current_file = {
                    "path": fpath,
                    "status": status_map.get(fpath, "modified"),
                    "additions": 0,
                    "deletions": 0,
                    "hunks": []
                }
                files_dict[fpath] = current_file
                current_hunk = None
            elif line.startswith("@@") and current_file is not None:
                current_hunk = {
                    "header": line,
                    "lines": []
                }
                current_file["hunks"].append(current_hunk)
            elif current_hunk is not None:
                if line.startswith("+") and not line.startswith("+++"):
                    current_hunk["lines"].append({"type": "add", "text": line[1:]})
                    current_file["additions"] += 1
                elif line.startswith("-") and not line.startswith("---"):
                    current_hunk["lines"].append({"type": "delete", "text": line[1:]})
                    current_file["deletions"] += 1
                elif line.startswith(" "):
                    current_hunk["lines"].append({"type": "context", "text": line[1:]})

        # Also check untracked files <= 200KB
        for fpath, st in status_map.items():
            if st in ("??", "A") and fpath not in files_dict:
                full_path = os.path.join(worktree_path, fpath)
                if os.path.exists(full_path) and os.path.isfile(full_path):
                    try:
                        if os.path.getsize(full_path) <= 200 * 1024:
                            with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                                content = f.read()
                            lines = [{"type": "add", "text": l} for l in content.splitlines()]
                            files_dict[fpath] = {
                                "path": fpath,
                                "status": st,
                                "additions": len(lines),
                                "deletions": 0,
                                "hunks": [{"header": f"@@ -0,0 +1,{len(lines)} @@", "lines": lines}]
                            }
                    except Exception:
                        pass

        with connect() as conn:
            comments = [dict(r) for r in conn.execute("SELECT * FROM wb_diff_comment WHERE workstream_id=?", (ws_id,)).fetchall()]

        return {
            "files": list(files_dict.values()),
            "comments": comments
        }

    @router.get("/collab/workstreams/{ws_id}/comments")
    def get_comments(ws_id: str):
        with connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM wb_diff_comment WHERE workstream_id=?", (ws_id,)).fetchall()]

    @router.post("/collab/workstreams/{ws_id}/comments", status_code=201)
    def create_comment(ws_id: str, payload: CommentCreate):
        comment_id = uuid4().hex
        created_at = now()
        with connect() as conn:
            ws = conn.execute("SELECT plan_id FROM wb_workstream WHERE id=?", (ws_id,)).fetchone()
            if not ws:
                raise HTTPException(404, "工作流分支不存在")
            conn.execute(
                """INSERT INTO wb_diff_comment(id, workstream_id, plan_id, file_path, line_num, side, content, status, created_at)
                   VALUES(?,?,?,?,?,?,?,'open',?)""",
                (comment_id, ws_id, payload.plan_id, payload.file_path, payload.line_num, payload.side, payload.content, created_at)
            )
            conn.commit()
        return {"id": comment_id, "status": "created"}

    @router.delete("/collab/workstreams/{ws_id}/comments/{comment_id}")
    def delete_comment(ws_id: str, comment_id: str):
        with connect() as conn:
            res = conn.execute("DELETE FROM wb_diff_comment WHERE id=? AND workstream_id=?", (comment_id, ws_id))
            conn.commit()
            if res.rowcount == 0:
                raise HTTPException(404, "批注不存在")
        return {"status": "ok"}

    @router.post("/collab/workstreams/{ws_id}/comments/dispatch")
    def dispatch_comments(ws_id: str, payload: CommentDispatch):
        with connect() as conn:
            if payload.comment_ids:
                placeholders = ",".join(["?"] * len(payload.comment_ids))
                rows = conn.execute(
                    f"SELECT * FROM wb_diff_comment WHERE workstream_id=? AND status='open' AND id IN ({placeholders})",
                    [ws_id] + payload.comment_ids
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM wb_diff_comment WHERE workstream_id=? AND status='open'",
                    (ws_id,)
                ).fetchall()

            if not rows:
                raise HTTPException(422, "没有找到待派发的开放批注")

            plan_id = rows[0]["plan_id"]
            instruction_lines = ["请根据以下代码批注进行修复："]
            comment_ids = []
            for r in rows:
                comment_ids.append(r["id"])
                instruction_lines.append(f"- 文件 `{r['file_path']}` 第 {r['line_num']} 行: {r['content']}")
            if payload.extra_instruction:
                instruction_lines.append(f"附加说明：{payload.extra_instruction}")

            instruction_text = "\n".join(instruction_lines)

            # Write to agent message board
            msg_id = uuid4().hex
            conn.execute(
                """INSERT INTO wb_agent_message(id, plan_id, sender, recipient, msg_type, content, read, created_at)
                   VALUES(?,?,?,?,?,?,0,?)""",
                (msg_id, plan_id, "user", ws_id, "review_feedback", instruction_text, now())
            )

            # Update comment status to sent
            placeholders = ",".join(["?"] * len(comment_ids))
            conn.execute(f"UPDATE wb_diff_comment SET status='sent' WHERE id IN ({placeholders})", comment_ids)
            conn.commit()

        # Try writing to pty if active
        dispatched_via = "inbox"
        pty_session = pty_manager.pty_manager.get_session(ws_id)
        if pty_session and pty_session.alive:
            pty_session.write(instruction_text + "\n")
            dispatched_via = "pty"

        return {
            "dispatched_via": dispatched_via,
            "instruction": instruction_text,
            "comment_count": len(comment_ids)
        }

    # Decision Gates
    @router.get("/collab/plans/{plan_id}/gates")
    def list_gates(plan_id: str, status: str | None = None):
        with connect() as conn:
            if status:
                rows = conn.execute("SELECT * FROM wb_decision_gate WHERE plan_id=? AND status=?", (plan_id, status)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM wb_decision_gate WHERE plan_id=?", (plan_id,)).fetchall()
            gates = []
            for r in rows:
                d = dict(r)
                d["options"] = json.loads(d["options"])
                gates.append(d)
            return gates

    @router.post("/collab/plans/{plan_id}/gates", status_code=201)
    def create_gate(plan_id: str, payload: GateCreate):
        gate_id = uuid4().hex
        created_at = now()
        with connect() as conn:
            conn.execute(
                """INSERT INTO wb_decision_gate(id, plan_id, workstream_id, title, reason, severity, options, status, created_at)
                   VALUES(?,?,?,?,?,?,?,'pending',?)""",
                (gate_id, plan_id, payload.workstream_id, payload.title, payload.reason, payload.severity, json.dumps(payload.options), created_at)
            )
            conn.commit()
        return {"id": gate_id, "status": "pending"}

    @router.post("/collab/gates/{gate_id}/resolve")
    def resolve_gate(gate_id: str, payload: GateResolve):
        resolved_at = now()
        with connect() as conn:
            gate = conn.execute("SELECT * FROM wb_decision_gate WHERE id=?", (gate_id,)).fetchone()
            if not gate:
                raise HTTPException(404, "门禁不存在")
            if gate["status"] != "pending":
                raise HTTPException(409, "门禁已处理")

            conn.execute(
                """UPDATE wb_decision_gate SET status='resolved', resolution=?, note=?, resolved_at=? WHERE id=?""",
                (payload.action, payload.note, resolved_at, gate_id)
            )

            # Write to wb_agent_message
            plan_id = gate["plan_id"]
            ws_id = gate["workstream_id"]
            msg_content = f"人工决策门禁 [{gate['title']}] 已解析: 动作={payload.action}, 备注={payload.note}"
            conn.execute(
                """INSERT INTO wb_agent_message(id, plan_id, sender, recipient, msg_type, content, read, created_at)
                   VALUES(?,?,?,?,?,?,0,?)""",
                (uuid4().hex, plan_id, "user", ws_id if ws_id else "@all", "decision", msg_content, resolved_at)
            )
            conn.commit()

        # If reject and note and inject_pty, write to pty
        if payload.action == "reject" and payload.note and payload.inject_pty and ws_id:
            pty_session = pty_manager.pty_manager.get_session(ws_id)
            if pty_session and pty_session.alive:
                pty_session.write(f"决策拒绝反馈: {payload.note}\n")

        takeover_ws_id = ws_id if payload.action == "takeover" else None
        return {
            "status": "resolved",
            "action": payload.action,
            "takeover_ws_id": takeover_ws_id
        }

    # Agent Messages
    @router.get("/collab/plans/{plan_id}/messages")
    def list_messages(plan_id: str, since_id: str | None = None, recipient: str | None = None):
        with connect() as conn:
            query = "SELECT * FROM wb_agent_message WHERE plan_id=?"
            params = [plan_id]
            if recipient:
                query += " AND (recipient=? OR recipient='@all')"
                params.append(recipient)
            query += " ORDER BY created_at ASC"
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    @router.post("/collab/plans/{plan_id}/messages", status_code=201)
    def post_message(plan_id: str, payload: MessageCreate):
        msg_id = uuid4().hex
        created_at = now()
        with connect() as conn:
            conn.execute(
                """INSERT INTO wb_agent_message(id, plan_id, sender, recipient, msg_type, content, read, created_at)
                   VALUES(?,?,?,?,?,?,0,?)""",
                (msg_id, plan_id, payload.sender, payload.recipient, payload.msg_type, payload.content, created_at)
            )
            conn.commit()

        if payload.inject_pty and payload.recipient != "@all":
            target_ws_id = payload.recipient
            if target_ws_id.startswith("@ws:"):
                ws_key = target_ws_id[4:]
                with connect() as conn:
                    row = conn.execute(
                        "SELECT id FROM wb_workstream WHERE plan_id=? AND ws_key=?",
                        (plan_id, ws_key)
                    ).fetchone()
                    if row:
                        target_ws_id = row["id"]
            pty_session = pty_manager.pty_manager.get_session(target_ws_id)
            if pty_session and pty_session.alive:
                pty_session.write(f"[{payload.sender}] {payload.content}\n")
        elif payload.inject_pty and payload.recipient == "@all":
            for session in pty_manager.pty_manager.list_sessions():
                s = pty_manager.pty_manager.get_session(session["workstream_id"])
                if s and s.alive:
                    s.write(f"[{payload.sender}] {payload.content}\n")

        return {"id": msg_id, "status": "sent"}
