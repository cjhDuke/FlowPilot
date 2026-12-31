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
OFFICIAL_MODELS = ("deepseek-flash", "deepseek-v4-pro")
MCP_TOOL_TIMEOUT_MS = 330_000
SECRET_PROVIDER_KEYS = {
    "apikey",
    "authorization",
    "accesstoken",
    "authtoken",
    "password",
    "secret",
    "token",
    "xapikey",
}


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


def _home(dsh_home: str = "") -> Path:
    return Path(
        dsh_home or os.environ.get("DSH_HOME") or Path.home() / ".dsh"
    ).expanduser()


def _config_paths(dsh_home: str = "") -> list[tuple[Path, bool]]:
    """Return patch files in precedence order and whether headless must inject them."""
    home = _home(dsh_home)
    paths: list[tuple[Path, bool]] = []

    def add(path: Path, inject: bool) -> None:
        if path.is_file() and all(existing != path for existing, _ in paths):
            paths.append((path, inject))

    add(home / "profiles" / "headless" / "cordis.patch.yml", False)
    add(home / "cordis.patch.yml", False)
    profiles = home / "profiles"
    for name in ("desktop", "web", "tui"):
        add(profiles / name / "cordis.patch.yml", True)
    try:
        children = sorted(
            (item for item in profiles.iterdir() if item.is_dir()),
            key=lambda item: item.name.casefold(),
        )
    except OSError:
        children = []
    for child in children:
        add(child / "cordis.patch.yml", True)
    return paths


def _dev_sample_path() -> Path | None:
    if os.environ.get("FLOWPILOT_DEV_SAMPLES") != "1":
        return None
    path = (
        Path(__file__).resolve().parent
        / "fixtures"
        / "dsh_custom_models"
        / "cordis.patch.yml"
    )
    return path if path.is_file() else None


