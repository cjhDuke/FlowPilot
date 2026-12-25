"""Pending inputs for requirement-bound main agents."""

import json


SCHEMA = """
CREATE TABLE IF NOT EXISTS wb_main_agent_followup(
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES wb_main_agent(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    metadata TEXT NOT NULL DEFAULT '{}',
    created TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_main_agent_followup_agent
    ON wb_main_agent_followup(agent_id);
"""


def pending_messages(conn, agent_id: str) -> list[dict]:
    items = []
    rows = conn.execute(
        "SELECT id, content, created, metadata FROM wb_main_agent_followup "
        "WHERE agent_id=? ORDER BY rowid",
        (agent_id,),
    )
    for row in rows:
        item = {"id": row["id"], "content": row["content"], "created": row["created"]}
        try:
            metadata = json.loads(row["metadata"] or "{}")
        except (TypeError, json.JSONDecodeError):
            metadata = {}
        if isinstance(metadata, dict) and metadata.get("delivery") == "queue":
            item["delivery"] = "queue"
        items.append(item)
    return items


def next_pending(conn, agent_id: str) -> dict | None:
    rows = conn.execute(
        "SELECT * FROM wb_main_agent_followup WHERE agent_id=? ORDER BY rowid",
        (agent_id,),
    )
    for row in rows:
        try:
            metadata = json.loads(row["metadata"] or "{}")
        except (TypeError, json.JSONDecodeError):
            metadata = {}
        if isinstance(metadata, dict) and metadata.get("delivery") == "queue":
            continue
        return dict(row)
    return None


def complete_steer(
    conn,
    agent_id: str,
    followup_id: str,
    metadata: dict | None = None,
) -> str | None:
    row = conn.execute(
        "SELECT * FROM wb_main_agent_followup WHERE id=? AND agent_id=?",
        (followup_id, agent_id),
    ).fetchone()
    if row is None:
        return None
    merged = {}
    try:
        merged.update(json.loads(row["metadata"] or "{}"))
    except (TypeError, json.JSONDecodeError):
        pass
    merged.update(metadata or {})
    conn.execute(
        "INSERT INTO wb_main_agent_message(id, agent_id, role, content, created, metadata) "
        "VALUES(?,?,'user',?,?,?)",
        (
            row["id"],
            agent_id,
            row["content"],
            row["created"],
            json.dumps(merged, ensure_ascii=False, default=str),
        ),
    )
    conn.execute(
        "DELETE FROM wb_main_agent_followup WHERE id=? AND agent_id=?",
        (followup_id, agent_id),
    )
    return row["id"]


def take_next(conn, agent_id: str) -> str | None:
    row = conn.execute(
        "SELECT * FROM wb_main_agent_followup WHERE agent_id=? ORDER BY rowid LIMIT 1",
        (agent_id,),
    ).fetchone()
    if row is None:
        return None
    conn.execute(
        "INSERT INTO wb_main_agent_message(id, agent_id, role, content, created, metadata) VALUES(?,?,'user',?,?,?)",
        (row["id"], agent_id, row["content"], row["created"], row["metadata"]),
    )
    conn.execute("DELETE FROM wb_main_agent_followup WHERE id=?", (row["id"],))
    return row["id"]


def cancel_queued(conn, agent_id: str, followup_id: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM wb_main_agent_followup WHERE id=? AND agent_id=?",
        (followup_id, agent_id),
    ).fetchone()
    if row is None:
        return None
    try:
        metadata = json.loads(row["metadata"] or "{}")
    except (TypeError, json.JSONDecodeError):
        metadata = {}
    if not isinstance(metadata, dict) or metadata.get("delivery") != "queue":
        raise ValueError("只有排队等待执行的消息可以撤销。")
    deleted = conn.execute(
        "DELETE FROM wb_main_agent_followup WHERE id=? AND agent_id=?",
        (followup_id, agent_id),
    )
    if deleted.rowcount != 1:
        return None
    return {
        "id": row["id"],
        "content": row["content"],
        "created": row["created"],
    }


def cancel_pending(conn, agent_id: str) -> None:
    conn.execute(
        """
        INSERT INTO wb_main_agent_message(id, agent_id, role, content, metadata, created)
        SELECT id, agent_id, 'system', content, '{"event":"followup_cancelled"}', created
        FROM wb_main_agent_followup WHERE agent_id=? ORDER BY rowid
        """,
        (agent_id,),
    )
    conn.execute("DELETE FROM wb_main_agent_followup WHERE agent_id=?", (agent_id,))
