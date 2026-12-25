"""Persistent read-only side chats that fork the main-agent context at creation."""
import asyncio
import json
from threading import Event, Lock
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, StringConstraints
from starlette.concurrency import run_in_threadpool

import codex_main_agent
from codex_rpc import ProtocolError
import key_store
import main_agents


class SideChatRequest(BaseModel, extra="forbid"):
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]


SIDE_CHAT_RULES = (
    "你是 FlowPilot 的主 Agent，当前处于由主对话分支出的独立只读侧边聊天。"
    "可以只读查看当前 Worktree 中的文件来核实事实，但不得修改文件、执行任务或更新工作记忆。"
    "侧边聊天的消息和结论不会回写主对话，也不要声称已经修改文件或影响主对话。"
)

_LOCKS_GUARD = Lock()
_AGENT_LOCKS: dict[str, Lock] = {}


def _agent_lock(agent_id: str) -> Lock:
    with _LOCKS_GUARD:
        return _AGENT_LOCKS.setdefault(agent_id, Lock())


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


def _reply_locked(connect, agent_id: str, body: SideChatRequest, cancelled: Event) -> str:
    with connect() as conn:
        row = conn.execute("SELECT * FROM wb_main_agent WHERE id=?", (agent_id,)).fetchone()
        if not row:
            raise HTTPException(404, "主 Agent 会话不存在。")
        agent = main_agents._public_agent(row)
        if agent["archived"]:
            raise HTTPException(409, "请恢复已归档的主 Agent 后再打开侧边聊天。")
        executor_id = agent["executor_id"]
        if agent["executor_kind"] != "cli" or main_agents._resolve_cli_base_id(
            conn, executor_id,
        ) != main_agents.CODEX_EXECUTOR_ID:
            raise HTTPException(409, "侧边聊天仅支持 Codex CLI 主 Agent。")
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
    instructions = (
        SIDE_CHAT_RULES
        + "输入 JSON 中，main_context 是创建侧边聊天时冻结的主对话上下文，"
        + "side_chat_history 是本次侧边聊天自己的历史，content 是当前用户消息。"
        + "只响应当前用户消息；需要时可用只读命令查看工作树文件。"
    )
    try:
        result = codex_main_agent.run_turn(
            worktree=agent["worktree_path"],
            mode="readonly",
            developer_instructions=instructions,
            user_input=json.dumps({
                "requirement_title": agent["requirement_title"],
                "main_context": context,
                "side_chat_history": history,
                "content": body.content,
            }, ensure_ascii=False),
            tools=[],
            ephemeral=True,
            model=agent["model"],
            reasoning_effort=agent["reasoning_effort"],
            env_overrides=env_overrides,
            cancel_check=cancelled.is_set,
        )
    except codex_main_agent.MainAgentCancelled as exc:
        raise HTTPException(499, "侧边聊天已关闭。") from exc
    except codex_main_agent.MainAgentTimeout as exc:
        raise HTTPException(504, "侧边聊天执行超时。") from exc
    except (codex_main_agent.MainAgentRuntimeError, ProtocolError, OSError) as exc:
        raise HTTPException(502, f"侧边聊天失败：{main_agents._redact(str(exc))}") from exc
    reply = str(result.get("reply") or "").strip()
    if not reply:
        raise HTTPException(502, "Codex CLI 没有返回可见文本。")
    with connect() as conn:
        _save_turn(conn, agent_id, context, body.content, reply)
    return reply


def _reply(connect, agent_id: str, body: SideChatRequest, cancelled: Event) -> str:
    with _agent_lock(agent_id):
        return _reply_locked(connect, agent_id, body, cancelled)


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
