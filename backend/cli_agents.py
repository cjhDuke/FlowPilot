"""CLI Agents Registry & Adapter Module."""
import json
import os
import shutil
import sys
import sqlite3
import subprocess
import threading
import time
import tempfile
import tomllib
import re
from pathlib import Path
from datetime import datetime, timezone

from process_tree import managed_process

try:
    import codex_adapter
except ImportError:
    codex_adapter = None

try:
    import aliyun_adapter
except ImportError:
    aliyun_adapter = None


_DEEPSEEK_ARGS = ["-I", "-B", "-X", "utf8", str(Path(__file__).with_name("deepseek_cli.py").resolve()),
                  "--model", "{model}", "--effort", "{reasoning_effort}"]

BUILTIN_AGENTS = [
    {
        "id": "flowpilot-deepseek", "name": "DeepSeek CLI · 百炼",
        "category": "cli", "binary": sys.executable, "input_mode": "stdin",
        "exec_args": [*_DEEPSEEK_ARGS, "--mode", "code"],
        "readonly_args": [*_DEEPSEEK_ARGS, "--mode", "readonly"],
        "supports_third_party_api": True,
        "api_env_map": {"api_key": "FP_DS_KEY", "base_url": "FP_DS_URL"},
        "default_model": "deepseek-v4.1-flash", "reasoning_efforts": ["low", "high", "max"],
        "default_strengths": {"coding": 4, "research": 5, "review": 4},
        "default_roles": ["research", "coding", "review"],
        "description": "使用已保存的百炼 DeepSeek 渠道，仅访问绑定工作树，不运行终端命令。",
    },
    {
        "id": "codex",
        "supports_third_party_api": True, "api_env_map": {"api_key": "OPENAI_API_KEY", "base_url": "OPENAI_BASE_URL"},
        "default_model": "",
        "reasoning_efforts": ["low", "medium", "high", "xhigh"],
        "reasoning_mode": "codex_config",
        "name": "Codex CLI",
        "category": "cli",
        "binary": "codex",
        "version_args": ["--version"],
        "primary": True,
        "exec_args": ["exec", "--json", "-s", "workspace-write", "--skip-git-repo-check", "-"],
        "readonly_args": ["exec", "--json", "-s", "read-only", "--skip-git-repo-check", "-"],
        "input_mode": "stdin",
        "default_strengths": {"coding": 5, "backend": 5, "bugfix": 5, "testing": 4, "frontend": 4, "planning": 4, "review": 4, "research": 4},
        "default_roles": ["coding", "backend", "bugfix", "testing"],
        "description": "OpenAI Codex CLI execution engine",
        "color": "#10a37f",
    },
    {
        "id": "claude",
        "supports_third_party_api": True, "api_env_map": {"api_key": "ANTHROPIC_API_KEY", "base_url": "ANTHROPIC_BASE_URL"},
        "default_model": "",
        "reasoning_efforts": ["low", "medium", "high", "max"],
        "reasoning_mode": "claude_effort",
        "name": "Claude Code CLI",
        "category": "cli",
        "binary": "claude",
        "version_args": ["--version"],
        "primary": True,
        "exec_args": ["-p", "--permission-mode", "acceptEdits", "--no-session-persistence"],
        "readonly_args": ["-p", "--allowedTools", "Read,Grep,Glob", "--no-session-persistence", "--max-turns", "6"],
        "input_mode": "stdin",
        "default_strengths": {"planning": 5, "review": 5, "coding": 5, "backend": 5, "frontend": 4, "research": 5, "bugfix": 4, "testing": 4},
        "default_roles": ["planning", "review", "research", "coding"],
        "description": "Anthropic Claude Code CLI",
        "color": "#cc785c",
    },
    {
        "id": "agy",
        "supports_third_party_api": False,
        "api_env_map": {},
        "default_model": "",
        "reasoning_efforts": ["low", "medium", "high", "xhigh", "max"],
        "reasoning_mode": "agy_effort",
        "name": "Antigravity CLI",
        "category": "cli",
        "binary": "agy",
        "version_args": ["--version"],
        "primary": True,
        "exec_args": ["-p", "{prompt}", "--mode", "accept-edits", "--dangerously-skip-permissions"],
        "readonly_args": ["-p", "{prompt}", "--mode", "plan", "--sandbox"],
        "input_mode": "arg",
        "default_strengths": {"frontend": 5, "research": 5, "planning": 4, "coding": 4, "review": 4, "backend": 3, "testing": 4, "bugfix": 3},
        "default_roles": ["frontend", "research", "planning"],
        "description": "Google Antigravity CLI (agy)",
        "color": "#4285f4",
    },
    {
        "id": "aider",
        "supports_third_party_api": True, "api_env_map": {"api_key": "OPENAI_API_KEY", "base_url": "OPENAI_API_BASE"},
        "default_model": "",
        "reasoning_efforts": [],
        "reasoning_mode": "",
        "name": "Aider CLI",
        "category": "cli",
        "binary": "aider",
        "version_args": ["--version"],
        "primary": False,
        "exec_args": ["--yes-always", "--no-auto-commits", "--message", "{prompt}"],
        "readonly_args": ["--yes-always", "--no-auto-commits", "--message", "{prompt}"],
        "input_mode": "arg",
        "default_strengths": {"coding": 3, "research": 3, "review": 3},
        "default_roles": ["coding"],
        "description": "Aider AI pair programming CLI",
        "color": "#f59e0b",
    },
    {
        "id": "opencode",
        "supports_third_party_api": True, "api_env_map": {"api_key": "OPENAI_API_KEY", "base_url": "OPENAI_BASE_URL"},
        "default_model": "",
        "reasoning_efforts": [],
        "reasoning_mode": "",
        "name": "OpenCode CLI",
        "category": "cli",
        "binary": "opencode",
        "version_args": ["--version"],
        "primary": False,
        "exec_args": ["run", "{prompt}"],
        "readonly_args": ["run", "{prompt}"],
        "input_mode": "arg",
        "default_strengths": {"coding": 3, "research": 3, "review": 3},
        "default_roles": ["coding"],
        "description": "OpenCode CLI execution engine",
        "color": "#8b5cf6",
    },
    {
        "id": "goose",
        "supports_third_party_api": True, "api_env_map": {"api_key": "OPENAI_API_KEY", "base_url": "OPENAI_BASE_URL"},
        "default_model": "",
        "reasoning_efforts": [],
        "reasoning_mode": "",
        "name": "Goose CLI",
        "category": "cli",
        "binary": "goose",
        "version_args": ["--version"],
        "primary": False,
        "exec_args": ["run", "--text", "{prompt}"],
        "readonly_args": ["run", "--text", "{prompt}"],
        "input_mode": "arg",
        "default_strengths": {"coding": 3, "research": 3, "review": 3},
        "default_roles": ["coding"],
        "description": "Goose AI agent CLI",
        "color": "#06b6d4",
    },
    {
        "id": "qwen",
        "supports_third_party_api": True, "api_env_map": {"api_key": "OPENAI_API_KEY", "base_url": "OPENAI_BASE_URL"},
        "default_model": "",
        "reasoning_efforts": [],
        "reasoning_mode": "",
        "name": "Qwen Code CLI",
        "category": "cli",
        "binary": "qwen",
        "version_args": ["--version"],
        "primary": False,
        "exec_args": ["-p", "{prompt}"],
        "readonly_args": ["-p", "{prompt}"],
        "input_mode": "arg",
        "default_strengths": {"coding": 3, "research": 3, "review": 3},
        "default_roles": ["coding"],
        "description": "Alibaba Qwen Code CLI",
        "color": "#ec4899",
    },
    {
        "id": "cursor",
        "supports_third_party_api": False, "api_env_map": {},
        "default_model": "",
        "reasoning_efforts": [],
        "reasoning_mode": "",
        "name": "Cursor Agent CLI",
        "category": "cli",
        "binary": "cursor-agent",
        "version_args": ["--version"],
        "primary": False,
        "exec_args": ["-p", "{prompt}"],
        "readonly_args": ["-p", "{prompt}"],
        "input_mode": "arg",
        "default_strengths": {"coding": 3, "research": 3, "review": 3},
        "default_roles": ["coding"],
        "description": "Cursor Agent CLI",
        "color": "#3b82f6",
    },
    {
        "id": "copilot",
        "supports_third_party_api": False, "api_env_map": {},
        "default_model": "",
        "reasoning_efforts": [],
        "reasoning_mode": "",
        "name": "GitHub Copilot CLI",
        "category": "cli",
        "binary": "copilot",
        "version_args": ["--version"],
        "primary": False,
        "exec_args": ["-p", "{prompt}"],
        "readonly_args": ["-p", "{prompt}"],
        "input_mode": "arg",
        "default_strengths": {"coding": 3, "research": 3, "review": 3},
        "default_roles": ["coding"],
        "description": "GitHub Copilot CLI",
        "color": "#6366f1",
    },
    {
        "id": "cline",
        "supports_third_party_api": True, "api_env_map": {"api_key": "OPENAI_API_KEY", "base_url": "OPENAI_BASE_URL"},
        "default_model": "",
        "reasoning_efforts": [],
        "reasoning_mode": "",
        "name": "Cline CLI",
        "category": "cli",
        "binary": "cline",
        "version_args": ["--version"],
        "primary": False,
        "exec_args": ["{prompt}"],
        "readonly_args": ["{prompt}"],
        "input_mode": "arg",
        "default_strengths": {"coding": 3, "research": 3, "review": 3},
        "default_roles": ["coding"],
        "description": "Cline AI coding assistant CLI",
        "color": "#14b8a6",
    },
    {
        "id": "aliyun",
        "supports_third_party_api": False, "api_env_map": {},
        "default_model": "",
        "reasoning_efforts": [],
        "reasoning_mode": "",
        "name": "内置模型 API",
        "category": "api",
        "binary": "",
        "version_args": [],
        "primary": False,
        "exec_args": [],
        "readonly_args": [],
        "input_mode": "arg",
        "default_strengths": {"coding": 3, "research": 3, "review": 3},
        "default_roles": ["coding"],
        "description": "内置云端大模型 API 引擎",
        "color": "#ff6a00",
    },
    {
        "id": "offline",
        "supports_third_party_api": False, "api_env_map": {},
        "default_model": "",
        "reasoning_efforts": [],
        "reasoning_mode": "",
        "name": "离线模拟",
        "category": "offline",
        "binary": "",
        "version_args": [],
        "primary": False,
        "exec_args": [],
        "readonly_args": [],
        "input_mode": "arg",
        "default_strengths": {"coding": 3, "research": 3, "review": 3},
        "default_roles": ["coding"],
        "description": "本地离线模拟执行器",
        "color": "#64748b",
    },
]


