"""Signed, short-lived browser sessions for a shared classroom instance."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time


SESSION_COOKIE = "flowpilot_session"
SESSION_MAX_AGE = 7 * 24 * 60 * 60


class SharedAccess:
    def __init__(self, invite_code: str | None, session_secret: str | None):
        self.enabled = bool(invite_code)
        self._invite_digest: bytes | None = None
        self._session_secret: bytes | None = None
        if not self.enabled:
            return
        if len(invite_code) < 16:
            raise ValueError("FLOWPILOT_INVITE_CODE 至少需要 16 个字符。")
        if not session_secret or len(session_secret.encode("utf-8")) < 32:
            raise ValueError("共享模式需要至少 32 字节的 FLOWPILOT_SESSION_SECRET。")
        self._invite_digest = hashlib.sha256(invite_code.encode("utf-8")).digest()
        self._session_secret = session_secret.encode("utf-8")

    def valid_invite(self, candidate: str | None) -> bool:
        if not self._invite_digest or candidate is None:
            return False
        digest = hashlib.sha256(candidate.encode("utf-8")).digest()
        return hmac.compare_digest(digest, self._invite_digest)

    @staticmethod
    def password_hash(password: str, salt: bytes) -> bytes:
        return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)

    def issue(self, username: str, now: int | None = None) -> str:
        if not self._session_secret:
            raise RuntimeError("共享协作登录尚未启用。")
        payload = json.dumps(
            {"name": username, "exp": (int(time.time()) if now is None else now) + SESSION_MAX_AGE,
             "nonce": secrets.token_urlsafe(12)},
            separators=(",", ":"), ensure_ascii=False,
        ).encode("utf-8")
        body = base64.urlsafe_b64encode(payload).rstrip(b"=")
        signature = hmac.new(self._session_secret, body, hashlib.sha256).digest()
        return body.decode("ascii") + "." + base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")

    def username(self, token: str | None, now: int | None = None) -> str | None:
        if not self._session_secret or not token:
            return None
        try:
            encoded, signed = token.split(".", 1)
            body = encoded.encode("ascii")
            padding = b"=" * (-len(body) % 4)
            signature = base64.urlsafe_b64decode(signed + "=" * (-len(signed) % 4))
            expected = hmac.new(self._session_secret, body, hashlib.sha256).digest()
            if not hmac.compare_digest(signature, expected):
                return None
            payload = json.loads(base64.urlsafe_b64decode(body + padding))
            current_time = int(time.time()) if now is None else now
            if not isinstance(payload.get("name"), str) or int(payload.get("exp", 0)) <= current_time:
                return None
            return payload["name"]
        except (ValueError, TypeError, UnicodeError, json.JSONDecodeError):
            return None

