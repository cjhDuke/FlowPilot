"""Persistent conversation history endpoints."""

import json
from time import time_ns

from engine import Workflow
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str
    answer: str
    model: str | None = None
    scope: str | None = None
    file: str | None = None
    error: str | None = None
    complete: bool | None = None
    workflow: Workflow | None = None
    asset_id: str | None = None
    usage: dict | None = None


class ConversationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    turns: list[Turn]
    project_id: str | None = None
    summary: str = Field(default="", max_length=8000)
    summary_count: int = Field(default=0, ge=0)


def init(conn):
    """Create the conversation table using the caller's SQLite connection."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS conversation (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            updated INTEGER NOT NULL,
            project_id TEXT REFERENCES project(id) ON DELETE SET NULL,
            turns TEXT NOT NULL,
            summary TEXT NOT NULL DEFAULT '',
            summary_count INTEGER NOT NULL DEFAULT 0
        )"""
    )
    existing = {row[1] for row in conn.execute("PRAGMA table_info(conversation)").fetchall()}
    if "summary" not in existing:
        conn.execute("ALTER TABLE conversation ADD COLUMN summary TEXT NOT NULL DEFAULT ''")
    if "summary_count" not in existing:
        conn.execute("ALTER TABLE conversation ADD COLUMN summary_count INTEGER NOT NULL DEFAULT 0")


def register(app, connect):
    """Register conversation endpoints; connect is a DB context manager."""
    router = APIRouter(prefix="/api/conversations")

    @router.get("")
    def list_conversations():
        with connect() as conn:
            rows = conn.execute(
                "SELECT id,title,updated,project_id FROM conversation ORDER BY updated DESC,id DESC"
            ).fetchall()
            return [dict(row) for row in rows]

    @router.put("/{conversation_id}", status_code=204)
    def save_conversation(conversation_id: str, body: ConversationUpdate):
        turns = []
        for turn in body.turns:
            absent = {key for key in ("asset_id", "workflow", "usage") if getattr(turn, key) is None}
            turns.append(turn.model_dump(exclude=absent))
        title = turns[0]["prompt"] if turns else ""
        updated = time_ns() // 1_000_000
        with connect() as conn:
            try:
                conn.execute(
                    """INSERT INTO conversation(id,title,updated,project_id,turns,summary,summary_count)
                       VALUES(?,?,?,?,?,?,?)
                       ON CONFLICT(id) DO UPDATE SET title=excluded.title,
                         updated=excluded.updated,project_id=excluded.project_id,turns=excluded.turns,
                         summary=excluded.summary,summary_count=excluded.summary_count""",
                    (conversation_id, title, updated, body.project_id,
                     json.dumps(turns, ensure_ascii=False, separators=(",", ":")),
                     body.summary, body.summary_count),
                )
            except Exception as error:
                # Preserve normal database failures while returning a clear 404 for
                # a supplied project that is no longer present.
                if body.project_id is not None and "FOREIGN KEY constraint failed" in str(error):
                    raise HTTPException(422, "项目不存在") from error
                raise
        return Response(status_code=204)

    @router.get("/{conversation_id}")
    def get_conversation(conversation_id: str):
        with connect() as conn:
            row = conn.execute(
                "SELECT id,title,updated,project_id,turns,summary,summary_count FROM conversation WHERE id=?",
                (conversation_id,),
            ).fetchone()
            if row is None:
                raise HTTPException(404, "对话不存在")
            result = dict(row)
            result["turns"] = json.loads(result["turns"])
            return result

    app.include_router(router)