def init_tables(database: str):
    """Initialize wb_cli_custom and wb_agent_profile tables in sqlite database."""
    conn = sqlite3.connect(database)
    cursor = conn.cursor()
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS wb_cli_custom (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            binary TEXT NOT NULL,
            args_template TEXT NOT NULL,
            input_mode TEXT NOT NULL DEFAULT 'arg',
            description TEXT NOT NULL DEFAULT '',
            created TEXT NOT NULL
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS wb_agent_profile (
            agent_id TEXT PRIMARY KEY,
            enabled INTEGER NOT NULL DEFAULT 1,
            strengths_json TEXT NOT NULL DEFAULT '{}',
            preferred_roles TEXT NOT NULL DEFAULT '[]',
            model_override TEXT NOT NULL DEFAULT '',
            cost_tier TEXT NOT NULL DEFAULT 'standard',
            notes TEXT NOT NULL DEFAULT '',
            last_test_ok INTEGER,
            last_test_ms INTEGER NOT NULL DEFAULT 0,
            last_test_error TEXT NOT NULL DEFAULT '',
            last_tested_at TEXT NOT NULL DEFAULT '',
            updated TEXT NOT NULL DEFAULT ''
        )
        """
    )
    columns = {row[1] for row in cursor.execute("PRAGMA table_info(wb_agent_profile)")}
    if "reasoning_effort" not in columns:
        cursor.execute("ALTER TABLE wb_agent_profile ADD COLUMN reasoning_effort TEXT NOT NULL DEFAULT ''")
    conn.commit()
    conn.close()


def get_agent_profiles(conn) -> dict[str, dict]:
    """Load builtin default profiles and merge with overrides from wb_agent_profile table."""
    profiles = {}
    for b in BUILTIN_AGENTS:
        profiles[b["id"]] = {
            "agent_id": b["id"],
            "enabled": True,
            "strengths": b.get("default_strengths", {"coding": 3, "research": 3, "review": 3}),
            "preferred_roles": b.get("default_roles", ["coding"]),
            "model_override": "",
            "reasoning_effort": "",
            "cost_tier": "standard",
            "notes": "",
            "last_test_ok": None,
            "last_test_ms": 0,
            "last_test_error": "",
            "last_tested_at": "",
            "updated": "",
        }

    if conn is None:
        return profiles

    try:
        cursor = conn.cursor()
        columns = {row[1] for row in cursor.execute("PRAGMA table_info(wb_agent_profile)")}
        effort_expr = "reasoning_effort" if "reasoning_effort" in columns else "''"
        cursor.execute(f"SELECT agent_id, enabled, strengths_json, preferred_roles, model_override, {effort_expr}, cost_tier, notes, last_test_ok, last_test_ms, last_test_error, last_tested_at, updated FROM wb_agent_profile")
        rows = cursor.fetchall()
        for row in rows:
            agent_id, enabled, s_json, p_roles, m_over, effort, c_tier, notes, l_ok, l_ms, l_err, l_at, updated = row
            strengths = {}
            try:
                strengths = json.loads(s_json)
            except Exception:
                pass
            preferred = []
            try:
                preferred = json.loads(p_roles)
            except Exception:
                pass

            if agent_id in profiles:
                profiles[agent_id].update({
                    "enabled": bool(enabled),
                    "strengths": strengths if strengths else profiles[agent_id]["strengths"],
                    "preferred_roles": preferred if preferred else profiles[agent_id]["preferred_roles"],
                    "model_override": m_over or "",
                    "reasoning_effort": effort or "",
                    "cost_tier": c_tier or "standard",
                    "notes": notes or "",
                    "last_test_ok": l_ok,
                    "last_test_ms": l_ms or 0,
                    "last_test_error": l_err or "",
                    "last_tested_at": l_at or "",
                    "updated": updated or "",
                })
            else:
                profiles[agent_id] = {
                    "agent_id": agent_id,
                    "enabled": bool(enabled),
                    "strengths": strengths,
                    "preferred_roles": preferred,
                    "model_override": m_over or "",
                    "reasoning_effort": effort or "",
                    "cost_tier": c_tier or "standard",
                    "notes": notes or "",
                    "last_test_ok": l_ok,
                    "last_test_ms": l_ms or 0,
                    "last_test_error": l_err or "",
                    "last_tested_at": l_at or "",
                    "updated": updated or "",
                }
    except Exception:
        pass

    return profiles


def upsert_agent_profile(conn, agent_id: str, payload: dict) -> dict:
    """Validate and upsert agent profile in wb_agent_profile table."""
    if not is_valid_executor(agent_id, conn):
        raise ValueError(f"非法的执行器 ID: {agent_id}")

    profiles = get_agent_profiles(conn)
    current = profiles.get(agent_id, {
        "enabled": True,
        "strengths": {"coding": 3, "research": 3, "review": 3},
        "preferred_roles": ["coding"],
        "model_override": "",
        "cost_tier": "standard",
        "notes": "",
        "last_test_ok": None,
        "last_test_ms": 0,
        "last_test_error": "",
        "last_tested_at": "",
        "updated": "",
    })

    if "enabled" in payload:
        current["enabled"] = bool(payload["enabled"])
    if "strengths" in payload and isinstance(payload["strengths"], dict):
        validated_strengths = {}
        for k, v in payload["strengths"].items():
            try:
                ival = int(v)
                validated_strengths[str(k)] = max(1, min(5, ival))
            except Exception:
                pass
        if validated_strengths:
            current["strengths"].update(validated_strengths)
    if "preferred_roles" in payload and isinstance(payload["preferred_roles"], list):
        current["preferred_roles"] = [str(r) for r in payload["preferred_roles"]]
    if "model_override" in payload:
        current["model_override"] = str(payload["model_override"])
    if "reasoning_effort" in payload:
        current["reasoning_effort"] = str(payload["reasoning_effort"])
    if "cost_tier" in payload:
        current["cost_tier"] = str(payload["cost_tier"])
    if "notes" in payload:
        current["notes"] = str(payload["notes"])
    if "last_test_ok" in payload:
        current["last_test_ok"] = None if payload["last_test_ok"] is None else int(payload["last_test_ok"])
    if "last_test_ms" in payload:
        current["last_test_ms"] = int(payload["last_test_ms"])
    if "last_test_error" in payload:
        current["last_test_error"] = str(payload["last_test_error"])
    if "last_tested_at" in payload:
        current["last_tested_at"] = str(payload["last_tested_at"])

    current["updated"] = datetime.now(timezone.utc).isoformat()

    cursor = conn.cursor()
    columns = {row[1] for row in cursor.execute("PRAGMA table_info(wb_agent_profile)")}
    if "reasoning_effort" not in columns:
        cursor.execute("ALTER TABLE wb_agent_profile ADD COLUMN reasoning_effort TEXT NOT NULL DEFAULT ''")
    cursor.execute(
        """
        INSERT INTO wb_agent_profile (agent_id, enabled, strengths_json, preferred_roles, model_override, reasoning_effort, cost_tier, notes, last_test_ok, last_test_ms, last_test_error, last_tested_at, updated)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(agent_id) DO UPDATE SET
            enabled=excluded.enabled,
            strengths_json=excluded.strengths_json,
            preferred_roles=excluded.preferred_roles,
            model_override=excluded.model_override,
            reasoning_effort=excluded.reasoning_effort,
            cost_tier=excluded.cost_tier,
            notes=excluded.notes,
            last_test_ok=excluded.last_test_ok,
            last_test_ms=excluded.last_test_ms,
            last_test_error=excluded.last_test_error,
            last_tested_at=excluded.last_tested_at,
            updated=excluded.updated
        """,
        (
            agent_id,
            1 if current["enabled"] else 0,
            json.dumps(current["strengths"], ensure_ascii=False),
            json.dumps(current["preferred_roles"], ensure_ascii=False),
            current["model_override"],
            current["reasoning_effort"],
            current["cost_tier"],
            current["notes"],
            current["last_test_ok"],
            current["last_test_ms"],
            current["last_test_error"],
            current["last_tested_at"],
            current["updated"],
        ),
    )
    conn.commit()
    return current


def is_valid_executor(executor: str, conn=None) -> bool:
    """Check if executor is a valid builtin or custom agent id."""
    if not executor or not isinstance(executor, str):
        return False
    if any(b["id"] == executor for b in BUILTIN_AGENTS):
        return True
    if executor.startswith("custom:"):
        custom_id = executor[7:]
        if not custom_id or not all(c.isalnum() or c in "_-" for c in custom_id):
            return False
        should_close = False
        if conn is None:
            db_path = os.path.join("backend", "workbench.db")
            if not os.path.exists(db_path):
                return False
            try:
                conn = sqlite3.connect(db_path)
                should_close = True
            except Exception:
                return False
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT 1 FROM wb_cli_custom WHERE id = ?", (executor,))
            row = cursor.fetchone()
            return bool(row)
        except Exception:
            return False
        finally:
            if should_close and conn:
                try:
                    conn.close()
                except Exception:
                    pass
    return False


def _model_config(path: Path) -> dict:
    """A broken local catalog must not prevent loading the other CLIs."""
    try:
        raw = path.read_text(encoding="utf-8-sig")
        data = tomllib.loads(raw) if path.suffix == ".toml" else json.loads(raw)
        if isinstance(data, list):
            return {"models": data}
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _catalog_models(data: dict) -> list[str]:
    rows = data.get("models", [])
    if isinstance(rows, dict):
        rows = list(rows)
    if not isinstance(rows, list):
        return []
    ordered = []
    for row in rows:
        if isinstance(row, str):
            row = {"id": row}
        if not isinstance(row, dict) or row.get("visibility") == "hide":
            continue
        name = row.get("slug") or row.get("id") or row.get("name")
        priority = row.get("priority")
        if isinstance(name, str):
            ordered.append((priority if isinstance(priority, (int, float)) else 9999, name))
    return [name for _, name in sorted(ordered, key=lambda entry: entry[0])]


_CLAUDE_MODELS = ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
                  "ANTHROPIC_DEFAULT_HAIKU_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL", "ANTHROPIC_SMALL_FAST_MODEL")


def _claude_models(path: Path) -> list:
    data = _model_config(path)
    env = data.get("env")
    env = env if isinstance(env, dict) else {}
    found = [os.getenv(key) for key in _CLAUDE_MODELS]
    found.extend([data.get("model"), *(env.get(key) for key in _CLAUDE_MODELS)])
    if isinstance(data.get("availableModels"), list):
        found.extend(data["availableModels"])
    # Recover only known model fields if an unrelated section (e.g. hooks) is malformed.
    if not data and path.is_file():
        try:
            raw = path.read_text(encoding="utf-8-sig")
        except (OSError, ValueError):
            return found
        for key in ("model", *_CLAUDE_MODELS):
            match = re.search(r'"' + key + r'"\s*:\s*"([^"\\\r\n]+)"', raw)
            if match:
                found.append(match[1])
    return found


_LIVE_MODEL_CACHE: dict[str, list[str]] = {}
_WHICH_CACHE: dict[tuple[str, str, int], tuple[float, str | None]] = {}
_WHICH_CACHE_TTL = 15.0
_MODEL_CACHE_FILE = Path(__file__).resolve().parent.parent / "data" / "cli_models_cache.json"
_AGY_EFFORT_SUFFIXES = ("low", "medium", "high", "xhigh", "max")


def _read_disk_model_cache(agent_id: str) -> list[str]:
    try:
        if not _MODEL_CACHE_FILE.is_file():
            return []
        raw = json.loads(_MODEL_CACHE_FILE.read_text(encoding="utf-8"))
        entry = raw.get(agent_id) if isinstance(raw, dict) else None
        models = entry.get("models") if isinstance(entry, dict) else None
        if isinstance(models, list):
            cleaned = [str(m).strip() for m in models if isinstance(m, str) and m.strip()]
            return list(dict.fromkeys(cleaned))
    except Exception:
        pass
    return []


def _write_disk_model_cache(agent_id: str, models: list[str]) -> None:
    if not models:
        return
    try:
        _MODEL_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        existing = {}
        if _MODEL_CACHE_FILE.is_file():
            try:
                loaded = json.loads(_MODEL_CACHE_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    existing = loaded
            except Exception:
                existing = {}
        existing[agent_id] = {
            "models": list(dict.fromkeys(models)),
            "updated_at": time.time(),
        }
        tmp = _MODEL_CACHE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, _MODEL_CACHE_FILE)
    except Exception:
        pass


def _resolve_agy_model_and_effort(model: str, effort: str) -> tuple[str, str]:
    """Resolve agy --model and --effort without triggering CLI conflict errors."""
    model = str(model or "").strip()
    effort = str(effort or "").strip().lower()
    if not model:
        return "", effort
    if model.startswith("gemini-pro-orchestrator"):
        return model, ""
    embedded = ""
    base = model
    for suffix in _AGY_EFFORT_SUFFIXES:
        token = f"-{suffix}"
        if model.endswith(token) and len(model) > len(token):
            embedded = suffix
            base = model[:-len(token)]
            break
    if not embedded:
        return model, effort
    if not effort or effort == embedded:
        return model, ""
    candidate = f"{base}-{effort}"
    known = _LIVE_MODEL_CACHE.get("agy") or _read_disk_model_cache("agy")
    if known:
        if candidate in known:
            return candidate, ""
        fallback_order = {
            "max": ("xhigh", "high", "medium"),
            "xhigh": ("high", "medium"),
        }.get(effort, ())
        for alt in fallback_order:
            alt_model = f"{base}-{alt}"
            if alt_model in known:
                return alt_model, ""
        return model, ""
    return candidate, ""


def _cached_which(binary_name: str) -> str | None:
    if not binary_name:
        return None
    key = (binary_name, os.environ.get("PATH", ""), id(shutil.which))
    now_ts = time.monotonic()
    cached = _WHICH_CACHE.get(key)
    if cached is not None and (now_ts - cached[0]) < _WHICH_CACHE_TTL:
        return cached[1]
    resolved = shutil.which(binary_name)
    _WHICH_CACHE[key] = (now_ts, resolved)
    return resolved


def invalidate_probe_cache() -> None:
    _WHICH_CACHE.clear()


def _live_cli_models(agent_id: str) -> list[str]:
    if agent_id == "agy":
        binary = shutil.which("agy") or ""
        if not binary:
            return []
        try:
            proc = subprocess.run(
                [binary, "models"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode != 0 or not proc.stdout:
                return []
        except (OSError, subprocess.SubprocessError):
            return []
        models = []
        for line in proc.stdout.splitlines():
            raw = line.strip()
            if not raw or "\t" not in raw:
                continue
            model_id = raw.split("\t", 1)[0].strip()
            if model_id:
                models.append(model_id)
        models = list(dict.fromkeys(models))
        if models:
            _LIVE_MODEL_CACHE[agent_id] = models
            _write_disk_model_cache(agent_id, models)
        return models
    if agent_id != "codex":
        return []
    binary = ""
    if codex_adapter is not None:
        try:
            binary = codex_adapter.executable() or ""
        except Exception:
            binary = ""
    if not binary:
        binary = shutil.which("codex") or ""
    if not binary:
        return []
    try:
        proc = subprocess.run(
            [binary, "debug", "models"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0 or not proc.stdout:
            return []
        payload = json.loads(proc.stdout)
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        return []
    if isinstance(payload, list):
        payload = {"models": payload}
    models = list(dict.fromkeys(_catalog_models(payload))) if isinstance(payload, dict) else []
    if models:
        _LIVE_MODEL_CACHE[agent_id] = models
    return models


def refresh_single_cli_models(agent_id: str) -> list[str]:
    """Force-refresh available models for a single CLI agent and persist cache."""
    aid = str(agent_id or "").strip()
    if not aid:
        return []
    _LIVE_MODEL_CACHE.pop(aid, None)
    invalidate_probe_cache()
    return discover_cli_models(aid, refresh=True)


def discover_cli_models(
    agent_id: str,
    fallback_models: list[str] | None = None,
    *,
    refresh: bool = False,
) -> list[str]:
    if refresh:
        live = _live_cli_models(agent_id)
        if live:
            return list(dict.fromkeys(live))
    elif agent_id in _LIVE_MODEL_CACHE:
        return list(_LIVE_MODEL_CACHE[agent_id])
    elif agent_id == "agy":
        disk_cached = _read_disk_model_cache(agent_id)
        if disk_cached:
            _LIVE_MODEL_CACHE[agent_id] = disk_cached
            return list(disk_cached)
    home = Path.home()
    found = []
    if agent_id == "codex":
        root = Path(os.getenv("CODEX_HOME") or home / ".codex").expanduser()
        config = _model_config(root / "config.toml")
        found.append(config.get("model"))
        catalog = config.get("model_catalog_json")
        if isinstance(catalog, str) and catalog.strip() and not catalog.startswith(("//", "\\\\")):
            found.extend(_catalog_models(_model_config(root / os.path.expanduser(catalog))))
        found.extend(_catalog_models(_model_config(root / "models_cache.json")))
        profiles = config.get("profiles")
        if isinstance(profiles, dict):
            found.extend(profile.get("model") for profile in profiles.values() if isinstance(profile, dict))
    elif agent_id == "claude":
        root = Path(os.getenv("CLAUDE_CONFIG_DIR") or home / ".claude")
        found.extend(_claude_models(root / "settings.json"))
        found.extend(_catalog_models(_model_config(root / "models_cache.json")))
    elif agent_id == "agy":
        root = home / ".gemini" / "antigravity-cli"
        config = _model_config(root / "settings.json")
        model = config.get("model")
        found.append(model.get("name") if isinstance(model, dict) else model)
        found.extend(_catalog_models(config))
    elif agent_id in {"qwen", "copilot", "cline", "cursor"}:
        root = home / f".{agent_id}"
        config = _model_config(root / ("config.json" if agent_id == "copilot" else "settings.json"))
        model = config.get("model")
        found.append(model.get("name") if isinstance(model, dict) else model)
        found.extend(_catalog_models(config))
        providers = config.get("modelProviders")
        if isinstance(providers, dict):
            for models in providers.values():
                found.extend(_catalog_models({"models": models}))
        found.extend(_catalog_models(_model_config(root / "models_cache.json")))
    elif agent_id == "opencode":
        root = Path(os.getenv("XDG_CONFIG_HOME") or home / ".config") / "opencode"
        config = _model_config(Path(os.getenv("OPENCODE_CONFIG") or root / "opencode.json"))
        found.extend([config.get("model"), config.get("small_model")])
        providers = config.get("provider")
        if isinstance(providers, dict):
            for provider, spec in providers.items():
                if isinstance(spec, dict):
                    found.extend(f"{provider}/{model}" for model in _catalog_models(spec))
    elif agent_id in {"aider", "goose"}:
        found.append(os.getenv(f"{agent_id.upper()}_MODEL"))
    models = [name.strip() for name in found if isinstance(name, str) and name.strip()]
    return list(dict.fromkeys(models or fallback_models or []))


def build_cli_env_overrides(agent_id: str, *, api_key: str = "", base_url: str = "", protocol: str = "") -> dict[str, str]:
    agent = next((b for b in BUILTIN_AGENTS if b["id"] == agent_id), {})
    env_map = agent.get("api_env_map") or {"api_key": "OPENAI_API_KEY", "base_url": "OPENAI_BASE_URL"}
    if protocol.lower() == "openai" and agent_id not in ("codex", "agy", "claude", "flowpilot-deepseek"):
        env_map = {"api_key": "ANTHROPIC_API_KEY", "base_url": "ANTHROPIC_BASE_URL"}
    result = {}
    if api_key.strip() and env_map.get("api_key"):
        result[env_map["api_key"]] = api_key.strip()
    if base_url.strip():
        if env_map.get("base_url"):
            result[env_map["base_url"]] = base_url.strip()
        if agent_id == "aider":
            result["OPENAI_API_BASE"] = base_url.strip()
            result["OPENAI_BASE_URL"] = base_url.strip()
    return result


def list_agents(
    conn=None,
    probe_versions: bool = False,
    refresh_models: bool = False,
) -> list[dict]:
    """List all builtin and custom CLI agents with optional binary path and version probing."""
    should_close = False
    if conn is None:
        db_path = os.path.join("backend", "workbench.db")
        if os.path.exists(db_path):
            try:
                conn = sqlite3.connect(db_path)
                should_close = True
            except Exception:
                conn = None

    profiles = get_agent_profiles(conn)

    custom_rows = []
    if conn is not None:
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id, name, binary, args_template, input_mode, description, created FROM wb_cli_custom"
            )
            custom_rows = cursor.fetchall()
        except Exception:
            pass
        finally:
            if should_close:
                try:
                    conn.close()
                except Exception:
                    pass

    if refresh_models:
        invalidate_probe_cache()

    def models_for(agent_id: str) -> list[str]:
        names = discover_cli_models(agent_id, refresh=refresh_models)
        names.append(profiles.get(agent_id, {}).get("model_override"))
        return list(dict.fromkeys(name.strip() for name in names if name and name.strip()))

    results = []

    for b in BUILTIN_AGENTS:
        b_id = b["id"]
        binary_name = b["binary"]
        binary_path = None
        installed = False

        if b_id == "aliyun" or b_id == "offline":
            installed = True
            binary_path = ""
        elif b_id == "codex" and codex_adapter is not None:
            try:
                binary_path = codex_adapter.executable()
            except Exception:
                binary_path = None
            if not binary_path and binary_name:
                binary_path = _cached_which(binary_name)
            installed = bool(binary_path)
        else:
            if binary_name:
                binary_path = _cached_which(binary_name)
                installed = bool(binary_path)

        version = ""
        if probe_versions and installed and binary_path and b.get("version_args"):
            try:
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                proc = subprocess.run(
                    [binary_path] + b["version_args"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=2,
                    creationflags=creationflags,
                )
                if proc.returncode == 0 and proc.stdout:
                    first_line = proc.stdout.strip().splitlines()
                    if first_line:
                        version = first_line[0].strip()
            except Exception:
                pass

        prof = profiles.get(b_id, {
            "enabled": True,
            "strengths": b.get("default_strengths", {}),
            "preferred_roles": b.get("default_roles", []),
            "model_override": "",
            "cost_tier": "standard",
            "notes": "",
            "last_test_ok": None,
            "last_test_ms": 0,
            "last_test_error": "",
            "last_tested_at": "",
        })

        results.append(
            {
                "id": b_id,
                "name": b["name"],
                "category": b["category"],
                "binary": binary_name,
                "installed": installed,
                "binary_path": binary_path or "",
                "version": version,
                "description": b["description"],
                "color": b.get("color", "#64748b"),
                "custom": False,
                "primary": b.get("primary", False),
                "input_mode": b["input_mode"],
                "args_template": b["exec_args"],
                "models": models_for(b_id),
                "supports_third_party_api": bool(b.get("supports_third_party_api", True)),
                "api_env_map": b.get("api_env_map", {"api_key": "OPENAI_API_KEY", "base_url": "OPENAI_BASE_URL"}),
                "default_model": str(b.get("default_model") or ""),
                "reasoning_efforts": list(b.get("reasoning_efforts") or []),
                "supports_reasoning_effort": bool(b.get("reasoning_efforts")),
                "reasoning_mode": str(b.get("reasoning_mode") or ""),
                "readonly_args": b.get("readonly_args", b["exec_args"]),
                "profile": prof,
            }
        )

    for row in custom_rows:
        c_id, c_name, c_binary, c_args_json, c_input_mode, c_desc, c_created = row
        binary_path = shutil.which(c_binary) if c_binary else None
        installed = bool(binary_path) if c_binary else True

        args_template = []
        try:
            args_template = json.loads(c_args_json)
        except Exception:
            args_template = [c_args_json] if c_args_json else []

        version = ""
        if probe_versions and installed and binary_path:
            try:
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                proc = subprocess.run(
                    [binary_path, "--version"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=2,
                    creationflags=creationflags,
                )
                if proc.returncode == 0 and proc.stdout:
                    first_line = proc.stdout.strip().splitlines()
                    if first_line:
                        version = first_line[0].strip()
            except Exception:
                pass

        prof = profiles.get(c_id, {
            "enabled": True,
            "strengths": {"coding": 3, "research": 3, "review": 3},
            "preferred_roles": ["coding"],
            "model_override": "",
            "cost_tier": "standard",
            "notes": "",
            "last_test_ok": None,
            "last_test_ms": 0,
            "last_test_error": "",
            "last_tested_at": "",
        })

        results.append(
            {
                "id": c_id,
                "name": c_name,
                "category": "cli",
                "binary": c_binary,
                "installed": installed,
                "binary_path": binary_path or "",
                "version": version,
                "description": c_desc,
                "color": "#6366f1",
                "custom": True,
                "primary": False,
                "input_mode": c_input_mode,
                "args_template": args_template,
                "models": models_for(c_id),
                "supports_third_party_api": True,
                "api_env_map": {"api_key": "OPENAI_API_KEY", "base_url": "OPENAI_BASE_URL"},
                "default_model": "",
                "reasoning_efforts": ["low", "medium", "high"] if any("{reasoning_effort}" in str(a) for a in args_template) else [],
                "supports_reasoning_effort": any("{reasoning_effort}" in str(a) for a in args_template),
                "reasoning_mode": "template" if any("{reasoning_effort}" in str(a) for a in args_template) else "",
                "readonly_args": args_template,
                "profile": prof,
            }
        )

    # Sort primary=True agents to the front: codex, claude, agy
    primary_order = {"codex": 0, "claude": 1, "agy": 2}
    def sort_key(item):
        is_pri = item.get("primary", False)
        p_id = item["id"]
        if is_pri:
            return (0, primary_order.get(p_id, 99))
        return (1, p_id)

    results.sort(key=sort_key)
    return results


def add_custom_agent(conn, name: str, binary: str, args_template, input_mode: str = "arg", description: str = "") -> dict:
    """Add a custom CLI agent."""
    if not name or not binary:
        raise ValueError("自定义 Agent 名称与二进制不能为空。")
    if input_mode not in ("arg", "stdin"):
        raise ValueError("input_mode 必须是 'arg' 或 'stdin'。")

    if isinstance(args_template, list):
        args_json = json.dumps(args_template, ensure_ascii=False)
    else:
        args_json = json.dumps([str(args_template)], ensure_ascii=False)
        args_template = [str(args_template)]

    slug = "".join(c.lower() if c.isalnum() else "_" for c in name.strip())
    slug = "_".join(filter(None, slug.split("_")))
    if not slug:
        slug = "agent"
    agent_id = f"custom:{slug}"

    cursor = conn.cursor()
    cursor.execute("SELECT id FROM wb_cli_custom WHERE id = ?", (agent_id,))
    if cursor.fetchone():
        import time
        agent_id = f"custom:{slug}_{int(time.time())}"

    created = datetime.now(timezone.utc).isoformat()
    cursor.execute(
        """
        INSERT INTO wb_cli_custom (id, name, binary, args_template, input_mode, description, created)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (agent_id, name, binary, args_json, input_mode, description, created),
    )
    conn.commit()

    return {
        "id": agent_id,
        "name": name,
        "binary": binary,
        "args_template": args_template,
        "input_mode": input_mode,
        "description": description,
        "created": created,
    }


