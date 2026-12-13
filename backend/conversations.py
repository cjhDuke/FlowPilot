"""Persistent conversation history endpoints."""

import json
from time import time_ns

from engine import Workflow
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict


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


class ConversationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    turns: list[Turn]
    project_id: str | None = None


def init(conn):
    """Create the conversation table using the caller's SQLite connection."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS conversation (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            updated INTEGER NOT NULL,
            project_id TEXT REFERENCES project(id) ON DELETE SET NULL,
            turns TEXT NOT NULL
        )"""
    )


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
            absent = {key for key in ("asset_id", "workflow") if getattr(turn, key) is None}
            turns.append(turn.model_dump(exclude=absent))
        title = turns[0]["prompt"] if turns else ""
        updated = time_ns() // 1_000_000
        with connect() as conn:
            try:
                conn.execute(
                    """INSERT INTO conversation(id,title,updated,project_id,turns)
                       VALUES(?,?,?,?,?)
                       ON CONFLICT(id) DO UPDATE SET title=excluded.title,
                         updated=excluded.updated,project_id=excluded.project_id,turns=excluded.turns""",
                    (conversation_id, title, updated, body.project_id,
                     json.dumps(turns, ensure_ascii=False, separators=(",", ":"))),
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
                "SELECT id,title,updated,project_id,turns FROM conversation WHERE id=?",
                (conversation_id,),
            ).fetchone()
            if row is None:
                raise HTTPException(404, "对话不存在")
            result = dict(row)
            result["turns"] = json.loads(result["turns"])
            return result

    app.include_router(router)
