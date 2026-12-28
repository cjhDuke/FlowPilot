"""Desktop-shell control endpoints for graceful, bounded window shutdown."""

from __future__ import annotations

import os
import secrets
import sqlite3
import threading
import time

from fastapi import HTTPException, Request


def _table_exists(conn, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    ).fetchone() is not None


def _columns(conn, name: str) -> set[str]:
    try:
        return {row["name"] for row in conn.execute(f"PRAGMA table_info({name})")}
    except sqlite3.Error:
        return set()


def active_tasks(connect, app=None) -> list[dict]:
    """Describe tasks that are actually queued or running in this backend."""
    tasks: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def append(kind: str, item_id: str, status: str, title: str = "") -> None:
        key = (str(kind), str(item_id))
        if key in seen:
            return
        seen.add(key)
        tasks.append({
            "kind": str(kind),
            "item_id": str(item_id),
            "status": str(status or ""),
            "title": str(title or item_id),
        })

    with connect("读取桌面关闭前的运行中任务") as conn:
        def query(sql: str, params=()):
            try:
                return conn.execute(sql, params).fetchall()
            except sqlite3.Error:
                return []

        if _table_exists(conn, "wb_queue"):
            for row in query(
                """
                SELECT id, kind, item_id, status, summary
                FROM wb_queue
                WHERE status IN ('queued', 'running', 'cancelling')
                ORDER BY created ASC
                """
            ):
                append(
                    row["kind"],
                    row["item_id"],
                    row["status"],
                    row["summary"] or row["item_id"],
                )
        if _table_exists(conn, "wb_main_agent"):
            for row in query(
                """
                SELECT id, status, requirement_title
                FROM wb_main_agent
                WHERE status IN ('queued', 'running')
                """
            ):
                append(
                    "main_agent",
                    row["id"],
                    row["status"],
                    row["requirement_title"] or row["id"],
                )
        if _table_exists(conn, "wb_conflict_session"):
            for row in query(
                """
                SELECT id, status FROM wb_conflict_session
                WHERE status IN ('queued', 'running', 'cancelling')
                """
            ):
                append("conflict_agent", row["id"], row["status"], row["id"])
        if _table_exists(conn, "wb_attempt"):
            for row in query(
                "SELECT id, task, status FROM wb_attempt WHERE status='running'"
            ):
                append(
                    "workbench_attempt",
                    row["id"],
                    row["status"],
                    row["task"] or row["id"],
                )
        if _table_exists(conn, "wb_check_run"):
            for row in query(
                "SELECT id, task, repo FROM wb_check_run WHERE status='running'"
            ):
                append("check_run", row["id"], "running", row["task"] or row["repo"])
        if _table_exists(conn, "run"):
            run_columns = _columns(conn, "run")
            if {"id", "status"} <= run_columns:
                for row in query("SELECT id, status FROM run WHERE status='RUNNING'"):
                    append("run", row["id"], "running", row["id"])
        if _table_exists(conn, "wb_change"):
            for row in query(
                """
                SELECT id, status FROM wb_change
                WHERE status IN ('running', 'cancelling', 'delivering', 'discarding')
                """
            ):
                append("change", row["id"], row["status"], row["id"])
        if _table_exists(conn, "wb_workflow_run"):
            for row in query(
                "SELECT id, goal FROM wb_workflow_run WHERE status='running'"
            ):
                append("workflow_run", row["id"], "running", row["goal"] or row["id"])

    return tasks


def register(app, connect, database, token: str) -> None:
    if not token:
        return

    def authorize(request: Request) -> None:
        supplied = request.headers.get("x-flowpilot-control", "")
        if not secrets.compare_digest(supplied.encode(), str(token).encode()):
            raise HTTPException(403, "桌面控制令牌无效。")

    @app.get("/api/desktop/status")
    def desktop_status(request: Request):
        authorize(request)
        tasks = active_tasks(connect, app)
        return {
            "ok": True,
            "pid": os.getpid(),
            "database": str(database),
            "active_count": len(tasks),
            "active_tasks": tasks,
            "shutting_down": bool(getattr(app.state, "shutting_down", False)),
        }

    @app.post("/api/desktop/shutdown")
    def desktop_shutdown(request: Request):
        authorize(request)
        callback = getattr(app.state, "request_desktop_shutdown", None)
        if callback is None:
            raise HTTPException(503, "当前后端不支持桌面关闭控制。")
        app.state.shutting_down = True

        def trigger():
            time.sleep(0.1)
            try:
                callback()
            except Exception:
                pass

        threading.Thread(
            target=trigger,
            name="flowpilot-desktop-shutdown",
            daemon=True,
        ).start()
        return {"ok": True}