def delete_custom_agent(conn, agent_id: str) -> bool:
    """Delete a custom agent by id."""
    cursor = conn.cursor()
    cursor.execute("DELETE FROM wb_cli_custom WHERE id = ?", (agent_id,))
    conn.commit()
    return cursor.rowcount > 0


def select_best_agent(conn, role_tag: str = "coding", task_kind: str = "code", fallback: str = "offline", exclude_ids: set[str] | None = None) -> tuple[str, str]:
    """Select the best available agent based on role_tag, strengths, profile, and status."""
    exclude_ids = exclude_ids or set()
    agents = list_agents(conn, probe_versions=False)

    candidates = []
    for ag in agents:
        ag_id = ag["id"]
        if ag_id in exclude_ids:
            continue
        if ag["category"] != "cli":
            continue
        if not ag.get("installed", False) and ag_id not in ("aliyun", "offline"):
            continue
        prof = ag.get("profile", {})
        if not prof.get("enabled", True):
            continue
        last_ok = prof.get("last_test_ok")
        if last_ok == 0:
            continue
        candidates.append(ag)

    if not candidates:
        return (fallback, "本机未检测到可用 CLI，已回退至默认执行器")

    best_agent = None
    best_score = -1
    best_reason = ""

    for ag in candidates:
        ag_id = ag["id"]
        prof = ag.get("profile", {})
        strengths = prof.get("strengths", {})
        preferred = prof.get("preferred_roles", [])
        primary = ag.get("primary", False)
        last_ok = prof.get("last_test_ok")

        role_score = strengths.get(role_tag, strengths.get("coding", 3))
        pref_bonus = 5 if role_tag in preferred else 0
        primary_bonus = 3 if primary else 0
        test_bonus = 4 if last_ok == 1 else 0

        score = role_score * 10 + pref_bonus + primary_bonus + test_bonus

        primary_label = "主力 CLI" if primary else "辅助 CLI"
        reason = f"匹配角色 {role_tag}（评分 {role_score}/5，{primary_label}）"

        if score > best_score:
            best_score = score
            best_agent = ag_id
            best_reason = reason

    if not best_agent:
        return (fallback, "无符合条件的候选 Agent，已回退至默认执行器")

    return (best_agent, best_reason)


