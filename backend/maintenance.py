"""Backend maintenance, health diagnostics, backups, workspace cleanup, and redaction engine."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
import datetime
import hashlib
import json
import os
import pathlib
import platform
import re
import shutil
import sqlite3
import subprocess
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, StrictBool

import aliyun_adapter
import codex_adapter
import worktree_env


class WorkspaceCleanupRequest(BaseModel):
    workspace_ids: list[str] = Field(min_length=1, max_length=100)
    confirmed: StrictBool


class DiagnosticsRequest(BaseModel):
    include_env: bool = True
    include_tools: bool = True
    include_db_stats: bool = True
    include_recent_events: bool = True
    include_workspaces: bool = True
    include_templates: bool = True


def _read_product_version() -> str:
    root = pathlib.Path(__file__).resolve().parent.parent
    ver_path = root / "VERSION"
    try:
        if ver_path.is_file():
            content = ver_path.read_text(encoding="utf-8").strip()
            if content:
                return content
    except Exception:
        pass
    return "1.2.0"


def _run_cmd_version(cmd: list[str], timeout: float = 3.0) -> str:
    try:
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="ignore",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0:
            out = (res.stdout or res.stderr).strip()
            return out.splitlines()[0] if out else "available"
    except Exception:
        pass
    return ""


def _table_row_counts(conn) -> dict[str, int]:
    tables = [
        "wb_repo", "wb_task", "wb_change", "wb_workstream",
        "wb_integration_run", "wb_peer_review", "model_settings", "api_keys"
    ]
    counts = {}
    for t in tables:
        try:
            row = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()
            counts[t] = int(row[0]) if row else 0
        except Exception:
            counts[t] = 0
    return counts


def _disk_info(database_path: pathlib.Path) -> dict[str, Any]:
    parent = database_path.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
        usage = shutil.disk_usage(parent)
        total_mb = usage.total // (1024 * 1024)
        free_mb = usage.free // (1024 * 1024)
    except Exception:
        total_mb = 0
        free_mb = 10000

    test_free_env = os.environ.get("FLOWPILOT_TEST_FREE_MB")
    if test_free_env is not None:
        try:
            free_mb = int(test_free_env)
        except ValueError:
            pass

    warn_threshold_mb = int(os.environ.get("FLOWPILOT_DISK_WARN_MB", "512"))
    low_space = free_mb < warn_threshold_mb
    return {
        "path": str(parent),
        "total_mb": total_mb,
        "free_mb": free_mb,
        "warn_threshold_mb": warn_threshold_mb,
        "low_space": low_space,
    }


def _probe_tools(conn, adapter) -> dict[str, Any]:
    # Codex (bounded wait so health endpoint never hangs on slow CLI login checks)
    codex_avail = False
    codex_hint = ""
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        fn = adapter.probe if (adapter is not None and hasattr(adapter, "probe")) else codex_adapter.probe
        c_res = pool.submit(fn).result(timeout=4.0)
        if isinstance(c_res, dict) and c_res.get("ready"):
            codex_avail = True
        else:
            reason = c_res.get("reason", "") if isinstance(c_res, dict) else ""
            codex_hint = reason or "Codex 适配器未就绪，请检查本机 CLI 路径、登录状态或重新检测。"
    except FuturesTimeoutError:
        codex_hint = "Codex 状态探测超时（>4s），可稍后点击「重新检测」或检查本机 CLI 路径。"
    except Exception as e:
        codex_hint = f"Codex 探针执行异常: {e}"
    finally:
        pool.shutdown(wait=False)

    # Claude
    claude_path = shutil.which("claude")
    claude_avail = claude_path is not None
    claude_hint = "" if claude_avail else "未在系统 PATH 中检测到 claude 可执行文件，若需 Claude 协同请确认安装。"

    # Aliyun
    aliyun_info = {}
    try:
        a_res = aliyun_adapter.probe(conn)
        if isinstance(a_res, dict):
            # filter fingerprint / sensitive fields if any
            filtered = {k: v for k, v in a_res.items() if k != "fingerprint"}
            aliyun_info = filtered
        else:
            aliyun_info = {"ready": False}
    except Exception as e:
        aliyun_info = {"ready": False, "error": str(e)}

    # Git
    git_path = shutil.which("git")
    git_avail = git_path is not None
    git_hint = "" if git_avail else "未在系统 PATH 中检测到 git，版本控制与工作树操作将受限。"

    return {
        "codex": {"available": codex_avail, "hint": codex_hint},
        "claude": {"available": claude_avail, "path": claude_path or "", "hint": claude_hint},
        "aliyun": aliyun_info,
        "git": {"available": git_avail, "path": git_path or "", "hint": git_hint},
    }


_SECRET_MAPPING_KEYS = frozenset({
    "api_key", "token", "secret", "password", "passwd", "authorization",
    "credential", "credentials", "auth", "cookie", "private_key", "secret_key",
})
_SECRET_MAPPING_SUFFIXES = (
    "_token", "_secret", "_password", "_passwd", "_api_key", "_access_key",
    "_private_key", "_secret_key", "_credential", "_credentials",
)


def _is_secret_mapping_key(key: Any) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", "_", str(key).strip().lower()).strip("_")
    return normalized in _SECRET_MAPPING_KEYS or normalized.endswith(_SECRET_MAPPING_SUFFIXES)


def sanitize_value(value: Any) -> tuple[Any, int]:
    if isinstance(value, str):
        redacted_count = 0
        s = value
        stripped = s.strip()
        if stripped.startswith(("{", "[")):
            try:
                parsed_json = json.loads(stripped)
            except (TypeError, ValueError):
                parsed_json = None
            if isinstance(parsed_json, (dict, list)):
                sanitized_json, json_count = sanitize_value(parsed_json)
                if json_count:
                    return json.dumps(sanitized_json, ensure_ascii=False), json_count

        # 1. Private keys
        pk_pattern = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----")
        s, count = pk_pattern.subn("[REDACTED_PRIVATE_KEY]", s)
        redacted_count += count

        # 2. Secret tokens
        token_pattern = re.compile(
            r"(?:sk-|gh[oprus]_|github_pat_|fpkey_|xox[baprs]-|AIza)[A-Za-z0-9_\-]{8,}"
            r"|\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\b"
        )
        s, count = token_pattern.subn("[REDACTED_SECRET]", s)
        redacted_count += count

        # 3. Bearer headers
        bearer_pattern = re.compile(r"Bearer\s+[A-Za-z0-9._\-+/=]{8,}", re.IGNORECASE)
        s, count = bearer_pattern.subn("Bearer [REDACTED_TOKEN]", s)
        redacted_count += count

        # 4. Key-value secrets
        kv_pattern = re.compile(
            r'(?i)(?<![A-Za-z0-9_-])'
            r'((?:[A-Za-z0-9]+[_-])*(?:api[_-]?key|access[_-]?token|refresh[_-]?token|'
            r'id[_-]?token|auth[_-]?token|client[_-]?secret|secret[_-]?key|'
            r'private[_-]?key|password|passwd|authorization|credential|token|secret)|'
            r'x[_-]workbench[_-]token)'
            r'\s*["\']?\s*[:=]\s*["\']?[^\s\",};]+["\']?'
        )
        s, count = kv_pattern.subn(r'\1=[REDACTED]', s)
        redacted_count += count

        # 5. Windows / Unix Usernames in paths
        win_path_pattern = re.compile(r"([A-Za-z]:[\\/]+Users[\\/]+)[^\\/\s\"']+", re.IGNORECASE)
        s, count = win_path_pattern.subn(r'\1<USER>', s)
        redacted_count += count

        unix_path_pattern = re.compile(r"(/Users/|/home/)[^/\s\"']+")
        s, count = unix_path_pattern.subn(r'\1<USER>', s)
        redacted_count += count

        return s, redacted_count
    elif isinstance(value, dict):
        new_dict = {}
        total_count = 0
        for k, v in value.items():
            if _is_secret_mapping_key(k) and v is not None and v != "":
                new_dict[k] = "[REDACTED_SECRET]"
                total_count += 1
                continue
            new_v, c = sanitize_value(v)
            new_dict[k] = new_v
            total_count += c
        return new_dict, total_count
    elif isinstance(value, list):
        new_list = []
        total_count = 0
        for item in value:
            new_item, c = sanitize_value(item)
            new_list.append(new_item)
            total_count += c
        return new_list, total_count
    else:
        return value, 0


def register(router: APIRouter, connect, database: pathlib.Path, adapter=None):
    def _check_write():
        write_enabled = os.environ.get("FLOWPILOT_MAINTENANCE_WRITE", "1") != "0"
        if not write_enabled:
            raise HTTPException(403, "当前处于只读维护模式，写操作已被禁止。")

    @router.get("/maintenance/health")
    def maintenance_health():
        product_version = _read_product_version()
        py_ver = platform.python_version()
        git_ver = _run_cmd_version(["git", "--version"])
        node_ver = _run_cmd_version(["node", "--version"])

        db_path_str = str(database.resolve())
        db_size = database.stat().st_size if database.is_file() else 0
        quick_chk = "ok"
        table_cnts = {}
        try:
            with connect() as conn:
                q_row = conn.execute("PRAGMA quick_check").fetchone()
                if q_row and q_row[0]:
                    quick_chk = str(q_row[0])
                table_cnts = _table_row_counts(conn)
        except Exception as e:
            quick_chk = f"error: {e}"

        disk = _disk_info(database)
        tools = {}
        try:
            with connect() as conn:
                tools = _probe_tools(conn, adapter)
        except Exception:
            tools = {}

        write_enabled = os.environ.get("FLOWPILOT_MAINTENANCE_WRITE", "1") != "0"

        return {
            "product_version": product_version,
            "api_version": "0.4",
            "version_note": "产品版本来源于根目录 VERSION，与 FastAPI 元数据版本独立管理。",
            "python_version": py_ver,
            "git_version": git_ver,
            "node_version": node_ver,
            "database": {
                "path": db_path_str,
                "size_bytes": db_size,
                "quick_check": quick_chk,
                "table_counts": table_cnts,
            },
            "disk": disk,
            "tools": tools,
            "write_enabled": write_enabled,
        }

    @router.get("/maintenance/data-flow")
    def maintenance_data_flow():
        items = [
            {
                "key": "local_repo",
                "title": "本地仓库文件",
                "location": "工作区与绑定代码库目录",
                "leaves_machine": False,
                "when_sent": "仅当用户主动触发同步、代码检索或提交评审时参与本地分析",
                "protection": "完全保存在本地磁盘，不上传至任何第三方服务器",
            },
            {
                "key": "external_cli",
                "title": "外部 CLI 工具",
                "location": "本地环境进程 (Codex / Claude / Git)",
                "leaves_machine": False,
                "when_sent": "本地子进程调用与交互问答",
                "protection": "通过本地进程标准输入输出交互，密钥在内存中隔离",
            },
            {
                "key": "model_providers",
                "title": "在线模型供应商",
                "location": "云端 API 终结点 (如 OpenAI兼容接口 / 阿里云百炼)",
                "leaves_machine": True,
                "when_sent": "当用户发起 AI 对话、代码生成或智能评审请求时按需发送",
                "protection": "传输过程 TLS 加密，供应商遵守隐私承诺，敏感凭据脱敏保护",
            },
            {
                "key": "sessions_history",
                "title": "会话与任务历史",
                "location": "SQLite 数据库文件 (workbench.sqlite3)",
                "leaves_machine": False,
                "when_sent": "不离机，仅本地存储",
                "protection": "本地 SQLite 数据库持久化，受文件系统权限保护",
            },
            {
                "key": "logs_events",
                "title": "运行日志与事件流",
                "location": "内存流与本地数据库记录",
                "leaves_machine": False,
                "when_sent": "不离机",
                "protection": "内部排查与调试使用，支持诊断包脱敏导出",
            },
            {
                "key": "backups_diagnostics",
                "title": "备份与诊断包",
                "location": "backups/ 目录与用户下载文件",
                "leaves_machine": False,
                "when_sent": "仅当用户主动导出诊断 JSON 并分享给技术支持时离机",
                "protection": "导出前经过多维敏感凭据与路径脱敏引擎严格过滤",
            },
        ]
        return {"items": items}

    @router.get("/maintenance/backups")
    def maintenance_backups():
        parent = database.parent
        backups_dir = parent / "backups"
        items = []

        candidates = []
        try:
            if parent.is_dir():
                candidates.extend(parent.glob("*.pre-s*.sqlite3"))
            if backups_dir.is_dir():
                candidates.extend(backups_dir.glob("*.sqlite3"))
        except Exception:
            pass

        seen_paths = set()
        for p in candidates:
            resolved_p = p.resolve()
            if resolved_p in seen_paths:
                continue
            seen_paths.add(resolved_p)
            try:
                st = p.stat()
                size_bytes = st.st_size
                modified = datetime.datetime.fromtimestamp(st.st_mtime, datetime.timezone.utc).isoformat()
            except Exception:
                size_bytes = 0
                modified = ""

            quick_chk = "unknown"
            try:
                with sqlite3.connect(str(p)) as bconn:
                    row = bconn.execute("PRAGMA quick_check").fetchone()
                    if row and row[0]:
                        quick_chk = str(row[0])
            except Exception as e:
                quick_chk = f"error: {e}"

            kind = "pre-upgrade" if ".pre-s" in p.name else "manual-backup"
            restore_cmd = f'scripts/recovery.py restore "{p}" "<new_target_path>"'

            items.append({
                "name": p.name,
                "path": str(resolved_p),
                "kind": kind,
                "size_bytes": size_bytes,
                "modified": modified,
                "quick_check": quick_chk,
                "restore_command": restore_cmd,
            })

        return {
            "database_dir": str(parent.resolve()),
            "items": items,
        }

    @router.post("/maintenance/backup")
    def maintenance_backup():
        _check_write()
        disk = _disk_info(database)
        if disk["low_space"]:
            raise HTTPException(507, "磁盘剩余空间不足，已阻止创建备份以避免损坏。")

        parent = database.parent
        backups_dir = parent / "backups"
        try:
            backups_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            raise HTTPException(500, f"创建备份目录失败: {e}")

        stem = database.stem
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        hex_suffix = os.urandom(3).hex()
        backup_filename = f"{stem}.manual-{stamp}-{hex_suffix}.sqlite3"
        target_path = backups_dir / backup_filename

        try:
            with sqlite3.connect(str(database)) as src_conn:
                with sqlite3.connect(str(target_path)) as dst_conn:
                    src_conn.backup(dst_conn)
        except Exception as e:
            raise HTTPException(500, f"执行在线备份失败: {e}")

        quick_chk = "ok"
        fk_errors = 0
        try:
            with sqlite3.connect(str(target_path)) as vconn:
                q_row = vconn.execute("PRAGMA quick_check").fetchone()
                if q_row and q_row[0]:
                    quick_chk = str(q_row[0])
                fk_rows = vconn.execute("PRAGMA foreign_key_check").fetchall()
                fk_errors = len(fk_rows)
        except Exception as e:
            quick_chk = f"error: {e}"

        sha256_hash = hashlib.sha256()
        try:
            with open(target_path, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    sha256_hash.update(chunk)
            sha256_str = sha256_hash.hexdigest()
        except Exception:
            sha256_str = ""

        try:
            st = target_path.stat()
            size_bytes = st.st_size
            created = datetime.datetime.fromtimestamp(st.st_mtime, datetime.timezone.utc).isoformat()
        except Exception:
            size_bytes = target_path.stat().st_size if target_path.is_file() else 0
            created = datetime.datetime.now(datetime.timezone.utc).isoformat()

        return {
            "name": backup_filename,
            "path": str(target_path.resolve()),
            "size_bytes": size_bytes,
            "sha256": sha256_str,
            "quick_check": quick_chk,
            "foreign_key_errors": fk_errors,
            "created": created,
        }

    @router.get("/maintenance/workspaces")
    def maintenance_workspaces():
        records = []
        try:
            with connect() as conn:
                # check table existence
                tables_meta = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                table_names = {t[0] for t in tables_meta}

                repo_roots = set()
                if "wb_repo" in table_names:
                    r_rows = conn.execute("SELECT root FROM wb_repo").fetchall()
                    for r in r_rows:
                        if r[0]:
                            repo_roots.add(pathlib.Path(r[0]).resolve())

                # wb_change (workspace stored in JSON column `data`)
                if "wb_change" in table_names:
                    for row in conn.execute("SELECT id, status, data FROM wb_change").fetchall():
                        try:
                            payload = json.loads(row[2]) if row[2] else {}
                        except Exception:
                            payload = {}
                        ws = str(payload.get("workspace") or "").strip()
                        if ws:
                            records.append({
                                "source_table": "wb_change",
                                "record_id": str(row[0]),
                                "workspace": ws,
                                "status": str(row[1] or "").lower(),
                            })

                # wb_workstream
                if "wb_workstream" in table_names:
                    ws_cols = {c[1] for c in conn.execute("PRAGMA table_info(wb_workstream)").fetchall()}
                    ws_col = "worktree_path" if "worktree_path" in ws_cols else ("workspace" if "workspace" in ws_cols else None)
                    if ws_col:
                        for row in conn.execute(f"SELECT id, {ws_col}, status FROM wb_workstream WHERE {ws_col} IS NOT NULL AND {ws_col} != ''").fetchall():
                            records.append({
                                "source_table": "wb_workstream",
                                "record_id": str(row[0]),
                                "workspace": str(row[1]),
                                "status": str(row[2] or "").lower(),
                            })
        except Exception:
            repo_roots = set()
            records = []

        active_statuses = {"running", "queued", "pending", "cancelling", "integrating", "draft"}
        pending_review_statuses = {"produced", "ready", "reviewing", "needs_review", "paused_limit", "paused_policy", "conflict"}

        items = []
        seen_ws_ids = set()

        for rec in records:
            ws_path_str = rec["workspace"]
            try:
                ws_path = pathlib.Path(ws_path_str).resolve()
            except Exception:
                ws_path = pathlib.Path(ws_path_str)

            item_id = f"{rec['source_table']}:{rec['record_id']}"
            if item_id in seen_ws_ids:
                continue
            seen_ws_ids.add(item_id)

            status = rec["status"]
            is_protected_repo = False
            for r_root in repo_roots:
                try:
                    if ws_path == r_root or r_root in ws_path.parents or ws_path in r_root.parents:
                        is_protected_repo = True
                        break
                except Exception:
                    pass

            cleanup_status = "cleanable"
            cleanable = True
            reason = "已归档工作区，可安全清理"

            if is_protected_repo:
                cleanup_status = "protected"
                cleanable = False
                reason = "受保护的仓库根目录，禁止清理"
            elif status in active_statuses:
                cleanup_status = "active"
                cleanable = False
                reason = "任务运行或草稿中，禁止清理"
            elif status in pending_review_statuses:
                cleanup_status = "pending_review"
                cleanable = False
                reason = "存在待审或未交付成果，禁止清理"
            elif not ws_path.is_dir():
                cleanup_status = "missing"
                cleanable = False
                reason = "目录已不存在"

            items.append({
                "id": item_id,
                "source_table": rec["source_table"],
                "record_id": rec["record_id"],
                "workspace": ws_path_str,
                "status": status,
                "cleanup_status": cleanup_status,
                "cleanable": cleanable,
                "reason": reason,
            })

        total = len(items)
        cleanable_count = sum(1 for x in items if x["cleanable"])
        protected_or_active = sum(1 for x in items if x["cleanup_status"] in {"protected", "active", "pending_review"})
        missing = sum(1 for x in items if x["cleanup_status"] == "missing")

        return {
            "items": items,
            "summary": {
                "total": total,
                "cleanable": cleanable_count,
                "protected_or_active": protected_or_active,
                "missing": missing,
            },
        }

    @router.post("/maintenance/workspaces/cleanup")
    def maintenance_workspaces_cleanup(body: WorkspaceCleanupRequest):
        _check_write()
        if not body.confirmed:
            raise HTTPException(422, "未确认清理操作。")

        # Fetch current items to validate
        try:
            ws_resp = maintenance_workspaces()
            current_items = {item["id"]: item for item in ws_resp["items"]}
        except Exception as e:
            raise HTTPException(500, f"盘点工作区失败: {e}")

        # Validate all requested IDs
        for wid in body.workspace_ids:
            if wid not in current_items:
                raise HTTPException(409, f"工作区记录 {wid} 不存在或未在盘点列表中。")
            item = current_items[wid]
            if not item["cleanable"]:
                raise HTTPException(409, f"工作区 {wid} 不可清理 ({item['reason']})。")

        cleaned = []
        failed = []

        for wid in body.workspace_ids:
            item = current_items[wid]
            wpath = pathlib.Path(item["workspace"])
            success = False
            err_msg = ""

            # Try git worktree remove --force first if inside a git repo
            repo_candidate = wpath.parent
            git_bin = shutil.which("git")
            if git_bin and wpath.is_dir():
                try:
                    res = subprocess.run(
                        [git_bin, "-C", str(wpath), "rev-parse", "--show-toplevel"],
                        stdin=subprocess.DEVNULL,
                        capture_output=True, text=True, timeout=5, encoding="utf-8", errors="ignore",
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    if res.returncode == 0:
                        top_level = pathlib.Path(res.stdout.strip()).resolve()
                        # If wpath is a worktree of top_level
                        if wpath != top_level:
                            worktree_env.unlink_shared_env(wpath)
                            w_res = subprocess.run(
                                [git_bin, "-C", str(top_level), "worktree", "remove", "--force", str(wpath)],
                                stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=10, encoding="utf-8", errors="ignore",
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            )
                            if w_res.returncode == 0:
                                success = True
                            elif wpath.is_dir():
                                worktree_env.link_shared_env(top_level, wpath)
                except Exception:
                    pass

            if not success and wpath.is_dir():
                try:
                    worktree_env.unlink_shared_env(wpath)
                    shutil.rmtree(wpath)
                    success = True
                except Exception as e:
                    err_msg = str(e)

            if not wpath.is_dir():
                success = True

            if success:
                cleaned.append(wid)
            else:
                failed.append({"id": wid, "error": err_msg or "删除目录失败"})

        return {"cleaned": cleaned, "failed": failed}

    @router.post("/maintenance/diagnostics/preview")
    def maintenance_diagnostics_preview(body: DiagnosticsRequest):
        payload = {}
        if body.include_env:
            payload["environment"] = {
                "product_version": _read_product_version(),
                "api_version": "0.4",
                "python_version": platform.python_version(),
                "platform": platform.platform(),
                "cwd": str(pathlib.Path.cwd()),
            }
        if body.include_tools:
            try:
                with connect() as conn:
                    payload["tools"] = _probe_tools(conn, adapter)
            except Exception:
                payload["tools"] = {}
        if body.include_db_stats:
            try:
                with connect() as conn:
                    payload["database"] = {
                        "path": str(database.resolve()),
                        "size_bytes": database.stat().st_size if database.is_file() else 0,
                        "table_counts": _table_row_counts(conn),
                    }
            except Exception:
                payload["database"] = {}
        if body.include_recent_events:
            events = []
            try:
                with connect() as conn:
                    if "wb_task" in {t[0] for t in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}:
                        rows = conn.execute("SELECT id, root, goal, acceptance, status FROM wb_task ORDER BY rowid DESC LIMIT 20").fetchall()
                        for r in rows:
                            events.append({"id": r[0], "root": r[1], "goal": r[2], "acceptance": r[3], "status": r[4]})
            except Exception:
                pass
            payload["recent_events"] = events
        if body.include_workspaces:
            try:
                payload["workspaces"] = maintenance_workspaces()
            except Exception:
                payload["workspaces"] = {}
        if body.include_templates:
            tpl_keys = []
            try:
                with connect() as conn:
                    if "wb_workflow_template" in {t[0] for t in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}:
                        tpl_keys = [r[0] for r in conn.execute("SELECT key FROM wb_workflow_template ORDER BY key").fetchall()]
            except Exception:
                pass
            payload["templates"] = tpl_keys or ["small-fix", "cross-module-feature", "diff-review", "release-prep"]

        sanitized_payload, redacted_count = sanitize_value(payload)
        json_text = json.dumps(sanitized_payload, ensure_ascii=False, indent=2)
        size_bytes = len(json_text.encode("utf-8"))

        return {
            "scope": body.model_dump(),
            "redacted_count": redacted_count,
            "size_bytes": size_bytes,
            "json_text": json_text,
            "payload": sanitized_payload,
        }

    @router.post("/maintenance/diagnostics/export")
    def maintenance_diagnostics_export(body: DiagnosticsRequest):
        prev = maintenance_diagnostics_preview(body)
        json_text = prev["json_text"]
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        headers = {
            "Content-Disposition": f'attachment; filename="flowpilot-diagnostics-{stamp}.json"'
        }
        return Response(content=json_text, media_type="application/json", headers=headers)
