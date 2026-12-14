"""Strict parser for isolation evidence emitted by the local verifier."""

import json
import re


_MAX_BYTES = 8192
_NONCE_RE = re.compile(r"[0-9a-f]{32}\Z")
_VERSION_RE = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")
_TOOL_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}\Z")
_CHECK_NAMES = (
    "input_read",
    "input_readonly",
    "outside_hidden",
    "network_off",
    "no_privileges",
    "no_interop",
)


def _invalid():
    return ValueError("隔离验证结果格式无效")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _invalid()
        result[key] = value
    return result


def _reject_constant(_value):
    raise _invalid()


def parse_evidence(raw: bytes, nonce: str) -> dict:
    """Parse and validate one complete UTF-8 JSON evidence object.

    A valid result is data only; callers must make authorization decisions
    independently.
    """
    if not isinstance(raw, bytes) or len(raw) > _MAX_BYTES:
        raise _invalid()
    if not isinstance(nonce, str) or _NONCE_RE.fullmatch(nonce) is None:
        raise _invalid()

    try:
        text = raw.decode("utf-8", errors="strict")
        value = json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError):
        raise _invalid() from None

    if type(value) is not dict or set(value) != {"version", "nonce", "checks", "cli"}:
        raise _invalid()
    if type(value["version"]) is not int or value["version"] != 1:
        raise _invalid()
    if type(value["nonce"]) is not str or value["nonce"] != nonce:
        raise _invalid()

    checks = value["checks"]
    if type(checks) is not dict or set(checks) != set(_CHECK_NAMES):
        raise _invalid()
    if any(type(checks[name]) is not bool or checks[name] is not True for name in _CHECK_NAMES):
        raise _invalid()

    cli = value["cli"]
    if type(cli) is not dict or set(cli) != {"version", "tools", "context"}:
        raise _invalid()
    cli_version = cli["version"]
    if cli_version is not None and (
        type(cli_version) is not str or _VERSION_RE.fullmatch(cli_version) is None
    ):
        raise _invalid()
    tools = cli["tools"]
    if type(tools) is not list or len(tools) > 64:
        raise _invalid()
    if any(type(tool) is not str or _TOOL_RE.fullmatch(tool) is None for tool in tools):
        raise _invalid()
    if len(set(tools)) != len(tools):
        raise _invalid()
    if type(cli["context"]) is not str or cli["context"] not in {"unknown", "extra", "clean"}:
        raise _invalid()

    return value