def test_cli_agent(conn, agent_id: str, timeout: int = 30, *, model="", reasoning_effort="", env_overrides: dict[str, str] | None = None) -> dict:
    """Test connectivity and execution of a CLI agent."""
    if not is_valid_executor(agent_id, conn):
        raise ValueError(f"非法的执行器 ID: {agent_id}")

    profile = get_agent_profiles(conn).get(agent_id, {}) if conn is not None else {}
    resolved_model = model or profile.get("model_override", "")
    resolved_effort = reasoning_effort or profile.get("reasoning_effort", "")
    tested_at = datetime.now(timezone.utc).isoformat()

    if agent_id == "offline":
        upsert_agent_profile(conn, agent_id, {
            "last_test_ok": 1,
            "last_test_ms": 10,
            "last_test_error": "",
            "last_tested_at": tested_at,
        })
        return {"agent_id": agent_id, "ok": True, "elapsed_ms": 10, "excerpt": "OK", "error": "", "tested_at": tested_at}

    if agent_id == "aliyun":
        ok = True
        err = ""
        if aliyun_adapter is not None:
            try:
                cred = aliyun_adapter.load_credentials(conn)
                if not cred:
                    ok = False
                    err = "未配置阿里云凭证"
            except Exception as e:
                ok = False
                err = str(e)
        else:
            ok = True
            err = ""

        elapsed_ms = 15
        upsert_agent_profile(conn, agent_id, {
            "last_test_ok": 1 if ok else 0,
            "last_test_ms": elapsed_ms,
            "last_test_error": err,
            "last_tested_at": tested_at,
        })
        return {"agent_id": agent_id, "ok": ok, "elapsed_ms": elapsed_ms, "excerpt": "OK" if ok else err, "error": err, "tested_at": tested_at}

    import time
    start_t = time.time()
    tmpdir = tempfile.mkdtemp(prefix="flowpilot_test_")
    output_lines = []

    def on_out(stream_name, line):
        output_lines.append(line)

    try:
        res = execute_cli_agent(
            agent_id,
            "Reply with the single word OK. Do not modify any files.",
            tmpdir,
            timeout=timeout,
            conn=conn,
            mode="readonly",
            model=resolved_model,
            reasoning_effort=resolved_effort,
            env_overrides=env_overrides,
            on_output=on_out,
        )
        elapsed_ms = int((time.time() - start_t) * 1000)
        stdout_txt = res.get("stdout", "")
        excerpt = stdout_txt.strip()[:200] or "OK"

        if conn is not None:
            upsert_agent_profile(conn, agent_id, {
                "last_test_ok": 1,
                "last_test_ms": elapsed_ms,
                "last_test_error": "",
                "last_tested_at": tested_at,
            })
        return {"agent_id": agent_id, "ok": True, "elapsed_ms": elapsed_ms, "excerpt": excerpt, "error": "", "tested_at": tested_at}
    except Exception as e:
        elapsed_ms = int((time.time() - start_t) * 1000)
        err_msg = str(e)
        if conn is not None:
            upsert_agent_profile(conn, agent_id, {
                "last_test_ok": 0,
                "last_test_ms": elapsed_ms,
                "last_test_error": err_msg,
                "last_tested_at": tested_at,
            })
        return {"agent_id": agent_id, "ok": False, "elapsed_ms": elapsed_ms, "excerpt": "", "error": err_msg, "tested_at": tested_at}
    finally:
        try:
            shutil.rmtree(tmpdir, ignore_errors=True)
        except Exception:
            pass


