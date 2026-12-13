"""Stateless, safety-checked provider clients."""

from __future__ import annotations

import ipaddress
import json
import re
import socket
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, field_validator

REQUEST_TIMEOUT = 30.0
MAX_RESPONSE_BYTES = 10 * 1024 * 1024


class ProviderError(ValueError):
    """Safe error suitable for showing to the user."""


class Connection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protocol: Literal["openai", "anthropic"]
    base_url: str
    model: str = ""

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
    response = httpx.post(_request_url(connection, endpoint), headers=_headers(connection, api_key),
                          json=body, timeout=REQUEST_TIMEOUT, follow_redirects=False)
    response.raise_for_status()
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise ProviderError("服务返回内容过大，无法处理。")
    try:
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError
        if anthropic:
            blocks = data.get("content")
            if not isinstance(blocks, list):
                raise ValueError
            text = "".join(block["text"] for block in blocks if isinstance(block, dict)
                           and block.get("type") == "text" and isinstance(block.get("text"), str))
            if not text:
                raise ValueError
            if json_mode:
                text = _clean_json_fence(text)
                json.loads(text)
            return {"id": data.get("id"), "object": "chat.completion", "model": data.get("model", ""),
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                                 "finish_reason": data.get("stop_reason")}],
                    "usage": data.get("usage", {})}
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ValueError
        message = choices[0].get("message")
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


def complete(connection: Connection, api_key: str, messages: list[dict], max_tokens: int, **options) -> dict:
    _check_key(api_key)
    if not connection.model.strip():
        raise ProviderError("请先选择要使用的模型。")
    if connection.protocol == "openai":
        token_field = "max_completion_tokens" if urlsplit(connection.base_url).hostname == "api.openai.com" else "max_tokens"
        body = {"model": connection.model, "messages": messages, token_field: max_tokens, "stream": False, **options}
        if urlsplit(connection.base_url).hostname == "api.deepseek.com":
            body["thinking"] = {"type": "disabled"}
        return _post(connection, api_key, "chat/completions", body)

    system = [message["content"] for message in messages if message.get("role") == "system"]
    conversation = [{"role": message.get("role"), "content": message.get("content")}
                    for message in messages if message.get("role") != "system"]
    body = {"model": connection.model, "messages": conversation, "max_tokens": max_tokens, **options}
    if system:
        body["system"] = "\n\n".join(system)
    response_format = body.pop("response_format", None)
    json_mode = bool(response_format and response_format.get("type") == "json_object")
    if json_mode:
        body["system"] = (body.get("system", "") + "\n\n只返回合法 JSON，不要添加解释；输出必须是 JSON 对象。").strip()
    return _post(connection, api_key, "messages", body, anthropic=True, json_mode=json_mode)
