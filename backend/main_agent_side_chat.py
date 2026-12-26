"""Persistent read-only side chats that fork the main-agent context at creation."""
import asyncio
import json
import os
from threading import Event, Lock, Thread
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, StringConstraints
from starlette.concurrency import run_in_threadpool

import harness
import key_store
import main_agents


class SideChatRequest(BaseModel, extra="forbid"):
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]


SIDE_CHAT_RULES = (
    "你是 FlowPilot 的主 Agent，当前处于由主对话分支出的独立只读侧边聊天。"
    "可以只读查看当前 Worktree 中的文件来核实事实，但不得修改文件、执行写命令、"
    "修改 Git 状态、派发子任务或更新工作记忆。"
    "侧边聊天的消息和结论不会回写主对话，也不要声称已经修改文件或影响主对话。"
    "虽然冻结的主对话上下文可能记录了主会话的执行模式，本侧边聊天始终只读。"
)

SIDE_CHAT_TIMEOUT_ENV = "FLOWPILOT_SIDE_CHAT_TIMEOUT"
DEFAULT_SIDE_CHAT_TIMEOUT = 300
_LOCKS_GUARD = Lock()
_AGENT_LOCKS: dict[str, Lock] = {}
_ACTIVE_CANCELS: dict[str, set[Event]] = {}


def _agent_lock(agent_id: str) -> Lock:
    with _LOCKS_GUARD:
        return _AGENT_LOCKS.setdefault(agent_id, Lock())


def _register_cancel(agent_id: str, cancelled: Event) -> None:
    with _LOCKS_GUARD:
        _ACTIVE_CANCELS.setdefault(agent_id, set()).add(cancelled)


def _unregister_cancel(agent_id: str, cancelled: Event) -> None:
    with _LOCKS_GUARD:
        active = _ACTIVE_CANCELS.get(agent_id)
        if active is None:
            return
        active.discard(cancelled)
        if not active:
            _ACTIVE_CANCELS.pop(agent_id, None)


def _cancel_active_requests(agent_id: str) -> None:
    with _LOCKS_GUARD:
        active = list(_ACTIVE_CANCELS.get(agent_id, ()))
    for cancelled in active:
        cancelled.set()


def _load_context(conn, agent: dict) -> dict:
    row = conn.execute(
        "SELECT context_json FROM wb_main_agent_side_chat WHERE agent_id=?",
        (agent["id"],),
    ).fetchone()
    if row:
        try:
            context = json.loads(str(row["context_json"] or "{}"))
        except (TypeError, json.JSONDecodeError):
            context = {}
        if isinstance(context, dict):
            return context
    return {
        "context_text": main_agents._context_text(agent, conn, delegation_enabled=False),
        "dialogue": main_agents._recent_dialogue(
            main_agents._messages(conn, agent["id"]),
            max_tokens=16000,
            conn=conn,
        ),
    }


def _load_history(conn, agent_id: str) -> list[dict]:
    rows = conn.execute(
        """SELECT role, content FROM (
               SELECT rowid, role, content FROM wb_main_agent_side_chat_message
               WHERE agent_id=? ORDER BY rowid DESC LIMIT 200
           ) ORDER BY rowid ASC""",
        (agent_id,),
    ).fetchall()
    return main_agents._recent_dialogue([
        {"role": row["role"], "content": row["content"]}
        for row in rows
    ], max_tokens=12000)


def _save_turn(conn, agent_id: str, context: dict, content: str, reply: str) -> None:
    stamp = main_agents.now()
    conn.execute(
        """INSERT INTO wb_main_agent_side_chat(agent_id, context_json, created, updated)
           VALUES(?,?,?,?)
           ON CONFLICT(agent_id) DO UPDATE SET updated=excluded.updated""",
        (agent_id, json.dumps(context, ensure_ascii=False), stamp, stamp),
    )
    conn.executemany(
        """INSERT INTO wb_main_agent_side_chat_message(id, agent_id, role, content, created)
           VALUES(?,?,?,?,?)""",
        [
            (str(uuid4()), agent_id, role, text, stamp)
            for role, text in (("user", content), ("assistant", reply))
        ],
    )
    conn.commit()


def _side_chat_prompt(agent: dict, context: dict, history: list[dict], content: str) -> str:
    payload = {
        "requirement_title": agent.get("requirement_title") or "",
        "main_context": context,
        "side_chat_history": history,
        "content": content,
    }
    return (
        SIDE_CHAT_RULES
        + "\n\n以下是本次侧边聊天的输入 JSON。main_context 是创建侧边聊天时冻结的主对话上下文，"
        + "side_chat_history 是本次侧边聊天自己的历史，content 是当前用户消息。"
        + "只响应 content；需要时可用只读方式查看当前工作树文件。\n"
        + json.dumps(payload, ensure_ascii=False)
    )


def _side_chat_timeout() -> int:
    try:
        value = int(os.environ.get(SIDE_CHAT_TIMEOUT_ENV, "") or DEFAULT_SIDE_CHAT_TIMEOUT)
    except (TypeError, ValueError):
        value = DEFAULT_SIDE_CHAT_TIMEOUT
    return max(10, value)


def _stop_process(proc) -> None:
    try:
        if proc is not None and proc.poll() is None:
            proc.kill()
    except Exception:
        pass


