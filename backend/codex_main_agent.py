"""Structured Codex CLI runtime for FlowPilot main-Agent sessions.

This is intentionally separate from the read-only analysis path in
``codex_rpc.Session``. Only the Codex App Server protocol is supported here;
other CLI products continue to use the legacy one-shot executor.
"""
from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
from time import monotonic, sleep
from uuid import uuid4

import codex_adapter
from cli_agents import CODEX_IMAGE_ITEM_TYPES, codex_image_fields
from codex_rpc import (
    DEFERRED_SERVER_REQUEST,
    DISABLED,
    MAIN_AGENT_DISABLED,
    MainAgentSession,
    ProtocolError,
    check_main_agent_thread,
)


HARNESS_TYPE = "codex_app_server"
CANCEL_GRACE_SECONDS = 5.0
TIMEOUT_GRACE_SECONDS = 3.0


class MainAgentRuntimeError(RuntimeError):
    pass


class MainAgentResumeError(MainAgentRuntimeError):
    pass


class MainAgentCancelled(MainAgentRuntimeError):
    pass


class MainAgentTimeout(MainAgentRuntimeError):
    pass


class MainAgentTurnError(MainAgentRuntimeError):
    pass


def _executable(binary: str = "") -> str:
    if binary:
        return binary
    try:
        found = codex_adapter.executable()
    except Exception:
        found = None
    if not found:
        for name in ("codex.exe", "codex.cmd", "codex"):
            found = shutil.which(name)
            if found:
                break
    if not found:
        raise MainAgentRuntimeError("未检测到本机 Codex CLI，请先安装并登录 Codex。")
    return str(found)


def dynamic_tools(function_tools: list[dict]) -> list[dict]:
    """Convert the existing function schemas into Codex dynamic tool specs."""
    result = []
    seen = set()
    for item in function_tools:
        function = item.get("function") if isinstance(item, dict) else None
        if not isinstance(function, dict):
            continue
        name = str(function.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        result.append({
            "type": "function",
            "name": name,
            "description": str(function.get("description") or ""),
            "inputSchema": function.get("parameters") or {"type": "object", "properties": {}},
        })
    return result


def _user_input_options(raw) -> list[dict]:
    options = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict):
            label = str(item.get("label") or "").strip()
            description = str(item.get("description") or "").strip()
        else:
            label = str(item or "").strip()
            description = ""
        if not label:
            continue
        options.append({
            "label": label[:500],
            "description": description[:1000],
        })
        if len(options) >= 12:
            break
    return options


def _user_input_questions(raw) -> list[dict]:
    questions = []
    seen = set()
    for index, item in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(item, dict):
            continue
        question_id = str(item.get("id") or f"question-{index + 1}").strip()[:160]
        text = str(item.get("question") or item.get("title") or "").strip()[:4000]
        if not question_id or question_id in seen or not text:
            continue
        seen.add(question_id)
        questions.append({
            "id": question_id,
            "header": str(item.get("header") or "").strip()[:300],
            "question": text,
            "is_other": bool(item.get("isOther", item.get("is_other", True))),
            "is_secret": bool(item.get("isSecret", item.get("is_secret", False))),
            "options": _user_input_options(item.get("options")),
        })
        if len(questions) >= 20:
            break
    return questions


def _async_user_input_questions(raw) -> list[dict]:
    questions = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("question") or "").strip()[:4000]
        if not title:
            continue
        options = []
        for option in item.get("options") if isinstance(item.get("options"), list) else []:
            label = str(option.get("label") if isinstance(option, dict) else option or "").strip()
            if label and label not in options:
                options.append(label[:500])
            if len(options) >= 12:
                break
        questions.append({"title": title, "options": options})
        if len(questions) >= 20:
            break
    return questions


def _user_input_answer_map(questions: list[dict], raw) -> dict[str, list[str]]:
    source = raw if isinstance(raw, dict) else {}
    answers: dict[str, list[str]] = {}
    for question in questions:
        value = source.get(question["id"])
        if isinstance(value, dict):
            value = value.get("answers")
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            continue
        cleaned = []
        for item in value:
            text = str(item or "").strip()
            if text and text not in cleaned:
                cleaned.append(text[:4000])
            if len(cleaned) >= 10:
                break
        if cleaned:
            answers[question["id"]] = cleaned
    return answers