def build_cli_args(agent_def: dict, prompt: str, cwd: str, *, mode: str = "code", model: str = "", reasoning_effort: str = "", extra_args: list[str] | None = None, resume_session_id: str = "") -> list[str]:
    template = agent_def.get("readonly_args", agent_def.get("exec_args", [])) if mode == "readonly" else agent_def.get("exec_args", [])
    args = [str(arg).replace("{prompt}", prompt).replace("{cwd}", cwd) for arg in template]

    def apply_placeholder(token: str, value: str, flags: tuple[str, ...]):
        nonlocal args
        if any(token in str(arg) for arg in template):
            if value:
                args = [arg.replace(token, value) for arg in args]
            else:
                cleaned = []
                for arg in args:
                    if token in arg:
                        if cleaned and cleaned[-1] in flags:
                            cleaned.pop()
                        continue
                    cleaned.append(arg)
                args = cleaned
            return True
        return False

    model = str(model or "").strip()
    effort = str(reasoning_effort or "").strip()
    if agent_def.get("id") == "agy" or agent_def.get("reasoning_mode") == "agy_effort":
        model, effort = _resolve_agy_model_and_effort(model, effort)
    if not apply_placeholder("{model}", model, ("--model", "-m")) and model:
        if agent_def.get("id") == "codex":
            insertion = ["-c", f'model="{model}"']
            args[-1:-1] = insertion if args and args[-1] == "-" else []
            if not args or args[-1] != "-":
                args.extend(insertion)
        elif agent_def.get("id") not in ("offline", "aliyun"):
            args.extend(["--model", model])

    if not apply_placeholder("{reasoning_effort}", effort, ("--effort", "--reasoning-effort")) and effort:
        if agent_def.get("reasoning_mode") == "codex_config" or agent_def.get("id") == "codex":
            insertion = ["-c", f'model_reasoning_effort="{effort}"']
            if args and args[-1] == "-":
                args[-1:-1] = insertion
            else:
                args.extend(insertion)
        elif agent_def.get("reasoning_mode") in ("claude_effort", "agy_effort") or agent_def.get("id") in ("claude", "agy"):
            args.extend(["--effort", effort])

    if extra_args:
        if agent_def.get("id") == "codex" and args and args[-1] == "-":
            args[-1:-1] = extra_args
        else:
            args.extend(extra_args)
    if resume_session_id:
        if agent_def.get("id") == "claude":
            args.extend(["--resume", resume_session_id])
        elif agent_def.get("id") == "codex" and args and args[0] == "exec":
            args = ["exec", "resume", resume_session_id, *args[1:]]
    return args


