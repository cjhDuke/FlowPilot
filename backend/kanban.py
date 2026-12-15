"""Local requirement board for collaborative development."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

Status = Literal["backlog", "doing", "review", "done"]
Priority = Literal["high", "medium", "low"]
Tag = Annotated[str, Field(min_length=1, max_length=30)]


class CardCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    detail: str = Field(default="", max_length=5000)
    status: Status = "backlog"
    priority: Priority = "medium"
    assignee: str = Field(default="", max_length=80)
    tags: list[Tag] = Field(default_factory=list, max_length=10)


class CardPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    detail: str | None = Field(default=None, max_length=5000)
    status: Status | None = None
    priority: Priority | None = None
    assignee: str | None = Field(default=None, max_length=80)
    tags: list[Tag] | None = Field(default=None, max_length=10)
    position: float | None = None


def init(conn):
    conn.execute(
        """CREATE TABLE IF NOT EXISTS requirement (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL CHECK(status IN ('backlog','doing','review','done')),
            priority TEXT NOT NULL CHECK(priority IN ('high','medium','low')),
            assignee TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '[]',
            position REAL NOT NULL DEFAULT 0,
            created TEXT NOT NULL,
            updated TEXT NOT NULL
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS requirement_status_position ON requirement(status,position)")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _row(row):
    item = dict(row)
    try:
        item["tags"] = json.loads(item["tags"])
    except (TypeError, ValueError):
        item["tags"] = []
    return item


def _next_position(conn, status):
    value = conn.execute("SELECT COALESCE(MAX(position),0) FROM requirement WHERE status=?", (status,)).fetchone()[0]
    return float(value) + 1000


def _renumber(conn, status):
    rows = conn.execute(
        "SELECT id FROM requirement WHERE status=? ORDER BY position,created,id", (status,)
    ).fetchall()
    for index, row in enumerate(rows, 1):
        conn.execute("UPDATE requirement SET position=? WHERE id=?", (index * 1000.0, row["id"]))


def register(app, connect):
    router = APIRouter(prefix="/api/kanban")

    @router.get("")
    def list_cards():
        with connect() as conn:
            rows = conn.execute(
                "SELECT * FROM requirement ORDER BY position,created,id"
            ).fetchall()
            return [_row(row) for row in rows]

    @router.post("", status_code=201)
    def create_card(body: CardCreate):
        now = _now()
        tag_list = list(dict.fromkeys(tag.strip() for tag in body.tags if tag.strip()))
        with connect() as conn:
            item_id = uuid4().hex
            position = _next_position(conn, body.status)
            conn.execute(
                """INSERT INTO requirement
                   (id,title,detail,status,priority,assignee,tags,position,created,updated)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (item_id, body.title.strip(), body.detail.strip(), body.status, body.priority,
                 body.assignee.strip(), json.dumps(tag_list, ensure_ascii=False), position, now, now),
            )
            _renumber(conn, body.status)
            return _row(conn.execute("SELECT * FROM requirement WHERE id=?", (item_id,)).fetchone())

    @router.patch("/{item_id}")
    def update_card(item_id: str, body: CardPatch):
        with connect() as conn:
            row = conn.execute("SELECT * FROM requirement WHERE id=?", (item_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "需求不存在")
            current = _row(row)
            status = body.status or current["status"]
            if body.status and body.status != current["status"] and body.position is None:
                position = _next_position(conn, status)
            elif body.position is not None:
                position = float(body.position)
            else:
                position = current["position"]
            tags = current["tags"] if body.tags is None else list(
                dict.fromkeys(tag.strip() for tag in body.tags if tag.strip())
            )
            conn.execute(
                """UPDATE requirement SET title=?,detail=?,status=?,priority=?,assignee=?,
                   tags=?,position=?,updated=? WHERE id=?""",
                (body.title.strip() if body.title is not None else current["title"],
                 body.detail.strip() if body.detail is not None else current["detail"],
                 status,
                 body.priority or current["priority"],
                 body.assignee.strip() if body.assignee is not None else current["assignee"],
                 json.dumps(tags, ensure_ascii=False), position, _now(), item_id),
            )
            _renumber(conn, current["status"])
            if status != current["status"]:
                _renumber(conn, status)
            return _row(conn.execute("SELECT * FROM requirement WHERE id=?", (item_id,)).fetchone())

    @router.delete("/{item_id}", status_code=204)
    def delete_card(item_id: str):
        with connect() as conn:
            row = conn.execute("SELECT status FROM requirement WHERE id=?", (item_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "需求不存在")
            conn.execute("DELETE FROM requirement WHERE id=?", (item_id,))
            _renumber(conn, row["status"])
        return Response(status_code=204)

    app.include_router(router)