def _sandbox_policy(worktree: str, mode: str) -> dict:
    if mode == "readonly":
        return {"type": "readOnly", "networkAccess": False}
    if mode == "code":
        return {
            "type": "workspaceWrite",
            "writableRoots": [str(Path(worktree).resolve())],
            "networkAccess": False,
            "excludeTmpdirEnvVar": False,
            "excludeSlashTmp": False,
        }
    if mode == "full":
        return {"type": "dangerFullAccess"}
    raise MainAgentRuntimeError("主 Agent 权限模式无效。")


def _process_args(binary: str, *, conversation_only: bool = False) -> list[str]:
    args = [
        binary,
        "app-server",
        "-c",
        'web_search="disabled"',
        "-c",
        "mcp_servers={}",
    ]
    if conversation_only:
        args.extend(["-c", "project_doc_max_bytes=0"])
    for feature in (DISABLED if conversation_only else MAIN_AGENT_DISABLED):
        args.extend(["--disable", feature])
    return args


def _drain_stderr(stream, target: deque):
    try:
        for raw in stream:
            target.append(raw.decode("utf-8", errors="replace")[-4000:])
    except Exception:
        pass


def _stop_process(process, *, force: bool = False):
    if process is None:
        return
    if force and getattr(process, "poll", lambda: None)() is None:
        pid = getattr(process, "pid", None)
        try:
            if os.name == "nt" and pid:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            elif hasattr(process, "kill"):
                process.kill()
        except Exception:
            pass
    try:
        process.stdin.close()
    except Exception:
        pass
    try:
        process.wait(timeout=2)
    except Exception:
        if hasattr(process, "terminate"):
            try:
                process.terminate()
                process.wait(timeout=1)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass


def _turn_params(
    thread_id: str,
    worktree: str,
    text: str,
    mode: str,
    model: str,
    application_context: dict[str, str] | None = None,
    reasoning_effort: str = "",
    image_paths: list[str] | None = None,
) -> dict:
    input_items: list[dict] = [{"type": "text", "text": text, "text_elements": []}]
    for raw_path in image_paths or []:
        path_text = str(raw_path or "").strip()
        if path_text and Path(path_text).is_file():
            input_items.append({"type": "localImage", "path": path_text})
    params = {
        "threadId": thread_id,
        "input": input_items,
        "cwd": worktree,
        "approvalPolicy": "never",
        "sandboxPolicy": _sandbox_policy(worktree, mode),
    }
    if model:
        params["model"] = model
    if reasoning_effort.strip():
        params["effort"] = reasoning_effort.strip()
    if application_context:
        params["additionalContext"] = {
            str(key): {"kind": "application", "value": str(value)}
            for key, value in application_context.items()
        }
    return params


def _steer_params(
    thread_id: str,
    turn_id: str,
    text: str,
    *,
    image_paths: list[str] | None = None,
    client_message_id: str = "",
) -> dict:
    input_items: list[dict] = [{"type": "text", "text": text, "text_elements": []}]
    for raw_path in image_paths or []:
        path_text = str(raw_path or "").strip()
        if path_text and Path(path_text).is_file():
            input_items.append({"type": "localImage", "path": path_text})
    params = {
        "threadId": thread_id,
        "expectedTurnId": turn_id,
        "input": input_items,
    }
    if client_message_id:
        params["clientUserMessageId"] = client_message_id
    return params


def _resume_external_thread(
    session,
    params: dict,
    *,
    deadline: float | None,
) -> dict:
    attempts = 3
    for attempt in range(attempts):
        remaining = None if deadline is None else deadline - monotonic()
        if remaining is not None and remaining <= 0:
            raise TimeoutError("thread/resume 响应超时")
        try:
            return session.rpc(
                "thread/resume",
                params,
                timeout=60.0 if remaining is None else min(60.0, remaining),
            )
        except ProtocolError as exc:
            detail = str(exc).lower()
            if "already has an active writer" not in detail or attempt + 1 >= attempts:
                raise
            remaining = None if deadline is None else deadline - monotonic()
            if remaining is not None and remaining <= 0.05:
                raise
            delay = 0.25 * (2 ** attempt)
            sleep(delay if remaining is None else min(delay, remaining))
    raise ProtocolError("thread/resume 失败")