def _codex_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, list):
        return "\n".join(part for part in (_codex_text(item) for item in value) if part)
    if isinstance(value, dict):
        for key in ("text", "message", "content", "summary", "reason"):
            if key in value:
                return _codex_text(value[key])
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _codex_event(kind: str, title: str, detail: str = "", data: dict | None = None) -> dict:
    return {
        "kind": kind,
        "title": title,
        "detail": detail,
        "data": data or {},
    }


def _codex_usage(raw) -> dict:
    if not isinstance(raw, dict):
        return {}
    usage = {}
    for key in (
        "input_tokens", "cached_input_tokens", "output_tokens", "total_tokens",
        "prompt_tokens", "completion_tokens",
    ):
        value = raw.get(key)
        if isinstance(value, int):
            usage[key] = value
    if "input_tokens" not in usage and "prompt_tokens" in usage:
        usage["input_tokens"] = usage["prompt_tokens"]
    if "output_tokens" not in usage and "completion_tokens" in usage:
        usage["output_tokens"] = usage["completion_tokens"]
    if "total_tokens" not in usage and (
        "input_tokens" in usage or "output_tokens" in usage
    ):
        usage["total_tokens"] = usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
    return usage


def _codex_usage_event(usage: dict) -> dict | None:
    if not usage:
        return None
    parts = []
    if "input_tokens" in usage:
        parts.append(f"输入 {usage['input_tokens']}")
    if "output_tokens" in usage:
        parts.append(f"输出 {usage['output_tokens']}")
    if usage.get("cached_input_tokens"):
        parts.append(f"缓存 {usage['cached_input_tokens']}")
    if "total_tokens" in usage:
        parts.append(f"合计 {usage['total_tokens']}")
    return _codex_event("status", "Token 统计", " · ".join(parts), {"usage": usage})


def _codex_item_events(lifecycle: str, item: dict) -> tuple[list[dict], str, list[str]]:
    events: list[dict] = []
    final_text = ""
    fatal_errors: list[str] = []
    item_type = str(item.get("type") or "")
    item_id = str(item.get("id") or "")

    if item_type == "agent_message":
        text = _codex_text(item.get("text", item.get("content", ""))).strip()
        if text and lifecycle == "completed":
            events.append(_codex_event(
                "text", "模型消息", text,
                {"item_id": item_id, "item_type": item_type, "lifecycle": lifecycle},
            ))
            final_text = text
        return events, final_text, fatal_errors

    if item_type == "reasoning":
        return events, final_text, fatal_errors

    if item_type == "command_execution":
        command = _codex_text(item.get("command") or "").strip()
        if lifecycle == "started":
            events.append(_codex_event(
                "command", "命令开始", command,
                {"item_id": item_id, "phase": "started", "command": command},
            ))
        elif lifecycle == "completed":
            exit_code = item.get("exit_code")
            status = str(item.get("status") or "")
            output = _codex_text(item.get("aggregated_output") or "").strip()
            suffix = []
            if isinstance(exit_code, int):
                suffix.append(f"退出码 {exit_code}")
            elif status:
                suffix.append(status)
            detail = command
            if suffix:
                detail = f"{detail}\n{' · '.join(suffix)}" if detail else " · ".join(suffix)
            events.append(_codex_event(
                "command", "命令结束", detail,
                {
                    "item_id": item_id, "phase": "completed", "command": command,
                    "exit_code": exit_code, "status": status,
                    "output": output[:4000],
                },
            ))
        return events, final_text, fatal_errors

    if item_type == "file_change":
        if lifecycle != "completed":
            return events, final_text, fatal_errors
        raw_changes = item.get("changes") or []
        changes = []
        if isinstance(raw_changes, dict):
            raw_changes = [raw_changes]
        for change in raw_changes if isinstance(raw_changes, list) else []:
            if isinstance(change, dict):
                path = str(change.get("path") or change.get("file") or "").strip()
                kind = str(change.get("kind") or change.get("type") or "update").strip()
            else:
                path = str(change).strip()
                kind = "update"
            if path:
                changes.append({"path": path, "status": kind})
        detail = "\n".join(f"{item['status']} {item['path']}" for item in changes)
        events.append(_codex_event(
            "file_change",
            "文件变更",
            detail or str(item.get("status") or ""),
            {"item_id": item_id, "changes": changes, "status": item.get("status", "")},
        ))
        return events, final_text, fatal_errors

    if item_type in ("mcp_tool_call", "web_search"):
        name = item.get("tool") or item.get("query") or item.get("name") or item_type
        detail = _codex_text(
            item.get("arguments") or item.get("query") or item.get("result") or ""
        ).strip()
        if lifecycle == "completed":
            events.append(_codex_event(
                "tool_call", f"工具调用: {name}", detail[:4000],
                {"item_id": item_id, "item_type": item_type, "status": item.get("status", "")},
            ))
        return events, final_text, fatal_errors

    if item_type == "todo_list":
        if lifecycle != "completed":
            return events, final_text, fatal_errors
        todos = item.get("items") or []
        lines = []
        for todo in todos if isinstance(todos, list) else []:
            if isinstance(todo, dict):
                text = str(todo.get("text") or todo.get("content") or "").strip()
                mark = "x" if todo.get("completed") else " "
                if text:
                    lines.append(f"[{mark}] {text}")
        if lines:
            events.append(_codex_event("progress", "任务清单", "\n".join(lines[:40])))
        return events, final_text, fatal_errors

    if item_type == "error":
        if lifecycle != "completed":
            return events, final_text, fatal_errors
        message = _codex_text(item.get("message") or item.get("error") or item).strip()
        if message:
            events.append(_codex_event("error", "Codex 错误", message, {"fatal": True}))
            fatal_errors.append(message)
        return events, final_text, fatal_errors

    return events, final_text, fatal_errors


