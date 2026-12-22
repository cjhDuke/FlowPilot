from __future__ import annotations

import importlib.util
from typing import Any, Callable

import providers
from harness.sandbox import WorkspaceSandbox
from harness.types import HarnessResult

OPENHANDS_AVAILABLE = importlib.util.find_spec("openhands") is not None


def run_api_harness(
    connection: providers.Connection,
    api_key: str,
    messages: list[dict[str, Any]],
    sandbox: WorkspaceSandbox,
    extra_tools: list[dict[str, Any]] | None = None,
    extra_tool_executor: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    before_finish_check: Callable[[], str | None] | None = None,
    max_rounds: int = 32,
    max_tokens: int = 4096,
    max_tool_calls: int | None = None,
    allow_commands: bool = True,
) -> HarnessResult:
    all_tools = list(sandbox.tool_schemas())
    if extra_tools:
        all_tools.extend(extra_tools)
    if not allow_commands:
        all_tools = [tool for tool in all_tools if tool["function"]["name"] != "run_command"]

    current_messages = [dict(m) for m in messages]
    all_tool_calls: list[dict[str, Any]] = []
    all_commands: list[dict[str, Any]] = []
    all_file_changes: list[dict[str, Any]] = []
    total_usage = {}
    limit = f"工具调用轮次上限（{max_rounds} 轮）"
    budget_reached = False

    try:
        for round_idx in range(max_rounds):
            if max_tool_calls is not None and len(all_tool_calls) >= max_tool_calls:
                budget_reached = True
                break
            if max_rounds >= 4 and round_idx == max_rounds - 2:
                sandbox._emit("progress", "接近工具调用轮次上限，提示模型收口", detail=f"round={round_idx + 1}/{max_rounds}")
                current_messages.append({
                    "role": "user",
                    "content": "提示：距离本次工具调用轮次上限仅剩 1 轮，请尽快停止继续零散检索，直接基于已收集的信息整理并输出完整结论。"
                })
            try:
                resp = providers.complete(
                    connection, api_key, list(current_messages), max_tokens, tools=all_tools, tool_choice="auto"
                )
            except Exception as e:
                return HarnessResult(
                    ok=False,
                    text="",
                    events=sandbox.events,
                    tool_calls=all_tool_calls,
                    commands=all_commands,
                    file_changes=all_file_changes,
                    status="failed",
                    error=f"API 调用失败: {e}",
                )

            usage = resp.get("usage")
            if isinstance(usage, dict):
                for k, v in usage.items():
                    if isinstance(v, (int, float)):
                        total_usage[k] = total_usage.get(k, 0) + int(v)

            choices = resp.get("choices", [])
            if not choices:
                return HarnessResult(
                    ok=False,
                    events=sandbox.events,
                    tool_calls=all_tool_calls,
                    commands=all_commands,
                    file_changes=all_file_changes,
                    status="failed",
                    error="模型返回了空的 choices",
                )

            choice = choices[0]
            message = choice.get("message", {})
            content = message.get("content", "") or ""
            tool_calls = message.get("tool_calls", [])

            # Keep assistant response in conversation
            assistant_msg = {"role": "assistant", "content": content}
            if tool_calls:
                assistant_msg["tool_calls"] = tool_calls
                if message.get("reasoning_content"):
                    assistant_msg["reasoning_content"] = message["reasoning_content"]
            current_messages.append(assistant_msg)

            if tool_calls:
                for tc in tool_calls:
                    tc_id = tc.get("id", "")
                    fn = tc.get("function", {})
                    name = fn.get("name", "")
                    try:
                        args = providers.json.loads(fn.get("arguments", "{}"))
                    except Exception:
                        args = {}

                    denial = ""
                    if max_tool_calls is not None and len(all_tool_calls) >= max_tool_calls:
                        denial = "工具调用次数已达上限"
                    elif not allow_commands and name == "run_command":
                        denial = "本任务禁止运行命令"
                    if denial:
                        sandbox._emit("error", denial, detail=name, data={"name": name, "ok": False})
                        current_messages.append({
                            "role": "tool", "tool_call_id": tc_id, "name": name,
                            "content": providers.json.dumps({"ok": False, "error": denial}, ensure_ascii=False),
                        })
                        continue
                    all_tool_calls.append({"name": name, "args": args})

                    # Execute tool
                    # Check sandbox first
                    sandbox_tool_names = {"list_files", "read_file", "search_code", "git_diff", "write_file", "edit_file", "run_command"}
                    if name in sandbox_tool_names:
                        res = sandbox.execute_tool(name, args)
                        if name == "run_command":
                            all_commands.append({"command": args.get("command"), "exit_code": res.get("exit_code", 0)})
                        elif name in ("write_file", "edit_file"):
                            if bool(res.get("ok")):
                                all_file_changes.extend(sandbox.file_changes[-1:])
                    elif extra_tool_executor is not None:
                        try:
                            sandbox._emit("tool_call", f"调用工具: {name}", detail=str(args)[:200], data={"tool": name, "args": args})
                            res = extra_tool_executor(name, args)
                            sandbox._emit("tool_result", f"工具完成: {name}", detail=str(res)[:200], data={"tool": name, "ok": bool(res.get("ok"))})
                            if bool(res.get("ok")) and ("write" in name or "edit" in name or "path" in args):
                                # check file changes if applicable
                                pass
                        except Exception as ex:
                            res = {"ok": False, "error": str(ex)}
                            sandbox._emit("tool_result", f"工具失败: {name}", detail=str(ex), data={"tool": name, "ok": False})
                    else:
                        res = {"ok": False, "error": f"未知的工具: {name}"}

                    current_messages.append({
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "name": name,
                        "content": providers.json.dumps(res, ensure_ascii=False),
                    })
                if max_rounds >= 4 and round_idx == max_rounds - 2:
                    sandbox._emit(
                        "progress",
                        "接近工具调用轮次上限，提示模型收口",
                        detail=f"round={round_idx + 1}/{max_rounds}",
                    )
                    current_messages.append({
                        "role": "user",
                        "content": "提示：距离本次工具调用轮次上限仅剩 1 轮，请尽快停止继续零散检索，直接基于已收集的信息整理并输出完整结论。",
                    })
                continue

            # No tool calls: check before_finish_check
            if before_finish_check is not None:
                extra_prompt = before_finish_check()
                if extra_prompt:
                    current_messages.append({"role": "user", "content": extra_prompt})
                    continue

            return HarnessResult(
                ok=True,
                text=content,
                events=sandbox.events,
                tool_calls=all_tool_calls,
                commands=all_commands,
                file_changes=all_file_changes,
                status="done",
                metadata={"usage": total_usage, "tool_rounds": round_idx + 1, "engine": "builtin"},
            )

        if budget_reached:
            limit = f"工具调用次数上限（{max_tool_calls} 次）"
        sandbox._emit("progress", f"达到{limit}，正在汇总最终答复")
        current_messages.append({
            "role": "user",
            "content": f"已达到本次{limit}。现在不再提供任何工具，请严格基于以上已获取的真实结果，立即整理并输出完整、清晰的最终答复；若仍有未核实项请如实标注。"
        })
        try:
            resp = providers.complete(connection, api_key, list(current_messages), max_tokens, tools=None)
            usage = resp.get("usage")
            if isinstance(usage, dict):
                for k, v in usage.items():
                    if isinstance(v, (int, float)):
                        total_usage[k] = total_usage.get(k, 0) + int(v)
            choices = resp.get("choices", [])
            final_text = choices[0].get("message", {}).get("content", "") if choices else ""
            if final_text and final_text.strip():
                return HarnessResult(
                    ok=True,
                    text=final_text,
                    events=sandbox.events,
                    tool_calls=all_tool_calls,
                    commands=all_commands,
                    file_changes=all_file_changes,
                    status="done",
                    metadata={"usage": total_usage, "tool_rounds": round_idx if budget_reached else max_rounds,
                              "engine": "builtin", "reached_max_rounds": not budget_reached, "reached_tool_limit": budget_reached}
                )
        except Exception:
            pass

        return HarnessResult(
            ok=False,
            text="",
            events=sandbox.events,
            tool_calls=all_tool_calls,
            commands=all_commands,
            file_changes=all_file_changes,
            status="failed",
            error=f"达到{limit}后未收到最终答复",
        )
    except Exception as e:
        return HarnessResult(
            ok=False,
            events=sandbox.events,
            tool_calls=all_tool_calls,
            commands=all_commands,
            file_changes=all_file_changes,
            status="failed",
            error=str(e),
        )
