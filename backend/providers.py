"""Stateless, safety-checked provider clients."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
from typing import AsyncIterator, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, field_validator

REQUEST_TIMEOUT = 90.0
MAX_RESPONSE_BYTES = 10 * 1024 * 1024


def estimate_tokens(text: str) -> int:
    """粗略估算 token 数：CJK 及全角标点按 1 字 1 token，其余按 4 字符 1 token。"""
    if not text:
        return 0
    cjk = 0
    other = 0
    for ch in text:
        code = ord(ch)
        if (0x2E80 <= code <= 0x9FFF) or (0xF900 <= code <= 0xFAFF) or (0xFF00 <= code <= 0xFFEF):
            cjk += 1
        elif not ch.isspace():
            other += 1
    return cjk + (other + 3) // 4


class ProviderError(ValueError):
    """Safe error suitable for showing to the user."""


class Connection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protocol: Literal["openai", "anthropic"]
    base_url: str
    model: str = ""
    reasoning_effort: str | None = None

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        _parse_base_url(value)
        return value.rstrip("/")


def _parse_base_url(value: str) -> tuple[str, str]:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ProviderError("服务地址无效，请使用有效的公网 HTTPS 地址。")
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        _ = parsed.port
        if (parsed.scheme != "https" or not host or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment
                or parsed.netloc.endswith(":")):
            raise ValueError
        host = host.rstrip(".").encode("idna").decode("ascii")
        try:
            address = ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            if "." not in host or re.fullmatch(r"[0-9.]+", host):
                raise ValueError
            if any(not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                   for label in host.split(".")):
                raise ValueError
        else:
            if not address.is_global:
                raise ValueError
        return host, parsed.path.rstrip("/")
    except (ValueError, UnicodeError):
        raise ProviderError("服务地址无效或不安全，请使用有效的公网 HTTPS 地址。") from None


def _request_url(connection: Connection, endpoint: str) -> str:
    host, path = _parse_base_url(connection.base_url)
    try:
        resolved = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        addresses = {ipaddress.ip_address(row[4][0]) for row in resolved}
        if not addresses or any(not address.is_global for address in addresses):
            raise ProviderError("服务域名解析到非公网地址，已拒绝连接。")
    except ProviderError:
        raise
    except (OSError, ValueError):
        raise ProviderError("无法安全解析服务域名，请检查服务地址。") from None
    return f"https://{urlsplit(connection.base_url).netloc}{path}/{endpoint}"


def _check_key(api_key: str) -> None:
    if not isinstance(api_key, str) or not api_key.strip() or "\r" in api_key or "\n" in api_key:
        raise ProviderError("请提供有效的 API 密钥。")


def _headers(connection: Connection, api_key: str) -> dict[str, str]:
    if connection.protocol == "openai":
        return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    return {"x-api-key": api_key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"}


def _clean_json_fence(value: str) -> str:
    match = re.fullmatch(r"```(?:json)?\s*([\s\S]*?)\s*```", value.strip(), re.IGNORECASE)
    return match.group(1).strip() if match else value.strip()


def _post(connection: Connection, api_key: str, endpoint: str, body: dict,
          *, anthropic: bool = False, json_mode: bool = False) -> dict:
    url = _request_url(connection, endpoint)
    headers = _headers(connection, api_key)
    response = httpx.post(url, headers=headers, json=body, timeout=REQUEST_TIMEOUT, follow_redirects=False)
    if response.status_code in (400, 422) and not anthropic:
        retry_bodies = []
        base_body = dict(body)
        if "enable_thinking" in base_body or "thinking" in base_body:
            base_body.pop("enable_thinking", None)
            base_body.pop("thinking", None)
            retry_bodies.append(dict(base_body))
        if "response_format" in base_body:
            b2 = dict(base_body)
            b2.pop("response_format", None)
            messages = [dict(m) for m in b2.get("messages", [])]
            has_system = False
            for m in messages:
                if m.get("role") == "system":
                    m["content"] = (m.get("content", "") + "\n\n请只返回合法的 JSON 对象。").strip()
                    has_system = True
                    break
            if not has_system:
                messages.insert(0, {"role": "system", "content": "请只返回合法的 JSON 对象。"})
            b2["messages"] = messages
            retry_bodies.append(b2)

        for rb in retry_bodies:
            resp = httpx.post(url, headers=headers, json=rb, timeout=REQUEST_TIMEOUT, follow_redirects=False)
            if resp.status_code not in (400, 422):
                response = resp
                break

    response.raise_for_status()
    return _decode_completion(response.content, anthropic, json_mode)


def _decode_completion(content: bytes, anthropic: bool, json_mode: bool) -> dict:
    if len(content) > MAX_RESPONSE_BYTES:
        raise ProviderError("服务返回内容过大，无法处理。")
    try:
        data = json.loads(content)
        if not isinstance(data, dict):
            raise ValueError
        if anthropic:
            blocks = data.get("content")
            if not isinstance(blocks, list):
                raise ValueError
            text = "".join(block["text"] for block in blocks if isinstance(block, dict)
                           and block.get("type") == "text" and isinstance(block.get("text"), str))
            
            tool_calls = []
            for block in blocks:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    tool_calls.append({
                        "id": block.get("id"),
                        "type": "function",
                        "function": {
                            "name": block.get("name"),
                            "arguments": json.dumps(block.get("input", {}), ensure_ascii=False),
                        }
                    })

            if not text and not tool_calls:
                raise ValueError

            if json_mode and text:
                text = _clean_json_fence(text)
                try:
                    json.loads(text)
                except (json.JSONDecodeError, TypeError):
                    if data.get("stop_reason") not in ("max_tokens", "length"):
                        raise

            msg_dict: dict[str, Any] = {"role": "assistant", "content": text}
            if tool_calls:
                msg_dict["tool_calls"] = tool_calls

            return {"id": data.get("id"), "object": "chat.completion", "model": data.get("model", ""),
                    "choices": [{"index": 0, "message": msg_dict,
                                 "finish_reason": data.get("stop_reason")}],
                    "usage": data.get("usage", {})}
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ValueError
        message = choices[0].get("message")
        finish_reason = choices[0].get("finish_reason")
        if isinstance(message, dict) and message.get("content") is None and finish_reason is not None:
            message["content"] = ""
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise ValueError
        return data
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ProviderError("服务返回的数据格式无法识别。") from None


def list_models(connection: Connection, api_key: str) -> list[str]:
    _check_key(api_key)
    response = httpx.get(_request_url(connection, "models"), headers=_headers(connection, api_key),
                         timeout=REQUEST_TIMEOUT, follow_redirects=False)
    response.raise_for_status()
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise ProviderError("服务返回内容过大，无法处理。")
    try:
        entries = response.json()["data"]
        if not isinstance(entries, list) or any(not isinstance(item, dict) or not isinstance(item.get("id"), str)
                                                for item in entries):
            raise ValueError
        return [item["id"] for item in entries]
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ProviderError("服务返回的模型列表格式无法识别。") from None


def _completion_request(connection, api_key, messages, max_tokens, options):
    _check_key(api_key)
    if not connection.model.strip():
        raise ProviderError("请先选择要使用的模型。")
    
    # Inject reasoning_effort if valid and protocol is openai
    req_options = dict(options)
    if connection.protocol == "openai" and connection.reasoning_effort in ("low", "medium", "high"):
        req_options["reasoning_effort"] = connection.reasoning_effort

    if connection.protocol == "openai":
        token_field = "max_completion_tokens" if urlsplit(connection.base_url).hostname == "api.openai.com" else "max_tokens"
        body = {"model": connection.model, "messages": messages, token_field: max_tokens, "stream": False, **req_options}
        hostname = urlsplit(connection.base_url).hostname or ""
        path = urlsplit(connection.base_url).path
        if (hostname.endswith(".maas.aliyuncs.com") and connection.model == "deepseek-v4.1-flash"
                and connection.reasoning_effort in ("low", "high", "max")):
            body.update(enable_thinking=True, reasoning_effort=connection.reasoning_effort)
        elif hostname == "api.deepseek.com":
            body["thinking"] = {"type": "disabled"}
        elif (hostname.endswith("aliyuncs.com") or hostname.endswith("qianwenaiapi.com") or "/compatible-mode" in path) and "enable_thinking" not in req_options:
            body["enable_thinking"] = False
        return "chat/completions", body, False

    # Anthropic protocol support for tools & messages conversion
    anthropic_tools = None
    tools_arg = req_options.pop("tools", None)
    if tools_arg and isinstance(tools_arg, list):
        anthropic_tools = []
        for t in tools_arg:
            if isinstance(t, dict) and t.get("type") == "function":
                fn = t.get("function", {})
                anthropic_tools.append({
                    "name": fn.get("name"),
                    "description": fn.get("description", ""),
                    "input_schema": fn.get("parameters", {"type": "object", "properties": {}}),
                })
    req_options.pop("tool_choice", None)

    system = [message["content"] for message in messages if message.get("role") == "system"]
    
    converted_messages = []
    for m in messages:
        role = m.get("role")
        if role == "system":
            continue
        if role == "assistant":
            content_blocks = []
            txt = m.get("content")
            if txt:
                content_blocks.append({"type": "text", "text": txt})
            tool_calls = m.get("tool_calls")
            if tool_calls and isinstance(tool_calls, list):
                for tc in tool_calls:
                    fn = tc.get("function", {})
                    name = fn.get("name")
                    try:
                        args = json.loads(fn.get("arguments", "{}"))
                    except Exception:
                        args = {}
                    content_blocks.append({
                        "type": "tool_use",
                        "id": tc.get("id", f"call_{__import__('uuid').uuid4().hex[:8]}"),
                        "name": name,
                        "input": args,
                    })
            if content_blocks:
                converted_messages.append({"role": "assistant", "content": content_blocks})
            else:
                converted_messages.append({"role": "assistant", "content": ""})
        elif role == "tool":
            # Anthropic expects tool results as user messages with tool_result blocks
            tool_call_id = m.get("tool_call_id")
            content_str = m.get("content", "")
            converted_messages.append({
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_call_id,
                        "content": content_str,
                    }
                ]
            })
        else:
            converted_messages.append({"role": role, "content": m.get("content", "")})

    body = {"model": connection.model, "messages": converted_messages, "max_tokens": max_tokens, **req_options}
    if anthropic_tools:
        body["tools"] = anthropic_tools
    if system:
        body["system"] = "\n\n".join(system)

    response_format = body.pop("response_format", None)
    json_mode = bool(response_format and response_format.get("type") == "json_object")
    if json_mode:
        body["system"] = (body.get("system", "") + "\n\n只返回合法 JSON，不要添加解释；输出必须是 JSON 对象。").strip()
    return "messages", body, json_mode


def complete(connection: Connection, api_key: str, messages: list[dict], max_tokens: int, **options) -> dict:
    endpoint, body, json_mode = _completion_request(connection, api_key, messages, max_tokens, options)
    return _post(connection, api_key, endpoint, body, anthropic=connection.protocol == "anthropic", json_mode=json_mode)


def _stream_event(event: bytes, anthropic: bool) -> tuple[str, bool]:
    """Extract only visible text, ignoring keepalives, usage and reasoning."""
    try:
        lines = event.decode("utf-8").splitlines()
        payload = "\n".join(line[5:].lstrip() for line in lines if line.startswith("data:"))
        if not payload:
            return "", False
        if payload == "[DONE]":
            return "", True
        data = json.loads(payload)
        if "error" in data or data.get("type") == "error":
            raise ProviderError("服务流式请求失败。")
        if anthropic:
            kind = data.get("type") or next((line[6:].strip() for line in lines if line.startswith("event:")), "")
            if kind != "content_block_delta":
                return "", kind == "message_stop"
            delta = data["delta"]
            return (delta["text"] if delta.get("type") == "text_delta" else ""), False
        if data.get("choices") == [] and "usage" in data:
            return "", False
        choice = data["choices"][0]
        return choice.get("delta", {}).get("content") or "", choice.get("finish_reason") is not None
    except ProviderError:
        raise
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        raise ProviderError("服务返回的数据格式无法识别。") from None


async def stream_text(connection: Connection, api_key: str, messages: list[dict], max_tokens: int,
                      **options) -> AsyncIterator[str]:
    endpoint, body, json_mode = _completion_request(connection, api_key, messages, max_tokens, options)
    body["stream"] = True
    anthropic = connection.protocol == "anthropic"
    # The DNS safety check can block, so keep it off the desktop server's event loop.
    url = await asyncio.to_thread(_request_url, connection, endpoint)
    pending = bytearray()
    total = 0
    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT, follow_redirects=False) as client:
        async with client.stream("POST", url, headers=_headers(connection, api_key), json=body) as response:
            response.raise_for_status()
            single = response.headers.get("content-type", "").lower().startswith("application/json")
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > MAX_RESPONSE_BYTES:
                    raise ProviderError("服务返回内容过大，无法处理。")
                pending.extend(chunk)
                if single:
                    continue
                while match := re.search(rb"\r?\n\r?\n", pending):
                    text, done = _stream_event(bytes(pending[:match.start()]), anthropic)
                    del pending[:match.end()]
                    if not isinstance(text, str):
                        raise ProviderError("服务返回的数据格式无法识别。")
                    if text:
                        yield text
                    if done:
                        return
            if single:
                result = _decode_completion(bytes(pending), anthropic, json_mode)
                yield result["choices"][0]["message"]["content"]
                return
            if pending.strip():
                text, done = _stream_event(bytes(pending), anthropic)
                if text and isinstance(text, str):
                    yield text
                if done:
                    return
            raise ProviderError("服务流式响应意外结束。")