def _parse_codex_object(obj: dict) -> tuple[bool, list[dict], str, list[str], dict]:
    typ = str(obj.get("type") or "")
    events: list[dict] = []
    final_text = ""
    fatal_errors: list[str] = []
    usage: dict = {}

    if typ in ("item.started", "item.updated", "item.completed"):
        item = obj.get("item")
        if not isinstance(item, dict):
            return True, events, final_text, fatal_errors, usage
        lifecycle = typ.split(".", 1)[1]
        events, final_text, fatal_errors = _codex_item_events(lifecycle, item)
        return True, events, final_text, fatal_errors, usage

    if typ in ("agent_message", "assistant_message"):
        text = _codex_text(
            obj.get("message") or obj.get("text") or obj.get("content") or ""
        ).strip()
        if text:
            events.append(_codex_event("text", "模型消息", text, {"item_type": "agent_message"}))
            final_text = text
        return True, events, final_text, fatal_errors, usage

    if typ in ("thread.started", "turn.started"):
        return True, events, final_text, fatal_errors, usage

    if typ == "turn.completed":
        usage = _codex_usage(obj.get("usage") or obj.get("token_usage") or {})
        usage_event = _codex_usage_event(usage)
        if usage_event:
            events.append(usage_event)
        result = _codex_text(obj.get("result") or "").strip()
        if result:
            final_text = result
        return True, events, final_text, fatal_errors, usage

    if typ in ("turn.failed", "error"):
        raw_error = obj.get("error") or obj.get("message") or obj
        if isinstance(raw_error, dict):
            message = _codex_text(
                raw_error.get("message")
                or raw_error.get("detail")
                or raw_error.get("reason")
                or raw_error
            ).strip()
        else:
            message = _codex_text(raw_error).strip()
        message = message or "Codex 返回了明确的错误事件"
        events.append(_codex_event(
            "error",
            "Codex 执行失败" if typ == "turn.failed" else "Codex 错误",
            message,
            {"fatal": True, "event_type": typ},
        ))
        fatal_errors.append(message)
        return True, events, final_text, fatal_errors, usage

    if typ in ("token_count", "usage"):
        raw_usage = obj.get("usage") or obj.get("info") or obj
        if isinstance(raw_usage, dict) and "total_token_usage" in raw_usage:
            raw_usage = raw_usage.get("total_token_usage")
        usage = _codex_usage(raw_usage)
        event = _codex_usage_event(usage)
        if event:
            events.append(event)
        return True, events, final_text, fatal_errors, usage

    return False, events, final_text, fatal_errors, usage


_CONFIG_WARNING = re.compile(
    r"^(?:(?:\[warn(?:ing)?\]|warn(?:ing)?:)\s*)?(?:config(?:uration)?[ _-]warnings?\b|"
    r"(?:experimental|unstable) features enabled:|"
    r"under-development features enabled:|(?:the )?`[^\n`]+` is deprecated\b|"
    r"project config\.toml files are disabled\b|配置警告)",
    re.IGNORECASE,
)


def _is_codex_config_warning(text) -> bool:
    value = str(text or "").strip()
    if not value:
        return False
    if _CONFIG_WARNING.match(value):
        return True
    config = re.search(
        r"config(?:uration)?|setting|option|key|field|配置|设置",
        value,
        re.IGNORECASE,
    )
    ignored = bool(
        re.search(
            r"\b(?:ignor(?:e|ed|ing)|skip(?:ped|ping)?)\b|忽略",
            value,
            re.IGNORECASE,
        )
        and not re.search(
            r"\bnot\s+(?:ignor(?:e|ed|ing)|skip(?:ped|ping)?)\b|(?:不|未)忽略",
            value,
            re.IGNORECASE,
        )
    )
    unknown = re.search(
        r"unrecognized|unknown|unsupported|unused|not (?:recognized|supported|found)|"
        r"不识别|未知",
        value,
        re.IGNORECASE,
    )
    if not (config and unknown):
        return False
    if ignored:
        return True
    return bool(
        re.search(
            r"(?:^|[\s:\[])(?:warn(?:ing)?|警告)(?:[\s:\]]|$)|\[warn(?:ing)?\]",
            value,
            re.IGNORECASE,
        )
    )


def _codex_error_severity(obj: dict) -> str:
    item = obj.get("item") if isinstance(obj.get("item"), dict) else {}
    return str(obj.get("severity") or item.get("severity") or "").strip().lower()


def _codex_stderr_error(stderr: str) -> str:
    for raw in str(stderr or "").splitlines():
        line = raw.strip()
        if not line or _is_codex_config_warning(line):
            continue
        if re.match(
            r"^(?:[^:\n]{1,48}:\s*)?(?:\[error\]|error\s*[:：]|fatal\s*[:：]|"
            r"panic\s*[:：]|exception\s*[:：])",
            line,
            re.IGNORECASE,
        ):
            return line
        if re.search(r"(?:^|[\s:\[])(?:warn(?:ing)?|警告)(?:[\s:\]]|$)", line, re.IGNORECASE):
            continue
    return ""


class CodexOutputParser:
    """Incrementally parse ``codex exec --json`` JSONL output line by line."""

    def __init__(self, *, conflict_codex: bool = False) -> None:
        self.conflict_codex = conflict_codex
        self.events: list[dict] = []
        self.errors: list[str] = []
        self.usage: dict = {}
        self.final_text = ""
        self.structured = False
        self.session_id = ""
        self.config_warning = False
        self.completed = False

    def feed_line(self, line: str) -> dict:
        """Parse one line and return only the fields newly discovered on it."""
        parsed = {
            "recognized": False,
            "structured": False,
            "events": [],
            "text": "",
            "errors": [],
            "usage": {},
            "session_id": "",
        }
        stripped = str(line or "").strip()
        if not stripped:
            return parsed
        try:
            obj = json.loads(stripped)
        except (TypeError, ValueError):
            return parsed
        if not isinstance(obj, dict):
            return parsed
        if obj.get("type") == "thread.started" and obj.get("thread_id"):
            self.session_id = str(obj["thread_id"])
            parsed["session_id"] = self.session_id
        recognized, events, final_text, errors, usage = _parse_codex_object(obj)
        if not recognized:
            return parsed
        self.structured = True
        parsed["recognized"] = True
        parsed["structured"] = True
        if self.conflict_codex:
            typ = obj.get("type")
            if typ == "turn.completed":
                self.completed = True
            if typ == "turn.failed":
                if errors:
                    self.errors.insert(0, errors[0])
            elif errors:
                severity_warning = _codex_error_severity(obj) in ("warning", "warn")
                ignored_warnings = [
                    message for message in errors
                    if _is_codex_config_warning(message) or severity_warning
                ]
                if ignored_warnings:
                    self.config_warning = True
                    warning_set = set(ignored_warnings)
                    events = [
                        _codex_event("progress", "Codex 配置警告", event.get("detail") or "")
                        if event.get("kind") == "error"
                        and (event.get("detail") or "") in warning_set
                        else event
                        for event in events
                    ]
                    errors = [
                        message for message in errors
                        if message not in warning_set
                    ]
        self.events.extend(events)
        if final_text:
            self.final_text = final_text
        for message in errors:
            if message and message not in self.errors:
                self.errors.append(message)
        if usage:
            self.usage = {**self.usage, **usage}
        parsed["events"] = list(events)
        parsed["text"] = final_text
        parsed["errors"] = list(errors)
        parsed["usage"] = dict(usage)
        return parsed

    def result(self) -> dict:
        result = {
            "structured": self.structured,
            "completed": self.completed,
            "text": self.final_text,
            "events": list(self.events),
            "errors": list(self.errors),
            "usage": dict(self.usage),
            "session_id": self.session_id,
        }
        if self.config_warning and not (self.completed or self.final_text or self.errors):
            result["warning_only"] = True
        return result


def parse_codex_output(stdout: str, *, conflict_codex: bool = False) -> dict:
    """Parse ``codex exec --json`` JSONL while remaining safe on plain output."""
    parser = CodexOutputParser(conflict_codex=conflict_codex)
    for line in str(stdout or "").splitlines():
        parser.feed_line(line)
    result = parser.result()
    if not result["structured"]:
        text = str(stdout or "").strip()
        if conflict_codex and text:
            plain = [line.strip() for line in text.splitlines() if line.strip()]
            if plain and all(_is_codex_config_warning(line) for line in plain):
                text = ""
                if not (result["completed"] or result["errors"]):
                    result["warning_only"] = True
        result["text"] = text
    return result


def extract_codex_result(stdout: str) -> str:
    return str(parse_codex_output(stdout).get("text") or "")


def diagnostic_tail(text: str, *, max_lines: int = 20, max_chars: int = 2000) -> str:
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").splitlines()
    tail = "\n".join(lines[-max_lines:]).strip()
    if len(tail) > max_chars:
        tail = tail[-max_chars:]
    return tail


class CliExecutionTimeout(ValueError):
    pass


