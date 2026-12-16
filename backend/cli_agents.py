"""CLI Agents Registry & Adapter Module."""
import json
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime, timezone

try:
    import codex_adapter
except ImportError:
    codex_adapter = None


BUILTIN_AGENTS = [
    {
        "id": "codex",
        "name": "Codex CLI",
        "category": "cli",
        "binary": "codex",
        "version_args": ["--version"],
        "exec_args": ["exec", "-s", "workspace-write", "-"],
        "input_mode": "stdin",
        "description": "OpenAI Codex CLI execution engine",
        "color": "#10a37f",
    },
    {
        "id": "claude",
        "name": "Claude Code CLI",
        "category": "cli",
        "binary": "claude",
        "version_args": ["--version"],
        "exec_args": ["-p", "--permission-mode", "acceptEdits", "--no-session-persistence"],
        "input_mode": "stdin",
        "description": "Anthropic Claude Code CLI",
        "color": "#cc785c",
    },
    {
        "id": "gemini",
        "name": "Gemini CLI",
        "category": "cli",
        "binary": "gemini",
        "version_args": ["--version"],
        "exec_args": ["-p", "{prompt}", "--yolo"],
        "input_mode": "arg",
        "description": "Google Gemini CLI",
        "color": "#4285f4",
    },
    {
        "id": "aider",
        "name": "Aider CLI",
        "category": "cli",
        "binary": "aider",
        "version_args": ["--version"],
        "exec_args": ["--yes-always", "--no-auto-commits", "--message", "{prompt}"],
        "input_mode": "arg",
        "description": "Aider AI pair programming CLI",
        "color": "#f59e0b",
    },
    {
        "id": "opencode",
        "name": "OpenCode CLI",
        "category": "cli",
        "binary": "opencode",
        "version_args": ["--version"],
        "exec_args": ["run", "{prompt}"],
        "input_mode": "arg",
        "description": "OpenCode CLI execution engine",
        "color": "#8b5cf6",
    },
    {
        "id": "goose",
        "name": "Goose CLI",
        "category": "cli",
        "binary": "goose",
        "version_args": ["--version"],
        "exec_args": ["run", "--text", "{prompt}"],
        "input_mode": "arg",
        "description": "Goose AI agent CLI",
        "color": "#06b6d4",
    },
    {
        "id": "qwen",
        "name": "Qwen Code CLI",
        "category": "cli",
        "binary": "qwen",
        "version_args": ["--version"],
        "exec_args": ["-p", "{prompt}"],
        "input_mode": "arg",
        "description": "Alibaba Qwen Code CLI",
        "color": "#ec4899",
    },
    {
        "id": "cursor",
        "name": "Cursor Agent CLI",
        "category": "cli",
        "binary": "cursor-agent",
        "version_args": ["--version"],
        "exec_args": ["-p", "{prompt}"],
        "input_mode": "arg",
        "description": "Cursor Agent CLI",
        "color": "#3b82f6",
    },
    {
        "id": "copilot",
        "name": "GitHub Copilot CLI",
        "category": "cli",
        "binary": "copilot",
        "version_args": ["--version"],
        "exec_args": ["-p", "{prompt}"],
        "input_mode": "arg",
        "description": "GitHub Copilot CLI",
        "color": "#6366f1",
    },
    {
        "id": "cline",
        "name": "Cline CLI",
        "category": "cli",
        "binary": "cline",
        "version_args": ["--version"],
        "exec_args": ["{prompt}"],
        "input_mode": "arg",
        "description": "Cline AI coding assistant CLI",
        "color": "#14b8a6",
    },
    {
        "id": "aliyun",
        "name": "内置模型 API",
        "category": "api",
        "binary": "",
        "version_args": [],
        "exec_args": [],
        "input_mode": "arg",
        "description": "内置云端大模型 API 引擎",
        "color": "#ff6a00",
    },
    {
        "id": "offline",
        "name": "离线模拟",
        "category": "offline",
        "binary": "",
        "version_args": [],
        "exec_args": [],
        "input_mode": "arg",
        "description": "本地离线模拟执行器",
        "color": "#64748b",
    },
]


def init_tables(database: str):
    """Initialize wb_cli_custom table in sqlite database."""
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
    conn.commit()
    conn.close()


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
                conn.close()
    return False


def list_agents(conn=None, probe_versions: bool = False) -> list[dict]:
    """List all builtin and custom CLI agents with optional binary path and version probing."""
    should_close = False
    if conn is None:
        db_path = os.path.join("backend", "workbench.db")
        try:
            conn = sqlite3.connect(db_path)
            should_close = True
        except Exception:
            conn = None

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

    results = []

    for b in BUILTIN_AGENTS:
        binary_name = b["binary"]
        binary_path = None
        installed = False

        if b["id"] == "aliyun" or b["id"] == "offline":
            installed = True
            binary_path = ""
        elif b["id"] == "codex" and codex_adapter is not None:
            try:
                binary_path = codex_adapter.executable()
            except Exception:
                binary_path = None
            if not binary_path and binary_name:
                binary_path = shutil.which(binary_name)
            installed = bool(binary_path)
        else:
            if binary_name:
                binary_path = shutil.which(binary_name)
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

        results.append(
            {
                "id": b["id"],
                "name": b["name"],
                "category": b["category"],
                "binary": binary_name,
                "installed": installed,
                "binary_path": binary_path or "",
                "version": version,
                "description": b["description"],
                "color": b.get("color", "#64748b"),
                "custom": False,
                "input_mode": b["input_mode"],
                "args_template": b["exec_args"],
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
                "input_mode": c_input_mode,
                "args_template": args_template,
            }
        )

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


def execute_cli_agent(executor: str, prompt: str, cwd: str, timeout: int = 300, conn=None) -> dict:
    """Execute a CLI agent."""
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
                "input_mode": row[4],
                "description": row[5],
            }

    if not agent_def:
        raise ValueError(f"未知的执行器: {executor}")

    agent_name = agent_def["name"]
    binary_name = agent_def["binary"]
    input_mode = agent_def.get("input_mode", "arg")
    args_template = agent_def.get("exec_args", [])

    if agent_def["id"] == "aliyun" or agent_def["id"] == "offline":
        return {
            "ok": True,
            "stdout": f"[{agent_name}] 模拟执行成功: {prompt}",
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

    rendered_args = []
    for arg in args_template:
        rendered = arg.replace("{prompt}", prompt).replace("{cwd}", cwd)
        rendered_args.append(rendered)

    stdin_arg = None
    if input_mode == "stdin":
        stdin_arg = prompt

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [binary_path] + rendered_args,
            input=stdin_arg,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=creationflags,
        )
    except subprocess.TimeoutExpired:
        raise ValueError(f"{agent_name} 执行超时 ({timeout}s)")
    except Exception as e:
        raise ValueError(f"{agent_name} 启动异常: {e}")

    if proc.returncode != 0:
        err_excerpt = (proc.stderr or proc.stdout or "").strip()[:500]
        raise ValueError(f"{agent_name} 执行失败 (code={proc.returncode}): {err_excerpt}")

    return {
        "ok": True,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "exit_code": 0,
        "binary": binary_path,
    }
