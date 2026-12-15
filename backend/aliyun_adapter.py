"""Single request adapter for the fixed Aliyun compatible-mode endpoint."""

from __future__ import annotations

import hashlib
import json
import sqlite3

import httpx

import key_store
import providers

DESTINATION = "https://maas.qianwenaiapi.com/compatible-mode/v1"
REQUEST_URL = DESTINATION + "/chat/completions"
_TIMEOUT = 90.0
_MAX_RESPONSE_BYTES = 10 * 1024 * 1024
_USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens")


class AliyunError(RuntimeError):
    """Safe, non-secret adapter failure."""


def _profile(conn: sqlite3.Connection):
    try:
        row = conn.execute("SELECT profiles FROM model_settings WHERE id=1").fetchone()
        if row is None:
            return None
        settings = json.loads(row[0])
        if not isinstance(settings, dict) or not isinstance(settings.get("profiles"), list):
            return None
        matches = [p for p in settings["profiles"] if isinstance(p, dict) and p.get("name") == "aliyun"]
        if len(matches) != 1:
            return None
        p = matches[0]
        if (not isinstance(p.get("id"), str) or not p["id"] or p.get("protocol") != "openai"
                or p.get("base_url") != DESTINATION or not isinstance(p.get("model"), str)
                or not p["model"]):
            return None
        return p
    except (sqlite3.Error, ValueError, TypeError, KeyError):
        return None


def _key_binding(conn: sqlite3.Connection, profile: dict):
    try:
        row = conn.execute("SELECT id,token,protocol,base_url FROM api_keys WHERE id=?", (profile["id"],)).fetchone()
    except sqlite3.Error:
        return None
    if row is None or row[0] != profile["id"] or row[2] != "openai" or row[3] != DESTINATION:
        return None
    return row[1] if isinstance(row[1], str) and row[1] else None


def _fingerprint(profile: dict, token: str) -> str:
    material = json.dumps([profile["id"], DESTINATION, profile["model"], token],
                          ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def probe(conn: sqlite3.Connection) -> dict:
    profile = _profile(conn)
    if profile is None:
        return {"ready": False, "model": "", "destination": DESTINATION,
                "reason": "未找到唯一且有效的已保存 aliyun 配置。", "fingerprint": ""}
    token = _key_binding(conn, profile)
    valid = token is not None
    return {"ready": valid, "model": profile["model"], "destination": DESTINATION,
            "reason": "已就绪。" if valid else "密钥引用未绑定到此配置。",
            "fingerprint": _fingerprint(profile, token) if valid else ""}


def _validate_body(body: dict, model: str) -> None:
    if not isinstance(body, dict) or set(body) != {
        "model", "messages", "max_tokens", "stream", "enable_thinking", "response_format"
    }:
        raise AliyunError("请求格式不符合安全要求。")
    messages = body.get("messages")
    if (body.get("model") != model or type(body.get("max_tokens")) is not int or body["max_tokens"] != 1600
            or body.get("stream") is not False or body.get("enable_thinking") is not False
            or body.get("response_format") != {"type": "json_object"}
            or not isinstance(messages, list) or len(messages) != 2):
        raise AliyunError("请求格式不符合安全要求。")
    for message, role in zip(messages, ("system", "user")):
        if (not isinstance(message, dict) or set(message) != {"role", "content"} or message.get("role") != role
                or not isinstance(message.get("content"), str) or not message["content"]
                or any(ord(ch) < 32 and ch not in "\n\r\t" for ch in message["content"])):
            raise AliyunError("请求消息必须是 system 和 user 纯文本。")


def execute(conn: sqlite3.Connection, expected_fingerprint: str, body: dict) -> tuple[str, dict | None]:
    profile = _profile(conn)
    token = _key_binding(conn, profile) if profile is not None else None
    if (profile is None or token is None or not isinstance(expected_fingerprint, str)
            or _fingerprint(profile, token) != expected_fingerprint):
        raise AliyunError("已保存配置已变化，请重新检查。")
    status = probe(conn)
    if not status["ready"] or status["fingerprint"] != expected_fingerprint:
        raise AliyunError("密钥引用与已保存配置不匹配。")
    _validate_body(body, profile["model"])
    connection = providers.Connection(protocol="openai", base_url=DESTINATION, model=profile["model"])
    try:
        api_key = key_store.resolve(conn, token, connection)
        providers._check_key(api_key)
        url = providers._request_url(connection, "chat/completions")
        response = httpx.post(url, headers=providers._headers(connection, api_key), json=body,
                              timeout=_TIMEOUT, follow_redirects=False, trust_env=False)
        response.raise_for_status()
        if len(response.content) > _MAX_RESPONSE_BYTES:
            raise AliyunError("服务响应过大，已拒绝处理。")
        data = response.json()
        choice = data["choices"][0]
        message = choice["message"]
        raw = message["content"]
        if isinstance(raw, str):
            raw = raw.strip()
            if raw.startswith("```"):
                lines = raw.splitlines()
                if lines and lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].strip() == "```":
                    lines = lines[:-1]
                raw = "\n".join(lines).strip()
        if (not isinstance(data, dict) or data.get("model") != profile["model"] or not isinstance(raw, str)
                or choice.get("finish_reason") != "stop" or message.get("tool_calls")
                or message.get("function_call") or message.get("refusal")):
            raise AliyunError("服务响应模型不符、含工具调用或未完整结束。")
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise AliyunError("服务响应不是有效的 JSON 对象。")
        usage_data = data.get("usage")
        usage = ({name: usage_data[name] for name in _USAGE_FIELDS
                  if type(usage_data.get(name)) is int and usage_data[name] >= 0}
                 if isinstance(usage_data, dict) else {})
        return raw, usage or None
    except httpx.TimeoutException:
        raise AliyunError("阿里云请求超时，未重试。")
    except httpx.HTTPStatusError as exc:
        raise AliyunError(f"阿里云接口返回 HTTP {exc.response.status_code}，未重试。")
    except httpx.RequestError:
        raise AliyunError("阿里云网络连接失败，未重试。")
    except json.JSONDecodeError:
        raise AliyunError("服务响应不是有效的 JSON 对象，未重试。")
    except AliyunError:
        raise
    except Exception:
        raise AliyunError("阿里云单次请求失败或响应无效；未重试。") from None