def execute_cli_agent(
    executor: str,
    prompt: str,
    cwd: str,
    timeout: int | None = 300,
    conn=None,
    *,
    mode: str = "code",
    model: str = "",
    reasoning_effort: str = "",
    on_output=None,
    on_process=None,
    extra_args: list[str] | None = None,
    env_overrides: dict[str, str] | None = None,
    resume_session_id: str = "",
    include_codex_stderr: bool = False,
    conflict_codex: bool = False,
) -> dict:
    """Execute a CLI agent supporting streaming output, readonly mode, and process callbacks."""
    agent_def = None
    if any(b["id"] == executor for b in BUILTIN_AGENTS):
        agent_def = next(b for b in BUILTIN_AGENTS if b["id"] == executor)
    elif executor.startswith("custom:") and conn is not None:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, name, binary, args_template, input_mode, description FROM wb_cli_custom WHERE id = ?",
            (executor,),
        )
        row = cursor.fetchone()
        if row:
            try:
                args_tpl = json.loads(row[3])
            except Exception:
                args_tpl = [row[3]]
            agent_def = {
                "id": row[0],
                "name": row[1],
                "binary": row[2],
                "exec_args": args_tpl,
                "readonly_args": args_tpl,
                "input_mode": row[4],
                "description": row[5],
            }

    if not agent_def:
        raise ValueError(f"未知的执行器: {executor}")

    agent_name = agent_def["name"]
    binary_name = agent_def["binary"]
    input_mode = agent_def.get("input_mode", "arg")

    if mode == "readonly":
        args_template = agent_def.get("readonly_args", agent_def.get("exec_args", []))
        actual_prompt = f"[Readonly Mode] {prompt}"
    else:
        args_template = agent_def.get("exec_args", [])
        actual_prompt = prompt

    if agent_def["id"] in ("aliyun", "offline"):
        rendered_args = []
    else:
        scoped = executor == "codex" and conflict_codex
        rendered_args = build_cli_args(
            agent_def, actual_prompt, cwd, mode=mode, model=model, reasoning_effort=reasoning_effort,
            extra_args=extra_args, resume_session_id="" if scoped else resume_session_id,
        )
        if scoped:
            # Approval is a root option. Sandbox belongs to exec, not resume.
            if resume_session_id:
                pos = rendered_args.index("-s")
                rendered_args = [
                    "exec", *rendered_args[pos:pos + 2], "resume",
                    *rendered_args[1:pos], *rendered_args[pos + 2:-1], resume_session_id, "-",
                ]
            rendered_args[:0] = ["-a", "never"]

    if agent_def["id"] == "aliyun" or agent_def["id"] == "offline":
        stdout_msg = f"[{agent_name}] 模拟执行成功 ({mode}): {actual_prompt}"
        if on_output:
            try:
                on_output("stdout", stdout_msg)
            except Exception:
                pass
        return {
            "ok": True,
            "stdout": stdout_msg,
            "stderr": "",
            "exit_code": 0,
            "binary": "",
        }

    binary_path = None
    if agent_def["id"] == "codex" and codex_adapter is not None:
        try:
            binary_path = codex_adapter.executable()
        except Exception:
            pass
    if not binary_path and binary_name:
        binary_path = shutil.which(binary_name)

    if not binary_path:
        raise ValueError(f"未检测到本机 {agent_name} ({binary_name}), 请先安装或切换其他 Agent。")

    stdin_bytes = None
    if input_mode == "stdin":
        stdin_bytes = actual_prompt.encode("utf-8", errors="replace")

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    stdout_lines = []
    stderr_lines = []

    def emit_codex_stderr_once(text: str):
        if agent_def["id"] != "codex" or not on_output:
            return
        log = text if include_codex_stderr else diagnostic_tail(text)
        if log:
            try:
                on_output("stderr", log)
            except Exception:
                pass

    def reader_thread(stream, stream_name):
        try:
            for line_bytes in stream:
                line_str = line_bytes.decode("utf-8", errors="replace").rstrip("\r\n")
                if stream_name == "stdout":
                    stdout_lines.append(line_str + "\n")
                else:
                    stderr_lines.append(line_str + "\n")
                if (
                    on_output
                    and not (stream_name == "stderr" and agent_def["id"] == "codex")
                ):
                    try:
                        on_output(stream_name, line_str)
                    except Exception:
                        pass
        except Exception:
            pass

    try:
        proc_env = None
        if env_overrides:
            proc_env = os.environ.copy()
            proc_env.update({str(k): str(v) for k, v in env_overrides.items() if str(k).strip()})
        with managed_process(
            [binary_path] + rendered_args,
            stdin=subprocess.PIPE if input_mode == "stdin" else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            creationflags=creationflags,
            env=proc_env,
        ) as proc:
            if on_process:
                try:
                    on_process(proc)
                except Exception:
                    pass

            if input_mode == "stdin" and proc.stdin:
                try:
                    proc.stdin.write(stdin_bytes)
                    proc.stdin.flush()
                except Exception:
                    pass
                finally:
                    try:
                        proc.stdin.close()
                    except Exception:
                        pass

            t_out = threading.Thread(target=reader_thread, args=(proc.stdout, "stdout"), daemon=True)
            t_err = threading.Thread(target=reader_thread, args=(proc.stderr, "stderr"), daemon=True)
            t_out.start()
            t_err.start()
            try:
                proc.wait(timeout=timeout)
                timed_out = False
            except subprocess.TimeoutExpired:
                timed_out = True

        if timed_out:
            t_out.join(timeout=1)
            t_err.join(timeout=1)
            emit_codex_stderr_once("".join(stderr_lines))
            raise CliExecutionTimeout(f"{agent_name} 执行超时 ({timeout}s)")

        t_out.join(timeout=2)
        t_err.join(timeout=2)

    except ValueError as ve:
        raise ve
    except Exception as e:
        raise ValueError(f"{agent_name} 启动或运行异常: {e}")

    full_stdout = "".join(stdout_lines)
    full_stderr = "".join(stderr_lines)
    codex_output = None
    result_text = full_stdout.strip()
    if executor == "codex":
        codex_output = parse_codex_output(full_stdout, conflict_codex=conflict_codex)
        result_text = str(codex_output.get("text") or "").strip()

    if executor == "claude" and re.fullmatch(r"Error: Reached max turns \(\d+\)", full_stdout.strip()):
        raise ValueError(full_stdout.strip())
    completed = bool((codex_output or {}).get("completed"))
    has_result = completed or bool(result_text)
    stderr_error = _codex_stderr_error(full_stderr) if conflict_codex else ""
    if conflict_codex and codex_output and (
        proc.returncode != 0 or codex_output["errors"] or codex_output.get("warning_only")
        or stderr_error or not has_result
    ):
        lines = [line.strip() for line in full_stderr.splitlines()
                 if line.strip() and not _is_codex_config_warning(line.strip())]
        fatal = [line for line in lines if re.search(r"\b(?:error|fatal)\b", line, re.I)]
        reason = (
            next(iter(codex_output["errors"]), "")
            or stderr_error
            or diagnostic_tail("\n".join(fatal or lines) or result_text, max_chars=1200)
        )
        if not reason and codex_output.get("warning_only"):
            reason = "Codex 仅返回配置警告，未收到执行结果"
        if not reason and not has_result:
            reason = "Codex 未返回正常执行结果"
        return {
            "ok": False, "exit_code": proc.returncode,
            "error": f"{agent_name} 执行失败 (code={proc.returncode}): {reason or '未返回错误详情'}",
            "text": result_text, "raw_stdout": full_stdout, "stderr": full_stderr,
            "structured": codex_output["structured"], "structured_events": codex_output["events"],
            "usage": codex_output["usage"], "external_session_id": codex_output["session_id"],
        }
    if proc.returncode != 0:
        explicit_error = (codex_output or {}).get("errors") or []
        stderr_tail = diagnostic_tail(full_stderr, max_lines=20, max_chars=1200)
        emit_codex_stderr_once(full_stderr)
        fallback = result_text if executor == "codex" else full_stdout
        reason = (
            str(explicit_error[0])
            if explicit_error
            else diagnostic_tail(fallback, max_chars=500)
        )
        err_excerpt = "\n".join(
            part for part in (
                reason,
                f"stderr 尾段:\n{stderr_tail}" if stderr_tail else "",
            ) if part
        )
        raise ValueError(f"{agent_name} 执行失败 (code={proc.returncode}): {err_excerpt}")
    if codex_output and codex_output.get("errors"):
        reason = str(codex_output["errors"][0])
        stderr_tail = diagnostic_tail(full_stderr)
        emit_codex_stderr_once(full_stderr)
        suffix = f"\nstderr 尾段:\n{stderr_tail}" if stderr_tail else ""
        raise ValueError(f"{agent_name} 执行失败: {reason}{suffix}")
    if executor == "codex" and not codex_output.get("structured"):
        emit_codex_stderr_once(full_stderr)

    result = {
        "ok": True,
        "stdout": result_text if executor == "codex" else full_stdout,
        "text": result_text,
        "stderr": (
            full_stderr
            if include_codex_stderr or executor != "codex" or not codex_output.get("structured")
            else ""
        ),
        "exit_code": proc.returncode,
        "binary": binary_path,
    }
    if codex_output is not None:
        result.update({
            "raw_stdout": full_stdout,
            "structured": bool(codex_output.get("structured")),
            "structured_events": codex_output.get("events") or [],
            "usage": codex_output.get("usage") or {},
            "external_session_id": codex_output.get("session_id") or "",
        })
    elif executor == "claude":
        for line in full_stdout.splitlines():
            try:
                obj = json.loads(line)
                if obj.get("session_id"):
                    result["external_session_id"] = str(obj["session_id"])
            except Exception:
                pass
    return result