def _yaml_scalar(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if text[0] in ("'", '"'):
        quote = text[0]
        end = text.find(quote, 1)
        candidate = text[1:end] if end > 0 else text[1:]
        if quote == '"':
            try:
                parsed = json.loads(f'\"{candidate}\"')
                return str(parsed)
            except (TypeError, ValueError):
                return candidate
        return candidate.replace("''", "'")
    return re.split(r"\s+#", text, maxsplit=1)[0].strip()


def _entry_id(lines: list[str]) -> str:
    for line in lines[:4]:
        stripped = line.strip()
        if stripped.startswith("-"):
            stripped = stripped[1:].strip()
        if stripped.startswith("id:"):
            return _yaml_scalar(stripped.split(":", 1)[1])
    return ""


def _patch_entries(text: str) -> list[list[str]]:
    entries: list[list[str]] = []
    current: list[str] | None = None
    for line in str(text or "").splitlines():
        if re.match(r"^-\s+", line):
            if current is not None:
                entries.append(current)
            current = [line]
        elif current is not None:
            current.append(line)
    if current is not None:
        entries.append(current)
    return entries


def _block_scalar(lines: list[str], key: str) -> str:
    pattern = re.compile(rf"^\s*{re.escape(key)}:\s*(.+?)\s*$")
    for line in lines:
        match = pattern.match(line)
        if match:
            return _yaml_scalar(match.group(1))
    return ""


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _provider_models(lines: list[str]) -> list[str]:
    models_index = -1
    models_indent = 0
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if re.match(r"^models:\s*$", stripped):
            models_index = index
            models_indent = _indent(line)
            break
    if models_index < 0:
        return []

    def parse_item(item: dict, content: str) -> None:
        if content.startswith("id:"):
            item["id"] = _yaml_scalar(content.split(":", 1)[1])
        elif content.startswith("name:"):
            item["name"] = _yaml_scalar(content.split(":", 1)[1])
        elif ":" not in content:
            item["plain"] = _yaml_scalar(content)
        else:
            shorthand = re.search(r"\b(?:id|name)\s*:\s*([^,}]+)", content)
            if shorthand:
                item["id"] = _yaml_scalar(shorthand.group(1))

    models: list[str] = []
    items: list[dict] = []
    current: dict | None = None
    current_indent = 0
    list_mode = False
    for line in lines[models_index + 1:]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = _indent(line)
        if indent <= models_indent:
            break
        content = stripped[1:].strip() if stripped.startswith("-") else stripped
        if stripped.startswith("-"):
            if current is not None:
                items.append(current)
            list_mode = True
            current_indent = indent
            current = {"id": "", "name": "", "plain": ""}
            parse_item(current, content)
            continue
        if current is not None and indent > current_indent:
            parse_item(current, content)
            continue
        if not list_mode and content.endswith(":"):
            name = _yaml_scalar(content[:-1])
            if name:
                models.append(name)
    if current is not None:
        items.append(current)
    for item in items:
        name = item.get("id") or item.get("plain") or item.get("name") or ""
        if name:
            models.append(name)
    return list(dict.fromkeys(models))


def _provider_specs(entry: list[str]) -> dict[str, dict]:
    providers: dict[str, dict] = {}
    providers_index = -1
    providers_indent = 0
    for index, line in enumerate(entry):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if re.match(r"^providers:\s*$", stripped):
            providers_index = index
            providers_indent = _indent(line)
            break
    if providers_index < 0:
        return providers

    child_indent: int | None = None
    starts: list[tuple[int, str]] = []
    for index in range(providers_index + 1, len(entry)):
        line = entry[index]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = _indent(line)
        if indent <= providers_indent:
            break
        if child_indent is None:
            child_indent = indent
        if indent < child_indent:
            break
        if indent == child_indent and not stripped.startswith("-") and ":" in stripped:
            name = _yaml_scalar(stripped.split(":", 1)[0])
            if name:
                starts.append((index, name))

    for position, (start, name) in enumerate(starts):
        end = starts[position + 1][0] if position + 1 < len(starts) else len(entry)
        block = []
        for line in entry[start:end]:
            if not line.strip():
                continue
            if line.startswith(" " * (child_indent or 0)):
                block.append(line[(child_indent or 0):])
            else:
                block.append(line.lstrip())
        providers[name] = {
            "lines": block,
            "models": _provider_models(block),
        }
    return providers


def load_model_catalog(dsh_home: str = "") -> dict:
    """Read DSH default model and custom provider catalogs without exposing secrets."""
    catalog = {
        "default_model": "",
        "default_provider": "",
        "models": [],
        "providers": {},
        "model_providers": {},
    }
    paths = _config_paths(dsh_home)
    sample_path = _dev_sample_path()
    if sample_path and all(existing != sample_path for existing, _ in paths):
        paths.append((sample_path, True))
    for path, inject in paths:
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        for entry in _patch_entries(text):
            entry_id = _entry_id(entry)
            if entry_id == "agent-default-model":
                if not catalog["default_provider"]:
                    catalog["default_provider"] = _block_scalar(entry, "provider")
                if not catalog["default_model"]:
                    catalog["default_model"] = _block_scalar(entry, "model")
            elif entry_id == "llm-pi-ai":
                for name, spec in _provider_specs(entry).items():
                    if name in catalog["providers"]:
                        continue
                    catalog["providers"][name] = {**spec, "inject": inject}

    catalog["default_provider"] = (
        catalog["default_provider"] or DEFAULT_PROVIDER
    )
    for name, spec in catalog["providers"].items():
        for model in spec.get("models") or []:
            catalog["model_providers"].setdefault(model, name)
    if catalog["default_model"]:
        catalog["model_providers"].setdefault(
            catalog["default_model"], catalog["default_provider"],
        )

    default_model = catalog["default_model"] or DEFAULT_MODEL
    models: list[str] = []
    for model in [default_model]:
        if model and model not in models:
            models.append(model)
    for spec in catalog["providers"].values():
        for model in spec.get("models") or []:
            if model not in models:
                models.append(model)
    for model in OFFICIAL_MODELS:
        if model not in models:
            models.append(model)
    catalog["default_model"] = default_model
    catalog["models"] = models
    return catalog


def discover_models(dsh_home: str = "") -> list[str]:
    return list(load_model_catalog(dsh_home).get("models") or [])


def default_model(dsh_home: str = "") -> str:
    return str(load_model_catalog(dsh_home).get("default_model") or DEFAULT_MODEL)


def detect_provider(dsh_home: str = "") -> str:
    """Read the provider selected by the user's DSH profile patches."""
    return str(load_model_catalog(dsh_home).get("default_provider") or DEFAULT_PROVIDER)


def _resolve_provider(model: str, catalog: dict, explicit: str = "") -> str:
    chosen = str(explicit or "").strip()
    if chosen:
        return chosen
    selected_model = str(model or "").strip() or str(catalog.get("default_model") or "")
    mapped = (catalog.get("model_providers") or {}).get(selected_model)
    if mapped:
        return str(mapped)
    fallback = str(catalog.get("default_provider") or DEFAULT_PROVIDER)
    fallback_spec = (catalog.get("providers") or {}).get(fallback)
    if (
        fallback_spec is not None
        and selected_model in OFFICIAL_MODELS
        and selected_model not in (fallback_spec.get("models") or [])
    ):
        return DEFAULT_PROVIDER
    return fallback


def _secret_provider_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or ":" not in stripped:
        return False
    key = stripped
    if key.startswith("-"):
        key = key[1:].strip()
    key = key.split(":", 1)[0].strip().strip("'\"")
    normalized = re.sub(r"[-_\s]", "", key).casefold()
    return normalized in SECRET_PROVIDER_KEYS


def _provider_overlay_lines(provider: str, catalog: dict) -> list[str]:
    selected = (catalog.get("providers") or {}).get(provider) or {}
    if not selected or not selected.get("inject"):
        return []
    chosen: list[tuple[str, dict]] = [
        (name, spec)
        for name, spec in (catalog.get("providers") or {}).items()
        if not spec.get("inject")
    ]
    chosen.append((provider, selected))
    lines = ["- id: llm-pi-ai", "  config:", "    providers:"]
    for name, spec in chosen:
        for raw in spec.get("lines") or []:
            if not raw.strip() or _secret_provider_line(raw):
                continue
            lines.append("      " + raw)
    return lines


def invocation_overlay_text(
    model: str = "",
    reasoning_effort: str = "",
    *,
    provider: str = "",
    enable_stored_credentials: bool = True,
) -> str:
    """Return a per-invocation overlay with stored credentials, model and provider."""
    catalog = load_model_catalog()
    selected_model = str(model or "").strip() or str(catalog.get("default_model") or DEFAULT_MODEL)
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
    selected_provider = _resolve_provider(selected_model, catalog, provider)
    lines.extend([
        "- id: agent-default-model",
        "  config:",
        f"    provider: {_yaml_string(selected_provider)}",
        f"    model: {_yaml_string(selected_model)}",
    ])
    if effort:
        lines.append(f"    reasoningEffort: {_yaml_string(effort)}")
    lines.extend(_provider_overlay_lines(selected_provider, catalog))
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