def run_turn(
    *,
    worktree: str,
    mode: str,
    developer_instructions: str,
    user_input: str,
    tools: list[dict],
    application_context: dict[str, str] | None = None,
    external_session_id: str = "",
    model: str = "",
    reasoning_effort: str = "",
    image_paths: list[str] | None = None,
    ephemeral: bool = False,
    conversation_only: bool = False,
    timeout: float | None = None,
    binary: str = "",
    on_event=None,
    on_tool=None,
    on_process=None,
    cancel_check=None,
    next_steer=None,
    on_steered=None,
    next_user_input_answer=None,
    process_factory=None,
    env_overrides: dict[str, str] | None = None,
) -> dict:
    """Run one structured turn and return after a terminal event or interruption."""
    if conversation_only and (mode != "readonly" or not ephemeral or external_session_id or tools):
        raise MainAgentRuntimeError("侧边聊天需要独立的临时只读会话。")
    if mode not in ("readonly", "code", "full"):
        raise MainAgentRuntimeError("主 Agent 权限模式无效。")
    worktree_path = Path(worktree)
    if not worktree_path.is_dir():
        raise MainAgentRuntimeError("主 Agent 绑定的 Worktree 不存在。")
    worktree_text = str(worktree_path.resolve())
    if not user_input.strip():
        raise MainAgentRuntimeError("主 Agent 用户消息为空。")

    emit = on_event or (lambda _event: None)
    invoke_tool = on_tool or (lambda *_args: {"ok": False, "error": "未注册工具执行器"})
    factory = process_factory or subprocess.Popen
    executable = _executable(binary)
    process = None
    stderr_tail = deque(maxlen=20)
    pending_notifications = deque()
    tool_names = {
        str(item.get("name") or "")
        for item in tools
        if isinstance(item, dict) and item.get("name")
    }
    state = {
        "thread_id": "",
        "turn_id": "",
        "reply": "",
        "seen_agent_items": set(),
        "seen_commands": set(),
        "tool_call_ids": set(),
        "seen_image_views": set(),
        "cancel_started": 0.0,
        "timeout_started": 0.0,
        "steer_enabled": bool(next_steer and on_steered),
        "pending_inputs": {},
    }

    def current_cancelled() -> bool:
        try:
            return bool(cancel_check and cancel_check())
        except Exception:
            return False

    def timeout_error() -> MainAgentTimeout:
        if timeout is None:
            return MainAgentTimeout("Codex CLI 响应超时")
        return MainAgentTimeout(f"Codex CLI 执行超时（{int(timeout)}s）")

    def emit_tool_result(name, arguments, call_id, turn_id, result, success):
        emit({
            "type": "tool_result",
            "tool": name,
            "arguments": arguments,
            "call_id": call_id,
            "external_session_id": state["thread_id"],
            "external_turn_id": turn_id,
            "result": result,
            "success": success,
        })

    def finish_pending_input(prompt_id, answers, reason, *, send_response=True):
        pending = state["pending_inputs"].pop(prompt_id, None)
        if not pending:
            return
        normalized = _user_input_answer_map(pending["questions"], answers)
        if send_response:
            session.respond_server_request(
                pending["request_id"],
                {
                    "answers": {
                        question_id: {"answers": values}
                        for question_id, values in normalized.items()
                    },
                },
            )
        emit({
            "type": "user_input_resolved",
            "prompt_id": prompt_id,
            "answers": normalized,
            "reason": reason,
            "item_id": pending["item_id"],
            "external_session_id": pending["thread_id"],
            "external_turn_id": pending["turn_id"],
        })

    def resolve_pending_inputs():
        for prompt_id in list(state["pending_inputs"]):
            if next_user_input_answer is None:
                continue
            candidate = next_user_input_answer(prompt_id)
            if candidate is not None:
                finish_pending_input(prompt_id, candidate, "answered")

    def cancel_pending_inputs(reason, *, send_response=True):
        for prompt_id in list(state["pending_inputs"]):
            finish_pending_input(
                prompt_id,
                {},
                reason,
                send_response=send_response,
            )

    def handle_server_request(event):
        method = event.get("method")
        if method == "item/tool/requestUserInput":
            params = event.get("params") or {}
            thread_id = str(params.get("threadId") or "")
            turn_id = str(params.get("turnId") or "")
            item_id = str(params.get("itemId") or "")
            questions = _user_input_questions(params.get("questions"))
            if not questions:
                raise ProtocolError("用户选项请求缺少有效问题。")
            if thread_id != state["thread_id"]:
                raise ProtocolError("用户选项请求不属于当前外部会话。")
            if state["turn_id"] and turn_id != state["turn_id"]:
                raise ProtocolError("用户选项请求不属于当前回合。")
            if not turn_id:
                raise ProtocolError("用户选项请求缺少回合标识。")
            if not state["turn_id"]:
                state["turn_id"] = turn_id
            prompt_id = uuid4().hex
            state["pending_inputs"][prompt_id] = {
                "request_id": event.get("id"),
                "thread_id": thread_id,
                "turn_id": turn_id,
                "item_id": item_id,
                "questions": questions,
            }
            emit({
                "type": "user_input_request",
                "prompt_id": prompt_id,
                "item_id": item_id,
                "questions": questions,
                "is_blocking": bool(params.get("isBlocking", True)),
                "external_session_id": thread_id,
                "external_turn_id": turn_id,
            })
            if next_user_input_answer is None:
                finish_pending_input(
                    prompt_id,
                    {},
                    "unavailable",
                    send_response=False,
                )
                return {"answers": {}}
            return DEFERRED_SERVER_REQUEST
        if method != "item/tool/call":
            raise ProtocolError(f"拒绝未授权的 Codex 服务端请求：{method or 'unknown'}")
        params = event.get("params") or {}
        thread_id = str(params.get("threadId") or "")
        turn_id = str(params.get("turnId") or "")
        call_id = str(params.get("callId") or "")
        namespace = params.get("namespace")
        name = str(params.get("tool") or "")
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if thread_id != state["thread_id"]:
            raise ProtocolError("动态工具请求不属于当前外部会话。")
        if state["turn_id"] and turn_id != state["turn_id"]:
            raise ProtocolError("动态工具请求不属于当前回合。")
        if not turn_id or not call_id:
            raise ProtocolError("动态工具请求缺少回合或调用标识。")
        if namespace not in (None, "") or name not in tool_names:
            raise ProtocolError("动态工具不在 FlowPilot 绑定列表中。")
        if not state["turn_id"]:
            state["turn_id"] = turn_id
        state["tool_call_ids"].add(call_id)
        emit({
            "type": "tool_call",
            "tool": name,
            "arguments": arguments,
            "call_id": call_id,
            "external_session_id": thread_id,
            "external_turn_id": turn_id,
        })
        try:
            result = invoke_tool(name, arguments if isinstance(arguments, dict) else {}, call_id, turn_id)
            if not isinstance(result, dict):
                result = {"ok": False, "error": "FlowPilot 工具返回了无效结果。"}
        except Exception as exc:
            result = {"ok": False, "error": str(exc)[:1000]}
        success = bool(result.get("ok", True))
        emit_tool_result(name, arguments, call_id, turn_id, result, success)
        text = json.dumps(result, ensure_ascii=False, default=str)
        if len(text) > 100000:
            text = text[:100000] + "…（结果已截断）"
        return {
            "contentItems": [{"type": "inputText", "text": text}],
            "success": success,
        }

    def on_notification(event):
        pending_notifications.append(event)

    def emit_agent_item(item, turn_id):
        item_id = str(item.get("id") or "")
        text = str(item.get("text") or "").strip()
        questions = _async_user_input_questions(item.get("questions"))
        if (not text and not questions) or (item_id and item_id in state["seen_agent_items"]):
            return
        if item_id:
            state["seen_agent_items"].add(item_id)
        if text:
            state["reply"] = text
        emit({
            "type": "agent_message",
            "text": text,
            "item_id": item_id,
            "phase": item.get("phase") or "",
            "questions": questions,
            "external_session_id": state["thread_id"],
            "external_turn_id": turn_id,
        })

    def emit_image_item(item, turn_id):
        item_id = str(item.get("id") or "")
        fields_list = codex_image_fields(item) or [{}]
        for index, fields in enumerate(fields_list):
            if item_id:
                signature = (item_id, str(index))
            else:
                signature = (
                    "",
                    str(fields.get("path") or ""),
                    str(fields.get("url") or ""),
                    str(fields.get("attachment_id") or ""),
                )
            if signature in state["seen_image_views"]:
                continue
            state["seen_image_views"].add(signature)
            emit({
                "type": "image_view",
                "item_id": item_id,
                **fields,
                "external_session_id": state["thread_id"],
                "external_turn_id": turn_id,
            })

    def process_notification(event):
        method = str(event.get("method") or "")
        params = event.get("params") or {}
        if params.get("threadId") and params["threadId"] != state["thread_id"]:
            raise MainAgentTurnError("Codex 事件不属于当前外部会话。")
        if method == "serverRequest/resolved":
            request_id = params.get("requestId")
            for prompt_id, pending in list(state["pending_inputs"].items()):
                if pending["request_id"] == request_id:
                    finish_pending_input(
                        prompt_id,
                        {},
                        "server",
                        send_response=False,
                    )
                    break
            return None
        if method == "error":
            if params.get("turnId") and params["turnId"] != state["turn_id"]:
                raise MainAgentTurnError("Codex 错误事件不属于当前回合。")
            if params.get("willRetry"):
                return None
            error = params.get("error") or {}
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise MainAgentTurnError(message or "Codex 回合执行失败。")
        if method in ("item/started", "item/completed"):
            turn_id = str(params.get("turnId") or "")
            if turn_id != state["turn_id"]:
                raise MainAgentTurnError("Codex 条目事件不属于当前回合。")
            item = params.get("item") or {}
            kind = str(item.get("type") or "")
            if kind == "agentMessage" and method == "item/completed":
                emit_agent_item(item, turn_id)
            elif kind in CODEX_IMAGE_ITEM_TYPES and method == "item/completed":
                emit_image_item(item, turn_id)
            elif kind == "commandExecution":
                item_id = str(item.get("id") or "")
                if method == "item/started" and item_id not in state["seen_commands"]:
                    state["seen_commands"].add(item_id)
                    emit({
                        "type": "command_call",
                        "item_id": item_id,
                        "command": str(item.get("command") or ""),
                        "cwd": str(item.get("cwd") or ""),
                        "external_session_id": state["thread_id"],
                        "external_turn_id": turn_id,
                    })
                elif method == "item/completed":
                    emit({
                        "type": "command_result",
                        "item_id": item_id,
                        "command": str(item.get("command") or ""),
                        "cwd": str(item.get("cwd") or ""),
                        "output": str(item.get("aggregatedOutput") or "")[:20000],
                        "exit_code": item.get("exitCode"),
                        "status": str(item.get("status") or ""),
                        "external_session_id": state["thread_id"],
                        "external_turn_id": turn_id,
                    })
            elif kind == "fileChange" and method == "item/completed":
                emit({
                    "type": "file_change",
                    "item_id": str(item.get("id") or ""),
                    "changes": item.get("changes") or [],
                    "status": str(item.get("status") or ""),
                    "external_session_id": state["thread_id"],
                    "external_turn_id": turn_id,
                })
            elif kind == "dynamicToolCall" and method == "item/completed":
                call_id = str(item.get("id") or "")
                if call_id and call_id not in state["tool_call_ids"]:
                    name = str(item.get("tool") or "")
                    if name in tool_names:
                        state["tool_call_ids"].add(call_id)
                        arguments = item.get("arguments") or {}
                        contents = [
                            str(content.get("text") or "")
                            for content in item.get("contentItems") or []
                            if content.get("type") == "inputText"
                        ]
                        text = "\n".join(contents)
                        try:
                            result = json.loads(text) if text else {}
                        except json.JSONDecodeError:
                            result = {"text": text}
                        success = bool(item.get("success"))
                        emit({
                            "type": "tool_call",
                            "tool": name,
                            "arguments": arguments,
                            "call_id": call_id,
                            "external_session_id": state["thread_id"],
                            "external_turn_id": turn_id,
                        })
                        emit_tool_result(
                            name, arguments, call_id, turn_id, result, success,
                        )
            # When item/tool/call already handled the request, its dynamicToolCall
            # lifecycle is ignored to avoid duplicate records. Reasoning and raw
            # response items are never emitted.
            return None
        if method == "turn/completed":
            turn = params.get("turn") or {}
            turn_id = str(turn.get("id") or "")
            if turn_id != state["turn_id"]:
                raise MainAgentTurnError("Codex 完成事件不属于当前回合。")
            if params.get("threadId") and params["threadId"] != state["thread_id"]:
                raise MainAgentTurnError("Codex 完成事件不属于当前外部会话。")
            for item in turn.get("items") or []:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "agentMessage":
                    emit_agent_item(item, turn_id)
                elif item.get("type") in CODEX_IMAGE_ITEM_TYPES:
                    emit_image_item(item, turn_id)
            cancel_pending_inputs("expired", send_response=False)
            if state["timeout_started"]:
                raise timeout_error()
            if current_cancelled() or state["cancel_started"]:
                raise MainAgentCancelled("主 Agent 执行已取消。")
            status = str(turn.get("status") or "")
            if status == "completed":
                return turn
            if status == "interrupted":
                raise MainAgentTurnError("Codex 外部回合被中断。")
            error = turn.get("error") or {}
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise MainAgentTurnError(message or f"Codex 回合结束状态异常：{status or '未知'}")
        return None

    if current_cancelled():
        raise MainAgentCancelled("主 Agent 执行已取消。")

    try:
        proc_env = os.environ.copy()
        if env_overrides:
            proc_env.update({str(k): str(v) for k, v in env_overrides.items() if str(k).strip()})
        process = factory(
            _process_args(executable, conversation_only=conversation_only),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=worktree_text,
            env=proc_env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if on_process:
            on_process(process)
        threading.Thread(
            target=_drain_stderr,
            args=(process.stderr, stderr_tail),
            daemon=True,
            name="flowpilot-codex-main-stderr",
        ).start()
        session = MainAgentSession(
            process,
            on_server_request=handle_server_request,
            on_notification=on_notification,
        )
        deadline = None if timeout is None else monotonic() + max(0.01, float(timeout))
        session.rpc(
            "initialize",
            {
                "clientInfo": {"name": "flowpilot", "version": "1.2.0"},
                "capabilities": {"experimentalApi": True},
            },
            timeout=30.0 if timeout is None else min(30.0, float(timeout)),
        )
        session.notify("initialized")

        common = {
            "cwd": worktree_text,
            "runtimeWorkspaceRoots": [worktree_text],
            "selectedCapabilityRoots": [],
            "environments": [],
            "approvalPolicy": "never",
            "developerInstructions": developer_instructions,
        }
        if mode == "readonly":
            common["sandbox"] = "read-only"
        elif mode == "code":
            # Codex CLI 0.177.x maps the legacy "workspace-write" SandboxMode to
            # readOnly on Windows. The named :workspace permission profile is the
            # supported way to request the same workspace boundary there.
            common["permissions"] = ":workspace"
        else:
            common["permissions"] = ":danger-full-access"
        if model:
            common["model"] = model
        if external_session_id:
            try:
                thread_result = _resume_external_thread(
                    session,
                    {
                        "threadId": external_session_id,
                        **common,
                        "excludeTurns": True,
                    },
                    deadline=deadline,
                )
            except (ProtocolError, TimeoutError) as exc:
                raise MainAgentResumeError(
                    f"恢复外部 Codex 会话失败（{external_session_id}）：{exc}"
                ) from exc
            try:
                thread_id = check_main_agent_thread(
                    thread_result, mode=mode, cwd=worktree_text,
                )
            except ProtocolError as exc:
                raise MainAgentResumeError(
                    f"恢复外部 Codex 会话失败（{external_session_id}）：{exc}"
                ) from exc
            if thread_id != external_session_id:
                raise MainAgentResumeError(
                    f"恢复外部 Codex 会话失败（{external_session_id}）：返回了不同的 session_id。"
                )
            state["thread_id"] = thread_id
            emit({
                "type": "thread_ready",
                "external_session_id": thread_id,
                "resumed": True,
                "harness_type": HARNESS_TYPE,
            })
        else:
            thread_result = session.rpc(
                "thread/start",
                {
                    **common,
                    "ephemeral": bool(ephemeral),
                    "dynamicTools": tools,
                },
                timeout=60.0 if deadline is None else min(60.0, max(0.05, deadline - monotonic())),
            )
            thread_id = check_main_agent_thread(
                thread_result, mode=mode, cwd=worktree_text,
                allow_ephemeral=ephemeral,
            )
            if conversation_only and thread_result["thread"].get("ephemeral") is not True:
                raise ProtocolError("Codex 未确认侧边聊天使用临时线程。")
            if current_cancelled():
                raise MainAgentCancelled("主 Agent 执行已取消。")
            state["thread_id"] = thread_id
            emit({
                "type": "thread_ready",
                "external_session_id": thread_id,
                "resumed": False,
                "harness_type": HARNESS_TYPE,
            })

        turn_response = session.rpc(
            "turn/start",
            _turn_params(
                thread_id,
                worktree_text,
                user_input,
                mode,
                model,
                application_context,
                reasoning_effort,
                image_paths=image_paths,
            ),
            timeout=60.0 if deadline is None else min(60.0, max(0.05, deadline - monotonic())),
        )
        turn = turn_response.get("turn") or {}
        turn_id = str(turn.get("id") or "")
        if not turn_id:
            raise MainAgentTurnError("Codex CLI 没有返回 turn_id。")
        if state["turn_id"] and state["turn_id"] != turn_id:
            raise MainAgentTurnError("Codex CLI 的回合标识不一致。")
        state["turn_id"] = turn_id
        emit({
            "type": "turn_started",
            "external_session_id": thread_id,
            "external_turn_id": turn_id,
        })
        resolve_pending_inputs()

        def steer_pending_inputs():
            if not state["steer_enabled"]:
                return
            while state["steer_enabled"] and not current_cancelled():
                try:
                    candidate = next_steer(thread_id, turn_id)
                except Exception:
                    state["steer_enabled"] = False
                    return
                if not candidate:
                    return
                try:
                    response = session.rpc(
                        "turn/steer",
                        _steer_params(
                            thread_id,
                            turn_id,
                            str(candidate.get("text") or ""),
                            image_paths=candidate.get("image_paths"),
                            client_message_id=str(candidate.get("id") or ""),
                        ),
                        timeout=10.0 if deadline is None else min(10.0, max(0.05, deadline - monotonic())),
                    )
                except (ProtocolError, TimeoutError):
                    state["steer_enabled"] = False
                    return
                accepted_turn_id = str((response or {}).get("turnId") or "")
                if accepted_turn_id and accepted_turn_id != turn_id:
                    state["steer_enabled"] = False
                    return
                on_steered(candidate, thread_id, turn_id, response or {})

        completed_turn = None
        while completed_turn is None:
            resolve_pending_inputs()
            while pending_notifications:
                outcome = process_notification(pending_notifications.popleft())
                if outcome is not None:
                    completed_turn = outcome
                    break
            if completed_turn is not None:
                break

            now = monotonic()
            if current_cancelled() and not state["cancel_started"]:
                state["cancel_started"] = now
                cancel_pending_inputs("cancelled")
                session.request_async(
                    "turn/interrupt",
                    {"threadId": thread_id, "turnId": turn_id},
                )
            if state["cancel_started"] and now - state["cancel_started"] >= CANCEL_GRACE_SECONDS:
                raise MainAgentCancelled("主 Agent 执行已取消。")
            if deadline is not None and now >= deadline and not state["timeout_started"]:
                state["timeout_started"] = now
                cancel_pending_inputs("expired")
                session.request_async(
                    "turn/interrupt",
                    {"threadId": thread_id, "turnId": turn_id},
                )
            if state["timeout_started"] and now - state["timeout_started"] >= TIMEOUT_GRACE_SECONDS:
                raise timeout_error()

            steer_pending_inputs()
            resolve_pending_inputs()
            if pending_notifications:
                continue

            wait_for = 0.25 if deadline is None else min(0.25, max(0.02, deadline - now))
            try:
                event = session.read_event(timeout=wait_for)
            except TimeoutError:
                continue
            except ProtocolError as exc:
                if current_cancelled() or state["cancel_started"]:
                    raise MainAgentCancelled("主 Agent 执行已取消。") from exc
                if state["timeout_started"]:
                    raise timeout_error() from exc
                detail = "".join(stderr_tail).strip()
                suffix = f"：{detail[-600:]}" if detail else ""
                raise MainAgentTurnError(f"Codex App Server 会话中断{suffix}") from exc
            if "method" in event:
                if "id" in event:
                    session.handle_server_request(event)
                else:
                    pending_notifications.append(event)

        if state["timeout_started"]:
            raise timeout_error()
        if current_cancelled() or state["cancel_started"]:
            raise MainAgentCancelled("主 Agent 执行已取消。")
        if not state["reply"].strip():
            raise MainAgentTurnError("主 Agent 没有返回可见文本。")
        return {
            "harness_type": HARNESS_TYPE,
            "external_session_id": thread_id,
            "external_turn_id": turn_id,
            "reply": state["reply"],
            "turn": completed_turn,
        }
    except TimeoutError as exc:
        raise timeout_error() from exc
    finally:
        cancel_pending_inputs("expired", send_response=False)
        if process is not None:
            _stop_process(process)
