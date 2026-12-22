"""Temporary main-agent chat using only the transcript supplied by the panel."""
import asyncio
import json
from threading import Event
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints
from starlette.concurrency import run_in_threadpool

import codex_main_agent
from codex_rpc import ProtocolError
import key_store
import main_agents
import providers


class SideMessage(BaseModel, extra="forbid"):
    role: Literal["user", "assistant"]
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class SideChatRequest(BaseModel, extra="forbid"):
    executor: Literal["api", "codex"] = "codex"
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]
    history: list[SideMessage] = Field(default_factory=list, max_length=40)


SIDE_CHAT_RULES = (
    "你是 FlowPilot 的主 Agent，当前处于独立的侧边聊天。"
    "只回答用户的问题，勿声称已执行任务、修改文件或更新工作记忆。"
)


def _api_config(conn, agent: dict) -> tuple[providers.Connection, str]:
    if agent["executor_kind"] != "api":
        row = conn.execute("SELECT json_extract(profiles, '$.activeId') FROM model_settings WHERE id=1").fetchone()
        if not row or not row[0]:
            raise HTTPException(409, "请在“模型与密钥”中选择并保存用于侧边聊天的模型。")
        agent = {"executor_id": row[0]}
    try:
        return main_agents._resolve_api_executor(conn, agent)
    except (ValueError, key_store.KeyStoreError) as exc:
        raise HTTPException(422, main_agents._redact(str(exc))) from exc


def _api_reply(connection, api_key: str, title: str, history: list[dict], content: str) -> str:
    messages = [
        {"role": "system", "content": f"{SIDE_CHAT_RULES}\n需求标题：{title}"},
        *history,
        {"role": "user", "content": content},
    ]
    try:
        result = providers.complete(connection, api_key, messages, 4096)
    except httpx.TimeoutException as exc:
        raise HTTPException(504, "侧边聊天的模型 API 响应超时。") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, "侧边聊天的模型 API 请求失败，请检查当前配置。") from exc
    except providers.ProviderError as exc:
        raise HTTPException(502, str(exc)) from exc
    choices = result.get("choices") or []
    reply = choices[0].get("message", {}).get("content") if choices else None
    if not isinstance(reply, str) or not reply.strip():
        raise HTTPException(502, "模型 API 没有返回可见文本。")
    return reply.strip()


def _reply(connect, agent_id: str, body: SideChatRequest, cancelled: Event) -> str:
    with connect() as conn:
        row = conn.execute("SELECT * FROM wb_main_agent WHERE id=?", (agent_id,)).fetchone()
        if not row:
            raise HTTPException(404, "主 Agent 会话不存在。")
        agent = main_agents._public_agent(row)
        if agent["archived"]:
            raise HTTPException(409, "请恢复已归档的主 Agent 后再打开侧边聊天。")
        if body.executor == "api":
            connection, api_key = _api_config(conn, agent)
        else:
            executor_id = agent["executor_id"]
            if agent["executor_kind"] != "cli" or main_agents._resolve_cli_base_id(
                conn, executor_id,
            ) != main_agents.CODEX_EXECUTOR_ID:
                raise HTTPException(409, "当前主 Agent 未使用 Codex CLI，请选择已选模型 API。")
            if not agent["workspace_exists"]:
                raise HTTPException(409, "当前主 Agent 的工作树不可用。")
            try:
                env_overrides = main_agents._resolve_cli_api_env(conn, executor_id)
            except (ValueError, key_store.KeyStoreError) as exc:
                raise HTTPException(422, main_agents._redact(str(exc))) from exc

    if cancelled.is_set():
        raise HTTPException(499, "侧边聊天已关闭。")
    history = main_agents._recent_dialogue([message.model_dump() for message in body.history])
    if body.executor == "api":
        return _api_reply(connection, api_key, agent["requirement_title"], history, body.content)
    instructions = (
        SIDE_CHAT_RULES
        + "输入 JSON 中的 history 是本次侧边聊天的历史，content 是当前用户消息。"
    )
    try:
        result = codex_main_agent.run_turn(
            worktree=agent["worktree_path"],
            mode="readonly",
            developer_instructions=instructions,
            user_input=json.dumps({
                "requirement_title": agent["requirement_title"],
                "history": history,
                "content": body.content,
            }, ensure_ascii=False),
            tools=[],
            ephemeral=True,
            conversation_only=True,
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
    return result["reply"]


def register(router: APIRouter, connect) -> None:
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