def _reply_locked(connect, agent_id: str, body: SideChatRequest, cancelled: Event) -> str:
    with connect() as conn:
        row = conn.execute("SELECT * FROM wb_main_agent WHERE id=?", (agent_id,)).fetchone()
        if not row:
            raise HTTPException(404, "主 Agent 会话不存在。")
        agent = main_agents._public_agent(row)
        if agent["archived"]:
            raise HTTPException(409, "请恢复已归档的主 Agent 后再打开侧边聊天。")
        if agent["executor_kind"] != "cli":
            raise HTTPException(409, "侧边聊天仅支持 CLI 主 Agent。")
        executor_id = agent["executor_id"]
        base_cli_id = main_agents._resolve_cli_base_id(conn, executor_id)
        if base_cli_id in {"aliyun", "offline"}:
            raise HTTPException(409, "当前主 Agent 未使用可用的 CLI 执行器。")
        if not agent["workspace_exists"]:
            raise HTTPException(409, "当前主 Agent 的工作树不可用。")
        try:
            env_overrides = main_agents._resolve_cli_api_env(conn, executor_id)
        except (ValueError, key_store.KeyStoreError) as exc:
            raise HTTPException(422, main_agents._redact(str(exc))) from exc
        context = _load_context(conn, agent)
        history = _load_history(conn, agent_id)

    if cancelled.is_set():
        raise HTTPException(499, "侧边聊天已关闭。")
    prompt = _side_chat_prompt(agent, context, history, body.content)
    processes: list = []
    stop_watch = Event()

    def on_process(proc):
        processes.append(proc)
        if cancelled.is_set():
            _stop_process(proc)

    def watch_cancel():
        while not stop_watch.is_set():
            if cancelled.wait(0.25):
                for proc in list(processes):
                    _stop_process(proc)
                return

    watcher = Thread(target=watch_cancel, daemon=True)
    watcher.start()
    try:
        with connect() as conn:
            outcome = harness.run_cli_harness(
                agent_id=agent_id,
                task_id="",
                turn_message_id="",
                actor="side_chat",
                executor_id=base_cli_id,
                prompt=prompt,
                worktree_path=agent["worktree_path"],
                mode="readonly",
                model=str(agent.get("model") or ""),
                reasoning_effort=str(agent.get("reasoning_effort") or ""),
                timeout=_side_chat_timeout(),
                conn=conn,
                env_overrides=env_overrides,
                on_process=on_process,
                bind_runtime=False,
            )
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(502, f"侧边聊天失败：{main_agents._redact(str(exc))}") from exc
    finally:
        stop_watch.set()
        watcher.join(timeout=1.5)
    if cancelled.is_set():
        raise HTTPException(499, "侧边聊天已关闭。")
    metadata = outcome.metadata if isinstance(outcome.metadata, dict) else {}
    if metadata.get("timed_out"):
        raise HTTPException(504, "侧边聊天执行超时。")
    if not outcome.ok and not outcome.text:
        raise HTTPException(
            502,
            f"侧边聊天失败：{main_agents._redact(outcome.error or 'CLI 执行失败')}",
        )
    reply = str(outcome.text or "").strip()
    if not reply:
        raise HTTPException(502, "CLI 没有返回可见文本。")
    with connect() as conn:
        _save_turn(conn, agent_id, context, body.content, reply)
    return reply


def _reply(connect, agent_id: str, body: SideChatRequest, cancelled: Event) -> str:
    _register_cancel(agent_id, cancelled)
    try:
        with _agent_lock(agent_id):
            return _reply_locked(connect, agent_id, body, cancelled)
    finally:
        _unregister_cancel(agent_id, cancelled)


def _delete_side_chat(connect, agent_id: str) -> None:
    with connect() as conn:
        if not conn.execute(
            "SELECT 1 FROM wb_main_agent WHERE id=?", (agent_id,),
        ).fetchone():
            raise HTTPException(404, "主 Agent 会话不存在。")
    _cancel_active_requests(agent_id)
    with _agent_lock(agent_id):
        with connect() as conn:
            conn.execute(
                "DELETE FROM wb_main_agent_side_chat_message WHERE agent_id=?",
                (agent_id,),
            )
            conn.execute(
                "DELETE FROM wb_main_agent_side_chat WHERE agent_id=?",
                (agent_id,),
            )
            conn.commit()


def register(router: APIRouter, connect) -> None:
    @router.get("/main-agents/{agent_id}/side-chat")
    def side_chat_history(agent_id: str):
        with connect() as conn:
            if not conn.execute(
                "SELECT 1 FROM wb_main_agent WHERE id=?", (agent_id,),
            ).fetchone():
                raise HTTPException(404, "主 Agent 会话不存在。")
            rows = conn.execute(
                """SELECT role, content, created FROM (
                       SELECT rowid, role, content, created FROM wb_main_agent_side_chat_message
                       WHERE agent_id=? ORDER BY rowid DESC LIMIT 200
                   ) ORDER BY rowid ASC""",
                (agent_id,),
            ).fetchall()
        return {
            "messages": [
                {"role": row["role"], "content": row["content"], "created": row["created"]}
                for row in rows
            ],
        }

    @router.delete("/main-agents/{agent_id}/side-chat")
    def delete_side_chat(agent_id: str):
        _delete_side_chat(connect, agent_id)
        return {"deleted": True}

    @router.post("/main-agents/{agent_id}/side-chat")
    async def side_chat(agent_id: str, body: SideChatRequest, request: Request):
        cancelled = Event()

        async def watch_disconnect():
            while not await request.is_disconnected():
                await asyncio.sleep(0.25)
            cancelled.set()

        watcher = asyncio.create_task(watch_disconnect())
        try:
            return {"reply": await run_in_threadpool(_reply, connect, agent_id, body, cancelled)}
        finally:
            cancelled.set()
            watcher.cancel()
