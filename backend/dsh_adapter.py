"""DeepSeek Harness (dsh) profile overlays used by FlowPilot."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Iterable


DSH_EXECUTOR_ID = "dsh"
DEFAULT_MODEL = "deepseek-flash"
DEFAULT_PROVIDER = "deepseek-official"
MCP_TOOL_TIMEOUT_MS = 330_000


def _yaml_string(value: object) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def _write_overlay(content: str, *, prefix: str) -> str:
    fd, path = tempfile.mkstemp(suffix=".yml", prefix=prefix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path


def detect_provider(dsh_home: str = "") -> str:
    """Read the provider the user's headless profile currently selects."""
    home = Path(dsh_home or os.environ.get("DSH_HOME") or Path.home() / ".dsh")
    for path in (
        home / "profiles" / "headless" / "cordis.patch.yml",
        home / "cordis.patch.yml",
    ):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        match = re.search(
            r"(?im)^[ \t]*-[ \t]*id:[ \t]*agent-default-model[ \t]*\r?\n"
            r"(?P<body>(?:[ \t]+[^\n]*(?:\n|$))*)",
            text,
        )
        if not match:
            continue
        provider = re.search(
            r"(?im)^[ \t]*provider:[ \t]*['\"]?([A-Za-z0-9_.-]+)",
            match.group("body"),
        )
        if provider:
            return provider.group(1)
    return DEFAULT_PROVIDER


def invocation_overlay_text(
    model: str = "",
    reasoning_effort: str = "",
    *,
    provider: str = "",
    enable_stored_credentials: bool = True,
) -> str:
    """Return a per-invocation overlay with stored credentials and optional model."""
    selected_model = str(model or "").strip()
    effort = str(reasoning_effort or "").strip()
    lines: list[str] = []
    disabled = "false" if enable_stored_credentials else "true"
    lines.extend([
        "- id: credentials",
        f"  disabled: {disabled}",
        "- id: authorization",
        f"  disabled: {disabled}",
        "- id: deepseek-account",
        f"  disabled: {disabled}",
    ])
    if selected_model or effort:
        selected_provider = str(provider or "").strip() or detect_provider()
        lines.extend([
            "- id: agent-default-model",
            "  config:",
            f"    provider: {_yaml_string(selected_provider)}",
            f"    model: {_yaml_string(selected_model or DEFAULT_MODEL)}",
        ])
        if effort:
            lines.append(f"    reasoningEffort: {_yaml_string(effort)}")
    return "\n".join(lines) + "\n"


def create_invocation_overlay(
    model: str = "",
    reasoning_effort: str = "",
    *,
    provider: str = "",
    enable_stored_credentials: bool = True,
) -> str:
    return _write_overlay(
        invocation_overlay_text(
            model,
            reasoning_effort,
            provider=provider,
            enable_stored_credentials=enable_stored_credentials,
        ),
        prefix="flowpilot_dsh_invoke_",
    )


def mcp_overlay_text(
    *,
    server_name: str,
    command: str,
    args: Iterable[str],
    env: dict[str, str] | None = None,
    tool_call_timeout_ms: int = MCP_TOOL_TIMEOUT_MS,
) -> str:
    lines = [
        "- insert:",
        "    - id: flowpilot-mcp",
        "      name: \"@deepseek-ai/dsh-mcp-client\"",
        "      config:",
        f"        serverName: {_yaml_string(server_name)}",
        "        transport: stdio",
        f"        command: {_yaml_string(command)}",
        "        args:",
        *[f"          - {_yaml_string(arg)}" for arg in args],
    ]
    clean_env = {str(key): str(value) for key, value in (env or {}).items() if str(key).strip()}
    if clean_env:
        lines.append("        env:")
        lines.extend(
            f"          {key}: {_yaml_string(value)}"
            for key, value in clean_env.items()
        )
    lines.extend([
        "        failOnStartupError: true",
        "        startupTimeoutMs: 30000",
        f"        toolCallTimeoutMs: {int(tool_call_timeout_ms)}",
    ])
    return "\n".join(lines) + "\n"


def create_mcp_overlay(
    *,
    server_name: str,
    command: str,
    args: Iterable[str],
    env: dict[str, str] | None = None,
) -> str:
    return _write_overlay(
        mcp_overlay_text(server_name=server_name, command=command, args=args, env=env),
        prefix="flowpilot_dsh_mcp_",
    )
