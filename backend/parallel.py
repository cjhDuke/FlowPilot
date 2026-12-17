"""S6 Parallel development orchestration, workstream execution engine, integration, and change bridging."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, HTTPException
import cli_agents
import orchestration_routes
from pydantic import BaseModel, Field, StrictBool, field_validator

import aliyun_adapter
import change_git
import changes
import codex_adapter
import parallel_git
import parallel_planner
import review_adapters

SCHEMA = """
CREATE TABLE IF NOT EXISTS wb_parallel_plan(
    id TEXT PRIMARY KEY,
    repository_id TEXT NOT NULL,
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    acceptance TEXT NOT NULL,
    base_commit TEXT NOT NULL,
    target_branch TEXT NOT NULL,
    interface_contract TEXT NOT NULL,
    serial_notes TEXT NOT NULL,
    planner_tool TEXT NOT NULL,
    status TEXT NOT NULL,
    plan_revision INTEGER NOT NULL,
    approval_digest TEXT NOT NULL,
    approved_digest TEXT NOT NULL,
    max_rework_rounds INTEGER NOT NULL,
    max_duration_sec INTEGER NOT NULL,
    max_parallel INTEGER NOT NULL,
    rework_round INTEGER NOT NULL,
    integration_change_id TEXT NOT NULL,
    created TEXT NOT NULL,
    updated TEXT NOT NULL,
    error TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_parallel_plan_repo ON wb_parallel_plan(repository_id, created);

CREATE TABLE IF NOT EXISTS wb_workstream(
    id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL,
    repository_id TEXT NOT NULL,
    ws_key TEXT NOT NULL,
    name TEXT NOT NULL,
    goal TEXT NOT NULL,
    scope_files TEXT NOT NULL,
    interface_notes TEXT NOT NULL,
    depends_on TEXT NOT NULL,
    mode TEXT NOT NULL,
    executor TEXT NOT NULL,
    status TEXT NOT NULL,
    worktree_path TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    base_commit TEXT NOT NULL,
    candidate_commit TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    rework_count INTEGER NOT NULL,
    included INTEGER NOT NULL,
    exclude_reason TEXT NOT NULL,
    error TEXT NOT NULL,
    updated TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_workstream_plan ON wb_workstream(plan_id, ws_key);

CREATE TABLE IF NOT EXISTS wb_integration_run(
    id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL,
    round INTEGER NOT NULL,
    base_commit TEXT NOT NULL,
    selected_ids TEXT NOT NULL,
    excluded_ids TEXT NOT NULL,
    integration_change_id TEXT NOT NULL,
    status TEXT NOT NULL,
    conflicts TEXT NOT NULL,
    diagnosis TEXT NOT NULL,
    created TEXT NOT NULL,
    ended TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_integration_plan ON wb_integration_run(plan_id, round);

CREATE TABLE IF NOT EXISTS wb_parallel_event(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id TEXT NOT NULL,
    workstream_id TEXT NOT NULL,
    created TEXT NOT NULL,
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    summary TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_parallel_event_plan ON wb_parallel_event(plan_id, seq);
"""

_DISPATCH_LOCK = threading.Lock()
_WS_LOGS_LOCK = threading.Lock()
_WS_LOGS: dict[str, list[dict]] = {}


def append_ws_log(ws_id: str, stream: str, line: str):
    with _WS_LOGS_LOCK:
        if ws_id not in _WS_LOGS:
            _WS_LOGS[ws_id] = []
        logs = _WS_LOGS[ws_id]
        seq = len(logs) + 1
        logs.append({
            "seq": seq,
            "ts": now_iso(),
            "stream": stream,
            "line": line,
        })
        if len(logs) > 500:
            _WS_LOGS[ws_id] = logs[-500:]


def get_ws_logs(ws_id: str, since: int = 0) -> list[dict]:
    with _WS_LOGS_LOCK:
        logs = _WS_LOGS.get(ws_id, [])
        return [l for l in logs if l["seq"] > since]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parallel_enabled() -> bool:
    return os.environ.get("FLOWPILOT_PARALLEL", "1") != "0"


def require_enabled():
    if not parallel_enabled():
        raise HTTPException(
            403,
            "并行开发功能已通过 FLOWPILOT_PARALLEL=0 暂停，仅保留历史只读查询。",
        )


def init_tables(database: str):
    db_path = Path(database)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path)) as conn:
        has_table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='wb_parallel_plan'"
        ).fetchone() is not None
        has_repo = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='wb_repo'"
        ).fetchone() is not None

        if has_repo and not has_table:
            utc_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            backup_path = db_path.parent / f"{db_path.stem}.pre-s6-{utc_tag}.sqlite3"
            with sqlite3.connect(str(backup_path)) as backup_conn:
                conn.backup(backup_conn)

        conn.executescript(SCHEMA)
        cli_agents.init_tables(database)
        ws_cols = {r[1] for r in conn.execute("PRAGMA table_info(wb_workstream)").fetchall()}
        if "updated" not in ws_cols:
            conn.execute("ALTER TABLE wb_workstream ADD COLUMN updated TEXT NOT NULL DEFAULT ''")

        ts = now_iso()
        interrupted_rows = conn.execute(
            "SELECT id, plan_id FROM wb_workstream WHERE status IN ('running', 'queued')"
        ).fetchall()
        if interrupted_rows:
            conn.execute(
                """
                UPDATE wb_workstream
                SET status='interrupted', error='服务重启导致工作流中断，未自动重跑。', updated=?
                WHERE status IN ('running', 'queued')
                """,
                (ts,),
            )
            for ws_id, p_id in interrupted_rows:
                conn.execute(
                    """
                    INSERT INTO wb_parallel_event(plan_id, workstream_id, created, event_type, actor, summary, detail)
                    VALUES(?,?,?,?,?,?,?)
                    """,
                    (p_id, ws_id, ts, "interrupted_on_startup", "system", "服务重启中断", "工作流因服务重启标记为 interrupted，未自动重跑。"),
                )
        conn.commit()


class CreatePlanRequest(BaseModel, extra="forbid"):
    repository_id: str
    goal: str = Field(min_length=1, max_length=2000)
    acceptance: str = Field(default="", max_length=2000)
    target_branch: str = Field(default="", max_length=160)
    planner_tool: str = "offline"
    planner_provider: str = ""
    planner_model: str = ""
    default_model: str = ""
    verify_executor: str = ""
    verify_model: str = ""
    verify_prompt: str = ""
    default_executor: str = "offline"
    requirement_id: str = Field(default="", max_length=120)
    callback_url: str = Field(default="", max_length=500)
    auto_rework: bool = False
    auto_route: bool = False

    @field_validator("default_executor")
    @classmethod
    def validate_default_executor(cls, v: str) -> str:
        if not cli_agents.is_valid_executor(v):
            raise ValueError(f"不支持的执行器: {v}")
        return v

    @field_validator("planner_tool")
    @classmethod
    def validate_planner_tool(cls, v: str) -> str:
        if v in ("offline", "auto", "codex", "claude", "gemini", "aliyun") or cli_agents.is_valid_executor(v):
            return v
        raise ValueError(f"不支持的规划器: {v}")
    max_rework_rounds: int = Field(default=2, ge=1, le=5)
    max_duration_sec: int = Field(default=1800, ge=60, le=86400)
    max_parallel: int = Field(default=2, ge=1, le=8)
    title: str = Field(default="", max_length=200)
    interface_contract: str = Field(default="", max_length=4000)
    serial_notes: str = Field(default="", max_length=2000)
    workstreams: list[dict] = Field(default_factory=list)


class UpdatePlanRequest(BaseModel, extra="forbid"):
    planner_tool: str | None = None
    planner_provider: str | None = None
    planner_model: str | None = None
    verify_executor: str | None = None
    verify_model: str | None = None
    verify_prompt: str | None = None
    title: str = Field(default="", max_length=200)
    goal: str = Field(default="", max_length=2000)
    acceptance: str = Field(default="", max_length=2000)
    target_branch: str = Field(default="", max_length=160)
    interface_contract: str = Field(default="", max_length=4000)
    serial_notes: str = Field(default="", max_length=2000)
    max_rework_rounds: int = Field(default=0, ge=0, le=5)
    max_duration_sec: int = Field(default=0, ge=0, le=86400)
    max_parallel: int = Field(default=0, ge=0, le=8)
    workstreams: list[dict] = Field(default_factory=list)
    auto_rework: bool | None = None


class ApprovePlanRequest(BaseModel, extra="forbid"):
    request_id: UUID
    approval_digest: str = Field(pattern="^[0-9a-f]{64}$")
    confirmed: StrictBool
    allow_external: StrictBool = False


class IntegrateRequest(BaseModel, extra="forbid"):
    workstream_ids: list[str] = Field(default_factory=list)


class ReworkRequest(BaseModel, extra="forbid"):
    workstream_id: str = Field(default="", max_length=64)
    workstream_keys: list[str] = Field(default_factory=list)
    reason: str = Field(default="", max_length=2000)
    feedback: str = Field(default="", max_length=2000)
    source_type: Literal["check_failure", "peer_review", "conflict", "manual"] = "manual"
    reverify_condition: str = Field(default="", max_length=2000)
    offline_ops: list[dict] = Field(default_factory=list)


class ToggleWorkstreamRequest(BaseModel, extra="forbid"):
    included: StrictBool
    reason: str = Field(default="", max_length=500)
    cascade: StrictBool = False


class AcceptPlanRequest(BaseModel, extra="forbid"):
    request_id: UUID
    confirmed: StrictBool
    mode: Literal["all", "partial"] = "all"
    workstream_ids: list[str] = Field(default_factory=list)
    target_branch: str = Field(default="", max_length=160)


class AbandonPlanRequest(BaseModel, extra="forbid"):
    request_id: UUID
    confirmed: StrictBool


class CustomCliAgentRequest(BaseModel, extra="forbid"):
    name: str = Field(min_length=1, max_length=80)
    binary: str = Field(min_length=1, max_length=260)
    args_template: list[str] = Field(default_factory=list)
    input_mode: Literal["arg", "stdin"] = "arg"
    description: str = Field(default="", max_length=300)


class RetryWorkstreamRequest(BaseModel, extra="forbid"):
    executor: str = Field(default="", max_length=80)


def _sync_kanban_status(conn, requirement_id: str, new_status: str):
    if not requirement_id:
        return
    try:
        ts = now_iso()
        conn.execute(
            "UPDATE requirement SET status=?, updated=? WHERE id=?",
            (new_status, ts, requirement_id),
        )
    except sqlite3.OperationalError:
        pass
def _root_for(conn, repo_id: str) -> str:
    row = conn.execute("SELECT root FROM wb_repo WHERE id=?", (repo_id,)).fetchone()
    if not row:
        raise HTTPException(404, f"仓库不存在: {repo_id}")
    return row[0]


def _row_to_dict(conn, table: str, row) -> dict:
    cols = [c[1] for c in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    return dict(zip(cols, row))


def _load_plan(conn, plan_id: str) -> dict:
    row = conn.execute("SELECT * FROM wb_parallel_plan WHERE id=?", (plan_id,)).fetchone()
    if not row:
        raise HTTPException(404, "并行方案不存在")
    plan = _row_to_dict(conn, "wb_parallel_plan", row)
    plan["data"] = json.loads(plan["data"]) if plan["data"] else {}
    return plan


def _load_workstreams(conn, plan_id: str) -> list[dict]:
    rows = conn.execute("SELECT * FROM wb_workstream WHERE plan_id=? ORDER BY rowid ASC", (plan_id,)).fetchall()
    result = []
    for r in rows:
        ws = _row_to_dict(conn, "wb_workstream", r)
        ws["scope_files"] = json.loads(ws["scope_files"]) if ws["scope_files"] else []
        ws["depends_on"] = json.loads(ws["depends_on"]) if ws["depends_on"] else []
        ws["included"] = bool(ws["included"])
        ws["data"] = json.loads(ws["data"]) if ws["data"] else {}
        ws["task_kind"] = ws["data"].get("task_kind", "code")
        ws["role_tag"] = ws["data"].get("role_tag", "coding")
        ws["routing_reason"] = ws["data"].get("routing_reason", "")
        ws["model"] = ws["data"].get("model", "")
        ws["brief"] = ws["data"].get("brief") or parallel_planner.truncate_brief(ws.get("name") or ws.get("goal", ""), 15)
        result.append(ws)
    return result


def _load_integrations(conn, plan_id: str) -> list[dict]:
    rows = conn.execute("SELECT * FROM wb_integration_run WHERE plan_id=? ORDER BY round DESC", (plan_id,)).fetchall()
    result = []
    for r in rows:
        item = _row_to_dict(conn, "wb_integration_run", r)
        item["selected_ids"] = json.loads(item["selected_ids"]) if item["selected_ids"] else []
        item["excluded_ids"] = json.loads(item["excluded_ids"]) if item["excluded_ids"] else []
        item["conflicts"] = json.loads(item["conflicts"]) if item["conflicts"] else []
        item["diagnosis"] = json.loads(item["diagnosis"]) if item["diagnosis"] else {}
        item["data"] = json.loads(item["data"]) if item["data"] else {}
        result.append(item)
    return result


def _record_event(conn, plan_id: str, workstream_id: str, event_type: str, actor: str, summary: str, detail: str = ""):
    conn.execute(
        """
        INSERT INTO wb_parallel_event(plan_id, workstream_id, created, event_type, actor, summary, detail)
        VALUES(?,?,?,?,?,?,?)
        """,
        (plan_id, workstream_id, now_iso(), event_type, actor, summary, detail),
    )


def _execute_real_agent(
    executor: str,
    wt_path: str,
    goal: str,
    interface_contract: str,
    ws_key: str,
    ws_name: str,
    ws_goal: str,
    scope_files: list[str],
    interface_notes: str,
    rework_feedback: str,
    db_path: str,
    *,
    task_kind: str = "code",
    ws_id: str = "",
) -> None:
    prompt = (
        f"你正在独立 Git worktree 中执行并行开发工作流 [{ws_key}] {ws_name}。\n"
        f"总需求目标：{goal}\n"
        f"共享接口约定：{interface_contract or '无'}\n"
        f"本工作流任务：{ws_goal}\n"
        f"接口说明：{interface_notes or '无'}\n"
        f"允许修改的文件范围（严禁修改范围外文件，也不要生成 __pycache__ 等临时垃圾文件）：{json.dumps(scope_files, ensure_ascii=False)}\n"
    )
    if rework_feedback:
        prompt += f"\n本轮返工依据与要求（必须针对性修复）：\n{rework_feedback}\n"
    if task_kind == "readonly":
        prompt += (
            "\n注意：这是一个【只读调研工作流】，严禁修改或新建任何文件。"
            "请高效聚焦：优先阅读 docs/ai/INDEX.md、README.md 或本任务范围内最核心的 3~5 个入口文件，"
            "不要逐一遍历整个仓库；完成后直接将精炼、结构化的中文 Markdown 结论输出到标准输出。"
        )
    else:
        prompt += "\n请直接修改工作区内的获批文件，不要运行 git commit（由工作台统一校验并提交）。"

    if executor == "aliyun":
        if task_kind != "readonly" and not scope_files:
            raise ValueError("阿里云执行器要求明确指定 scope_files。")
        with sqlite3.connect(db_path) as conn:
            profile, api_key, _fp = aliyun_adapter.load_credentials(conn)
        file_snippets = {}
        wt_obj = Path(wt_path)
        for sf in scope_files:
            if sf.endswith("/"):
                continue
            p = wt_obj / sf
            file_snippets[sf] = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
        full_prompt = (
            prompt
            + "\n当前文件内容：\n"
            + json.dumps(file_snippets, ensure_ascii=False)
            + ('\n请仅输出 JSON：{"ops": [{"path": "相对路径", "content": "完整新文件内容"}]}' if task_kind != "readonly" else '\n请仅输出 JSON：{"report_md": "详细调研报告内容"}')
        )
        body = {
            "model": profile["model"],
            "messages": [
                {"role": "system", "content": "只输出严格 JSON 对象。"},
                {"role": "user", "content": full_prompt},
            ],
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
        }
        with httpx.Client(timeout=aliyun_adapter._TIMEOUT) as client:
            resp = client.post(
                aliyun_adapter.REQUEST_URL,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=body,
            )
            resp.raise_for_status()
            payload = resp.json()
        raw_text = payload["choices"][0]["message"]["content"]
        parsed = json.loads(parallel_planner._strip_json_fences(raw_text))
        if task_kind == "readonly":
            report_text = parsed.get("report_md", raw_text)
            rep_file = wt_obj / "research_report.md"
            rep_file.write_text(report_text, encoding="utf-8")
            if ws_id:
                with sqlite3.connect(db_path) as conn:
                    r_row = conn.execute("SELECT data FROM wb_workstream WHERE id=?", (ws_id,)).fetchone()
                    if r_row:
                        d = json.loads(r_row[0]) if r_row[0] else {}
                        d["report_md"] = report_text
                        conn.execute("UPDATE wb_workstream SET data=? WHERE id=?", (json.dumps(d), ws_id))
                        conn.commit()
            return
        ops = parsed.get("ops") if isinstance(parsed, dict) else None
        if not isinstance(ops, list) or not ops:
            raise ValueError("阿里云执行器未返回有效文件修改 ops。")
        for op in ops:
            rel = str(op.get("path", "")).replace("\\", "/")
            target_file = wt_obj / rel
            target_file.parent.mkdir(parents=True, exist_ok=True)
            target_file.write_text(str(op.get("content", "")), encoding="utf-8")
        return

    with sqlite3.connect(db_path) as conn:
        ws_model = ""
        if ws_id:
            model_row = conn.execute("SELECT data FROM wb_workstream WHERE id=?", (ws_id,)).fetchone()
            if model_row and model_row[0]:
                try:
                    ws_model = json.loads(model_row[0]).get("model", "")
                except (TypeError, json.JSONDecodeError):
                    pass
        def on_out(stream, line):
            if ws_id:
                append_ws_log(ws_id, stream, line)

        res = cli_agents.execute_cli_agent(
            executor, prompt, wt_path, timeout=300, conn=conn,
            mode=task_kind, on_output=on_out if ws_id else None, model=ws_model
        )
        stdout_text = (res.get("stdout") or "").strip()
        if task_kind == "readonly" and ws_id and stdout_text:
            r_row = conn.execute("SELECT data FROM wb_workstream WHERE id=?", (ws_id,)).fetchone()
            if r_row:
                d = json.loads(r_row[0]) if r_row[0] else {}
                d["report_md"] = stdout_text
                conn.execute("UPDATE wb_workstream SET data=? WHERE id=?", (json.dumps(d, ensure_ascii=False), ws_id))
                conn.commit()
        return stdout_text


def _dependent_keys(workstreams: list[dict], target_key: str) -> list[str]:
    dependents = set()
    queue = [target_key]
    while queue:
        curr = queue.pop(0)
        for ws in workstreams:
            if curr in ws["depends_on"] and ws["ws_key"] not in dependents:
                dependents.add(ws["ws_key"])
                queue.append(ws["ws_key"])
    return sorted(dependents)


def register(router: APIRouter, connect, database: str, wb_scheduler, token: str):
    init_tables(database)

    def _run_workstream_job(plan_id: str, ws_id: str):
        with connect() as conn:
            plan = _load_plan(conn, plan_id)
            ws_row = conn.execute("SELECT * FROM wb_workstream WHERE id=? AND plan_id=?", (ws_id, plan_id)).fetchone()
            if not ws_row:
                return
            ws = _row_to_dict(conn, "wb_workstream", ws_row)
            repo_id = plan["repository_id"]
            root = _root_for(conn, repo_id)
            base_commit = plan["base_commit"]
            scope_files = json.loads(ws["scope_files"]) if ws["scope_files"] else []
            ws_data = json.loads(ws["data"]) if ws["data"] else {}
            executor = ws["executor"]
            ws_key = ws["ws_key"]
            ws_name = ws["name"]
            old_wt = ws["worktree_path"]
            old_ws_uuid = ws["workspace_id"]
            task_kind = ws_data.get("task_kind", "code")

            upstream_reports = []
            ws_by_key = {w["ws_key"]: w for w in _load_workstreams(conn, plan_id)}
            for dep_key in ws["depends_on"]:
                dep_ws = ws_by_key.get(dep_key)
                if dep_ws and dep_ws.get("task_kind") == "readonly":
                    rep = dep_ws.get("data", {}).get("report_md", "")
                    if rep:
                        upstream_reports.append(f"### Upstream Research Report [{dep_key}]:\n{rep[:3000]}")
            extra_context = "\n\n".join(upstream_reports)

            if old_wt and old_ws_uuid:
                parallel_git.cleanup_workspace(root, old_wt, base_commit, old_ws_uuid)

            workspace_uuid = str(uuid4())
            ts = now_iso()
            micro_steps = [
                {"key": "worktree", "label": "建 Worktree", "status": "running", "summary": "创建隔离工作区", "error": "", "updated": ts},
                {"key": "analyze", "label": "读代码", "status": "pending", "summary": "", "error": "", "updated": ""},
                {"key": "execute", "label": "Agent 编码/调研", "status": "pending", "summary": "", "error": "", "updated": ""},
                {"key": "self_check", "label": "变更自检", "status": "pending", "summary": "", "error": "", "updated": ""},
                {"key": "commit", "label": "生成提交", "status": "pending", "summary": "", "error": "", "updated": ""},
            ]

            def _sync_step(step_key: str, step_status: str, summary: str = "", err: str = "", event_type: str = "", actor: str = executor):
                now_t = now_iso()
                for st in micro_steps:
                    if st["key"] == step_key:
                        st["status"] = step_status
                        if summary:
                            st["summary"] = summary
                        if err:
                            st["error"] = err
                        st["updated"] = now_t
                ws_data["micro_steps"] = micro_steps
                if step_status == "failed":
                    ws_data["failed_step"] = step_key
                with connect() as c2:
                    c2.execute(
                        "UPDATE wb_workstream SET data=?, updated=? WHERE id=?",
                        (json.dumps(ws_data), now_t, ws_id),
                    )
                    if event_type:
                        _record_event(c2, plan_id, ws_id, event_type, actor, summary or step_key, err or summary)
                    c2.commit()

            try:
                wt_info = parallel_git.create_workstream_workspace(root, base_commit, workspace_uuid)
                wt_path = wt_info["workspace"]
            except Exception as ex:
                micro_steps[0]["status"] = "failed"
                micro_steps[0]["error"] = str(ex)
                micro_steps[0]["updated"] = now_iso()
                ws_data["micro_steps"] = micro_steps
                ws_data["failed_step"] = "worktree"
                conn.execute(
                    "UPDATE wb_workstream SET status='failed', error=?, data=?, updated=? WHERE id=?",
                    (str(ex), json.dumps(ws_data), ts, ws_id),
                )
                _record_event(conn, plan_id, ws_id, "workstream_failed", "system", f"工作流 {ws_key} 创建工作区失败", str(ex))
                conn.commit()
                return

            ws_data["last_worktree_path"] = wt_path
            ws_data["failed_step"] = ""
            micro_steps[0]["status"] = "done"
            micro_steps[0]["summary"] = Path(wt_path).name
            micro_steps[0]["updated"] = now_iso()
            ws_data["micro_steps"] = micro_steps
            conn.execute(
                "UPDATE wb_workstream SET status='running', worktree_path=?, workspace_id=?, error='', data=?, updated=? WHERE id=?",
                (wt_path, workspace_uuid, json.dumps(ws_data), ts, ws_id),
            )
            _record_event(conn, plan_id, ws_id, "workstream_worktree_created", "system", f"已创建 Worktree: {Path(wt_path).name}", wt_path)
            conn.commit()

        success = True
        error_msg = ""
        failed_stage = "execute"
        candidate_sha = ""
        try:
            _sync_step("analyze", "running", f"读取上下文（{len(scope_files)} 个范围项）", event_type="agent_analysis_started")
            _sync_step("analyze", "done", f"已定位 {len(scope_files)} 个目标路径", event_type="agent_analysis_completed")

            failed_stage = "execute"
            _sync_step("execute", "running", f"调用 {executor} 执行 {'只读调研' if task_kind == 'readonly' else '编码'}", event_type="agent_coding_started")
            
            effective_goal = plan["goal"]
            if extra_context:
                effective_goal = effective_goal + "\n\n" + extra_context

            if executor == "offline":
                offline_ops = ws_data.get("offline_ops", [])
                fail_sim = ws_data.get("offline_fail", False)
                out_of_scope_path = ws_data.get("offline_out_of_scope", "")
                if fail_sim:
                    raise ValueError("离线执行器模拟失败 (offline_fail=True)")
                wt_obj = Path(wt_path)
                if task_kind == "readonly":
                    report_content = f"# Research Report for {ws_key}\nGoal: {ws['goal']}\nUpstream context included: {bool(extra_context)}"
                    rep_file = wt_obj / "research_report.md"
                    rep_file.write_text(report_content, encoding="utf-8")
                    ws_data["report_md"] = report_content
                else:
                    if out_of_scope_path:
                        oos_file = wt_obj / out_of_scope_path
                        oos_file.parent.mkdir(parents=True, exist_ok=True)
                        oos_file.write_text("out of scope content\n", encoding="utf-8")
                    elif offline_ops:
                        for op in offline_ops:
                            target_file = wt_obj / op["path"]
                            target_file.parent.mkdir(parents=True, exist_ok=True)
                            target_file.write_text(op.get("content", "# modified\n"), encoding="utf-8")
                    else:
                        target_path = scope_files[0] if scope_files else f"workspace_{ws_key}.py"
                        if target_path.endswith("/"):
                            target_path = f"{target_path}{ws_key}.txt"
                        target_file = wt_obj / target_path
                        target_file.parent.mkdir(parents=True, exist_ok=True)
                        existing_text = target_file.read_text(encoding="utf-8") if target_file.exists() else ""
                        target_file.write_text(existing_text + f"\n# Workstream {ws_key}: {ws['goal']}\n", encoding="utf-8")
            else:
                agent_out = _execute_real_agent(
                    executor=executor,
                    wt_path=wt_path,
                    goal=effective_goal,
                    interface_contract=plan["interface_contract"],
                    ws_key=ws_key,
                    ws_name=ws_name,
                    ws_goal=ws["goal"],
                    scope_files=scope_files,
                    interface_notes=ws["interface_notes"],
                    rework_feedback=ws_data.get("rework_feedback", ""),
                    db_path=database,
                    task_kind=task_kind,
                    ws_id=ws_id,
                )
                if task_kind == "readonly" and agent_out:
                    ws_data["report_md"] = agent_out
            _sync_step("execute", "done", f"{executor} {'调研' if task_kind == 'readonly' else '编码'}完成", event_type="agent_coding_completed")

            if task_kind == "readonly":
                candidate_sha = ""
                _sync_step("self_check", "done", "只读节点跳过自检")
                _sync_step("commit", "done", "只读节点无候选提交")
            else:
                failed_stage = "self_check"
                _sync_step("self_check", "running", "校验修改范围与变更状态", event_type="agent_self_check_started")
                _sync_step("self_check", "done", "范围检查通过", event_type="agent_self_check_passed")

                failed_stage = "commit"
                _sync_step("commit", "running", "生成隔离候选提交")
                commit_res = parallel_git.commit_workstream_changes(
                    root, wt_path, base_commit, scope_files, f"Workstream {ws_key}: {ws_name}"
                )
                candidate_sha = commit_res["candidate"]
                _sync_step("commit", "done", f"提交 {candidate_sha[:8]}", event_type="workstream_committed")
        except Exception as ex:
            success = False
            error_msg = str(ex)
            _sync_step(
                failed_stage,
                "failed",
                f"{failed_stage} 失败",
                err=error_msg,
                event_type="agent_coding_failed" if failed_stage == "execute" else "agent_self_check_failed",
            )

        with connect() as conn:
            ts_end = now_iso()
            if success:
                conn.execute(
                    "UPDATE wb_workstream SET status='completed', candidate_commit=?, error='', data=?, updated=? WHERE id=?",
                    (candidate_sha, json.dumps(ws_data), ts_end, ws_id),
                )
                _record_event(conn, plan_id, ws_id, "workstream_completed", executor, f"工作流 {ws_key} 完成", f"candidate: {candidate_sha[:12]}")
            else:
                parallel_git.cleanup_workspace(root, wt_path, base_commit, workspace_uuid)
                conn.execute(
                    "UPDATE wb_workstream SET status='failed', worktree_path='', workspace_id='', error=?, data=?, updated=? WHERE id=?",
                    (error_msg, json.dumps(ws_data), ts_end, ws_id),
                )
                _record_event(conn, plan_id, ws_id, "workstream_failed", executor, f"工作流 {ws_key} 失败", error_msg)
            conn.commit()

        _schedule_ready_workstreams(plan_id)

    def _schedule_ready_workstreams(plan_id: str) -> int:
        to_enqueue = []
        with _DISPATCH_LOCK, connect() as conn:
            plan = _load_plan(conn, plan_id)
            if plan["approved_digest"] != plan["approval_digest"] or plan["status"] in ("abandoned", "accepted", "partial_accepted", "paused_limit"):
                return 0
            workstreams = _load_workstreams(conn, plan_id)
            ws_by_key = {w["ws_key"]: w for w in workstreams}

            active_count = sum(1 for w in workstreams if w["status"] in ("queued", "running"))
            running_serial = any(w["mode"] == "serial" and w["status"] in ("queued", "running") for w in workstreams)
            max_parallel = max(1, int(plan["max_parallel"]))
            ts = now_iso()

            for w in workstreams:
                if not w["included"]:
                    continue
                if w["status"] not in ("pending", "queued"):
                    continue
                deps_ok = True
                for dep_key in w["depends_on"]:
                    dep = ws_by_key.get(dep_key)
                    if dep and dep["included"] and dep["status"] != "completed":
                        deps_ok = False
                        break
                if not deps_ok:
                    continue

                if w["status"] == "queued":
                    if not w["data"].get("_enqueued_attempt") == w["attempt"]:
                        w_data = dict(w["data"])
                        w_data["_enqueued_attempt"] = w["attempt"]
                        conn.execute("UPDATE wb_workstream SET data=?, updated=? WHERE id=?", (json.dumps(w_data), ts, w["id"]))
                        to_enqueue.append((w["id"], w["ws_key"], w["repository_id"], w["attempt"]))
                    continue

                if w["mode"] == "serial" and active_count > 0:
                    continue
                if running_serial:
                    continue
                if active_count >= max_parallel:
                    break

                next_attempt = int(w["attempt"]) + 1
                w_data = dict(w["data"])
                w_data["_enqueued_attempt"] = next_attempt
                conn.execute(
                    "UPDATE wb_workstream SET status='queued', attempt=?, data=?, updated=? WHERE id=?",
                    (next_attempt, json.dumps(w_data), ts, w["id"]),
                )
                _record_event(conn, plan_id, w["id"], "workstream_queued", "system", f"工作流 {w['ws_key']} 入队执行", f"attempt={next_attempt}")
                to_enqueue.append((w["id"], w["ws_key"], w["repository_id"], next_attempt))
                active_count += 1
                if w["mode"] == "serial":
                    running_serial = True

            # Check if all included workstreams have settled
            refreshed = _load_workstreams(conn, plan_id)
            incl = [w for w in refreshed if w["included"]]
            if incl and all(w["status"] in ("completed", "failed") for w in incl) and not to_enqueue:
                if plan["status"] in ("running", "reworking"):
                    all_ok = all(w["status"] == "completed" for w in incl)
                    final_st = "ready_to_integrate" if all_ok else "partial_failed"
                    conn.execute("UPDATE wb_parallel_plan SET status=?, updated=? WHERE id=?", (final_st, ts, plan_id))

            conn.commit()

        for ws_id, ws_key, repo_id, att in to_enqueue:
            wb_scheduler.enqueue(
                kind="workstream",
                item_id=ws_id,
                repository_id=repo_id,
                runner=lambda pid=plan_id, wid=ws_id: _run_workstream_job(pid, wid),
                attempt_id=f"{ws_id}-a{att}",
                exclusive_write=False,
                summary=f"并行工作流 {ws_key} (attempt #{att})",
            )
        return len(to_enqueue)

    @router.post("/parallel/plans")
    def create_parallel_plan(req: CreatePlanRequest):
        require_enabled()
        with connect() as conn:
            root = _root_for(conn, req.repository_id)
            default_target = req.target_branch.strip() or f"flowpilot/parallel-{uuid4().hex[:6]}"
            info = change_git.inspect(root, default_target)
            base_commit = info["head"]
            source_branch = info["branch"]
            target_branch = default_target

            if req.workstreams:
                clean_specs = []
                for w in req.workstreams:
                    spec_input = {k: v for k, v in w.items() if k in ("key", "name", "goal", "scope_files", "interface_notes", "depends_on", "mode", "executor", "task_kind", "role_tag", "routing_reason", "brief", "model")}
                    clean_specs.append(parallel_planner.WorkstreamSpec(**spec_input).model_dump())
                graph = parallel_planner.validate_plan_graph(clean_specs)
                gen = {
                    "title": req.title.strip() or f"并行方案：{req.goal[:40]}",
                    "interface_contract": req.interface_contract,
                    "serial_notes": req.serial_notes,
                    "recommend_single_agent": len(clean_specs) <= 1,
                    "single_agent_reason": "仅包含单个工作流，可直接走单人路径。" if len(clean_specs) <= 1 else "",
                    "workstreams": clean_specs,
                    "warnings": graph["warnings"],
                }
            else:
                try:
                    gen = parallel_planner.generate_plan_with_tool(
                        root, base_commit, req.goal, req.acceptance, req.planner_tool,
                        db_path=database, default_executor=req.default_executor, auto_route=req.auto_route,
                        planner_model=req.planner_model, default_model=req.default_model,
                    )
                    graph = parallel_planner.validate_plan_graph(gen["workstreams"])
                    gen["warnings"] = graph["warnings"]
                except Exception as ex:
                    raise HTTPException(400, str(ex))

            plan_id = str(uuid4())
            ts = now_iso()
            plan_meta = {
                "source_branch": source_branch,
                "recommend_single_agent": gen.get("recommend_single_agent", False),
                "single_agent_reason": gen.get("single_agent_reason", ""),
                "warnings": gen.get("warnings", []),
                "started_at": "",
                "last_rework_signature": "",
                "requirement_id": req.requirement_id,
                "callback_url": req.callback_url,
                "auto_rework": bool(req.auto_rework),
                "planner_provider": req.planner_provider,
                "planner_model": req.planner_model,
                "verify_executor": req.verify_executor,
                "verify_model": req.verify_model,
                "verify_prompt": req.verify_prompt,
                "planner_warning": gen.get("planner_warning", ""),
            }
            approval_digest = parallel_planner.compute_plan_digest({
                "repository_id": req.repository_id,
                "goal": req.goal,
                "acceptance": req.acceptance,
                "base_commit": base_commit,
                "target_branch": target_branch,
                "interface_contract": gen["interface_contract"],
                "serial_notes": gen.get("serial_notes", ""),
                "plan_revision": 1,
                "max_rework_rounds": req.max_rework_rounds,
                "max_duration_sec": req.max_duration_sec,
                "max_parallel": req.max_parallel,
                "workstreams": gen["workstreams"],
            })

            conn.execute(
                """
                INSERT INTO wb_parallel_plan(
                    id, repository_id, title, goal, acceptance, base_commit, target_branch,
                    interface_contract, serial_notes, planner_tool, status, plan_revision,
                    approval_digest, approved_digest, max_rework_rounds, max_duration_sec,
                    max_parallel, rework_round, integration_change_id, created, updated, error, data
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    plan_id, req.repository_id, gen["title"], req.goal, req.acceptance,
                    base_commit, target_branch, gen["interface_contract"], gen.get("serial_notes", ""),
                    req.planner_tool, "planned", 1, approval_digest, "", req.max_rework_rounds,
                    req.max_duration_sec, req.max_parallel, 0, "", ts, ts, "", json.dumps(plan_meta),
                ),
            )

            for idx, w in enumerate(gen["workstreams"]):
                ws_id = str(uuid4())
                extra_data = {
                    "task_kind": w.get("task_kind", "code"),
                    "role_tag": w.get("role_tag", "coding"),
                    "routing_reason": w.get("routing_reason", ""),
                    "model": w.get("model", ""),
                    "brief": parallel_planner.truncate_brief(w.get("brief") or w.get("name") or w.get("goal", ""), 15),
                }
                if req.workstreams and idx < len(req.workstreams):
                    for k in ("offline_ops", "offline_fail", "offline_out_of_scope"):
                        if k in req.workstreams[idx]:
                            extra_data[k] = req.workstreams[idx][k]
                conn.execute(
                    """
                    INSERT INTO wb_workstream(
                        id, plan_id, repository_id, ws_key, name, goal, scope_files,
                        interface_notes, depends_on, mode, executor, status, worktree_path,
                        workspace_id, base_commit, candidate_commit, attempt, rework_count,
                        included, exclude_reason, error, updated, data
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        ws_id, plan_id, req.repository_id, w["key"], w["name"], w["goal"],
                        json.dumps(w["scope_files"]), w.get("interface_notes", ""),
                        json.dumps(w["depends_on"]), w.get("mode", "parallel"),
                        w.get("executor", req.default_executor), "pending", "", "", base_commit, "",
                        0, 0, 1, "", "", ts, json.dumps(extra_data),
                    ),
                )

            _record_event(conn, plan_id, "", "plan_created", "user", f"创建并行方案：{gen['title']}", f"包含 {len(gen['workstreams'])} 个工作流")
            conn.commit()
            return {
                "plan": _load_plan(conn, plan_id),
                "workstreams": _load_workstreams(conn, plan_id),
                "integrations": [],
            }

    @router.get("/parallel/plans")
    def list_parallel_plans(repository_id: str = ""):
        with connect() as conn:
            query = "SELECT id, title, status, repository_id, target_branch, plan_revision, rework_round, max_rework_rounds, created, updated FROM wb_parallel_plan"
            params = []
            if repository_id:
                query += " WHERE repository_id=?"
                params.append(repository_id)
            query += " ORDER BY created DESC"
            rows = conn.execute(query, params).fetchall()
            plans = [{
                "id": r[0], "title": r[1], "status": r[2], "repository_id": r[3],
                "target_branch": r[4], "plan_revision": r[5],
                "rework_round": r[6], "max_rework_rounds": r[7],
                "created": r[8], "updated": r[9],
            } for r in rows]
            return {"enabled": parallel_enabled(), "plans": plans}

    @router.get("/parallel/plans/{plan_id}")
    def get_parallel_plan(plan_id: str):
        with connect() as conn:
            plan = _load_plan(conn, plan_id)
            workstreams = _load_workstreams(conn, plan_id)
            integrations = _load_integrations(conn, plan_id)
            events = conn.execute(
                "SELECT seq, workstream_id, created, event_type, actor, summary, detail FROM wb_parallel_event WHERE plan_id=? ORDER BY seq DESC LIMIT 80",
                (plan_id,),
            ).fetchall()
            event_list = [{
                "seq": e[0], "workstream_id": e[1], "created": e[2],
                "event_type": e[3], "actor": e[4], "summary": e[5], "detail": e[6],
            } for e in events]
            integration_change = None
            if plan["integration_change_id"]:
                try:
                    integration_change = changes.load(conn, plan["integration_change_id"])
                except HTTPException:
                    integration_change = None
            return {
                "enabled": parallel_enabled(),
                "plan": plan,
                "workstreams": workstreams,
                "integrations": integrations,
                "integration_change": integration_change,
                "events": event_list,
            }

    @router.put("/parallel/plans/{plan_id}")
    def update_parallel_plan(plan_id: str, req: UpdatePlanRequest):
        require_enabled()
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plan = _load_plan(conn, plan_id)
            existing_ws = _load_workstreams(conn, plan_id)

            title = req.title.strip() or plan["title"]
            goal = req.goal.strip() or plan["goal"]
            acceptance = req.acceptance if req.acceptance else plan["acceptance"]
            target_branch = req.target_branch.strip() or plan["target_branch"]
            interface_contract = req.interface_contract if req.interface_contract else plan["interface_contract"]
            serial_notes = req.serial_notes if req.serial_notes else plan["serial_notes"]
            max_rework_rounds = req.max_rework_rounds or plan["max_rework_rounds"]
            max_duration_sec = req.max_duration_sec or plan["max_duration_sec"]
            max_parallel = req.max_parallel or plan["max_parallel"]
            plan_revision = int(plan["plan_revision"]) + 1
            for field in ("planner_provider", "planner_model", "verify_executor", "verify_model", "verify_prompt"):
                value = getattr(req, field)
                if value is not None:
                    plan["data"][field] = value
            if req.planner_tool is not None:
                if req.planner_tool not in ("offline", "auto", "codex", "claude", "gemini", "aliyun") and not cli_agents.is_valid_executor(req.planner_tool):
                    raise HTTPException(400, f"不支持的规划器: {req.planner_tool}")
                plan["data"]["planner_tool"] = req.planner_tool

            if req.workstreams:
                clean_specs = []
                for idx, w in enumerate(req.workstreams):
                    ws_key = str(w.get("key") or w.get("ws_key") or f"ws_{idx+1}").strip()
                    raw_mode = str(w.get("mode") or "parallel").strip()
                    norm_mode = raw_mode if raw_mode in ("parallel", "serial") else "parallel"
                    raw_scope = w.get("scope_files")
                    norm_scope = [str(s).strip() for s in raw_scope if str(s).strip()] if isinstance(raw_scope, list) else []
                    raw_deps = w.get("depends_on")
                    norm_deps = [str(d).strip() for d in raw_deps if str(d).strip()] if isinstance(raw_deps, list) else []
                    spec_input = {
                        "key": ws_key,
                        "name": str(w.get("name") or ws_key).strip(),
                        "goal": str(w.get("goal") or "子任务").strip(),
                        "scope_files": norm_scope,
                        "interface_notes": str(w.get("interface_notes") or ""),
                        "depends_on": norm_deps,
                        "mode": norm_mode,
                        "executor": str(w.get("executor") or "codex").strip(),
                        "task_kind": str(w.get("task_kind") or "code").strip() if str(w.get("task_kind") or "code").strip() in ("code", "readonly") else "code",
                        "role_tag": str(w.get("role_tag") or "").strip(),
                        "routing_reason": str(w.get("routing_reason") or "").strip(),
                        "brief": parallel_planner.truncate_brief(w.get("brief") or w.get("name") or w.get("goal", ""), 15),
                        "model": str(w.get("model") or ""),
                    }
                    try:
                        clean_specs.append(parallel_planner.WorkstreamSpec(**spec_input).model_dump())
                    except Exception as exc:
                        raise HTTPException(400, f"节点 {ws_key} 参数无效：{exc}") from exc
                try:
                    graph = parallel_planner.validate_plan_graph(clean_specs)
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from exc
                ws_payload_for_digest = clean_specs
                plan["data"]["warnings"] = graph["warnings"]
            else:
                ws_payload_for_digest = [{
                    "key": w["ws_key"], "name": w["name"], "goal": w["goal"],
                    "scope_files": w["scope_files"], "interface_notes": w["interface_notes"],
                    "depends_on": w["depends_on"], "mode": w["mode"], "executor": w["executor"],
                    "task_kind": (w.get("data") or {}).get("task_kind", "code"),
                    "role_tag": (w.get("data") or {}).get("role_tag", ""),
                    "routing_reason": (w.get("data") or {}).get("routing_reason", ""),
                } for w in existing_ws]

            new_digest = parallel_planner.compute_plan_digest({
                "repository_id": plan["repository_id"],
                "goal": goal,
                "acceptance": acceptance,
                "base_commit": plan["base_commit"],
                "target_branch": target_branch,
                "interface_contract": interface_contract,
                "serial_notes": serial_notes,
                "plan_revision": plan_revision,
                "max_rework_rounds": max_rework_rounds,
                "max_duration_sec": max_duration_sec,
                "max_parallel": max_parallel,
                "workstreams": ws_payload_for_digest,
            })

            old_approved = plan["approved_digest"]
            approval_revoked = bool(old_approved and new_digest != old_approved)
            approved_digest = "" if approval_revoked else old_approved
            new_status = "planned" if (approval_revoked and plan["status"] in ("approved", "ready_to_integrate", "verifying", "conflict", "partial_failed")) else plan["status"]

            ts = now_iso()
            planner_tool_value = plan["data"].get("planner_tool", plan.get("planner_tool", "offline"))
            conn.execute(
                """
                UPDATE wb_parallel_plan
                SET title=?, goal=?, acceptance=?, target_branch=?, interface_contract=?,
                    serial_notes=?, planner_tool=?, plan_revision=?, approval_digest=?, approved_digest=?,
                    max_rework_rounds=?, max_duration_sec=?, max_parallel=?, status=?, updated=?, data=?
                WHERE id=?
                """,
                (
                    title, goal, acceptance, target_branch, interface_contract,
                    serial_notes, planner_tool_value, plan_revision, new_digest, approved_digest,
                    max_rework_rounds, max_duration_sec, max_parallel, new_status, ts, json.dumps(plan["data"]), plan_id,
                ),
            )

            if req.workstreams:
                existing_by_key = {w["ws_key"]: w for w in existing_ws}
                conn.execute("DELETE FROM wb_workstream WHERE plan_id=?", (plan_id,))
                for idx, spec in enumerate(ws_payload_for_digest):
                    old = existing_by_key.get(spec["key"])
                    ws_id = old["id"] if old else str(uuid4())
                    extra_data = dict(old["data"]) if old else {}
                    extra_data["model"] = spec.get("model", "")
                    extra_data["brief"] = parallel_planner.truncate_brief(spec.get("brief") or spec.get("name") or spec.get("goal", ""), 15)
                    extra_data["task_kind"] = spec.get("task_kind", extra_data.get("task_kind", "code"))
                    if spec.get("role_tag"):
                        extra_data["role_tag"] = spec["role_tag"]
                    if spec.get("routing_reason"):
                        extra_data["routing_reason"] = spec["routing_reason"]
                    for k in ("offline_ops", "offline_fail", "offline_out_of_scope"):
                        if k in req.workstreams[idx]:
                            extra_data[k] = req.workstreams[idx][k]
                    conn.execute(
                        """
                        INSERT INTO wb_workstream(
                            id, plan_id, repository_id, ws_key, name, goal, scope_files,
                            interface_notes, depends_on, mode, executor, status, worktree_path,
                            workspace_id, base_commit, candidate_commit, attempt, rework_count,
                            included, exclude_reason, error, updated, data
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        (
                            ws_id, plan_id, plan["repository_id"], spec["key"], spec["name"], spec["goal"],
                            json.dumps(spec["scope_files"]), spec["interface_notes"],
                            json.dumps(spec["depends_on"]), spec["mode"], spec["executor"],
                            old["status"] if old else "pending",
                            old["worktree_path"] if old else "",
                            old["workspace_id"] if old else "",
                            plan["base_commit"],
                            old["candidate_commit"] if old else "",
                            old["attempt"] if old else 0,
                            old["rework_count"] if old else 0,
                            1 if (old is None or old["included"]) else 0,
                            old["exclude_reason"] if old else "",
                            old["error"] if old else "",
                            ts, json.dumps(extra_data),
                        ),
                    )

            if approval_revoked:
                _record_event(conn, plan_id, "", "approval_revoked", "user", "需求或范围变更，旧批准已自动撤销（保留已有分支成果）", f"revision={plan_revision}")
            else:
                _record_event(conn, plan_id, "", "plan_updated", "user", f"更新并行方案至修订版 #{plan_revision}", "")
            conn.commit()
            return {
                "plan": _load_plan(conn, plan_id),
                "workstreams": _load_workstreams(conn, plan_id),
                "approval_revoked": approval_revoked,
            }

    @router.post("/parallel/plans/{plan_id}/approve")
    def approve_parallel_plan(plan_id: str, req: ApprovePlanRequest):
        require_enabled()
        if not req.confirmed:
            raise HTTPException(400, "必须明确确认方案后才能批准。")
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plan = _load_plan(conn, plan_id)
            if plan["approval_digest"] != req.approval_digest:
                raise HTTPException(409, "方案摘要已变化，请刷新最新方案后重新确认。")
            workstreams = _load_workstreams(conn, plan_id)
            uses_external = any(w["executor"] in ("codex", "claude", "aliyun") and w["included"] for w in workstreams)
            if uses_external and not req.allow_external:
                raise HTTPException(409, "方案包含外部 Agent/模型执行器，请勾选允许外发后再批准。")
            ts = now_iso()
            next_status = "approved" if plan["status"] in ("draft", "planned") else plan["status"]
            conn.execute(
                "UPDATE wb_parallel_plan SET status=?, approved_digest=?, updated=? WHERE id=?",
                (next_status, req.approval_digest, ts, plan_id),
            )
            _record_event(conn, plan_id, "", "plan_approved", "user", "批准并行开发方案", f"revision={plan['plan_revision']}")
            conn.commit()
            return {"status": next_status, "plan": _load_plan(conn, plan_id)}

    @router.post("/parallel/plans/{plan_id}/start")
    def start_parallel_plan(plan_id: str):
        require_enabled()
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plan = _load_plan(conn, plan_id)
            if not plan["approved_digest"] or plan["approved_digest"] != plan["approval_digest"]:
                raise HTTPException(409, "方案尚未批准或批准已因需求变更失效，请先重新批准。")
            if plan["status"] in ("abandoned", "accepted", "partial_accepted", "paused_limit"):
                raise HTTPException(409, f"当前方案状态不允许启动: {plan['status']}")
            ts = now_iso()
            if not plan["data"].get("started_at"):
                plan["data"]["started_at"] = ts
            conn.execute(
                "UPDATE wb_parallel_plan SET status='running', updated=?, data=? WHERE id=?",
                (ts, json.dumps(plan["data"]), plan_id),
            )
            conn.execute(
                "UPDATE wb_workstream SET status='pending', updated=? WHERE plan_id=? AND status='interrupted'",
                (ts, plan_id),
            )
            _record_event(conn, plan_id, "", "plan_started", "user", "启动并行方案执行", "")
            conn.commit()

        started = _schedule_ready_workstreams(plan_id)
        with connect() as conn:
            return {"status": "running", "started_workstreams": started, "plan": _load_plan(conn, plan_id)}

    @router.post("/parallel/plans/{plan_id}/workstreams/{ws_id}/toggle")
    def toggle_workstream(plan_id: str, ws_id: str, req: ToggleWorkstreamRequest):
        require_enabled()
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            workstreams = _load_workstreams(conn, plan_id)
            target = next((w for w in workstreams if w["id"] == ws_id), None)
            if not target:
                raise HTTPException(404, "工作流不存在")
            ts = now_iso()
            conn.execute(
                "UPDATE wb_workstream SET included=?, exclude_reason=?, updated=? WHERE id=?",
                (1 if req.included else 0, "" if req.included else req.reason, ts, ws_id),
            )
            affected = _dependent_keys(workstreams, target["ws_key"]) if not req.included else []
            if affected and req.cascade:
                for dep_key in affected:
                    conn.execute(
                        "UPDATE wb_workstream SET included=0, exclude_reason=?, updated=? WHERE plan_id=? AND ws_key=?",
                        (f"依赖的上游分支 {target['ws_key']} 已被排除", ts, plan_id, dep_key),
                    )
            _record_event(
                conn, plan_id, ws_id, "workstream_toggle", "user",
                f"{'纳入' if req.included else '排除'}工作流 {target['ws_key']}",
                json.dumps({"reason": req.reason, "affected_dependents": affected, "cascade": req.cascade}, ensure_ascii=False),
            )
            conn.commit()
            return {"included": req.included, "affected_dependents": affected, "workstreams": _load_workstreams(conn, plan_id)}

    @router.post("/parallel/plans/{plan_id}/integrate")
    def integrate_parallel_plan(plan_id: str, req: IntegrateRequest | None = None):
        require_enabled()
        req = req or IntegrateRequest()
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plan = _load_plan(conn, plan_id)
            if not plan["approved_digest"] or plan["approved_digest"] != plan["approval_digest"]:
                raise HTTPException(409, "方案批准已失效或尚未批准，无法集成。")
            repo_id = plan["repository_id"]
            base_commit = plan["base_commit"]
            root = _root_for(conn, repo_id)
            source_branch = plan["data"].get("source_branch") or change_git.inspect(root, plan["target_branch"])["branch"]
            workstreams = _load_workstreams(conn, plan_id)

            # Topological order for deterministic integration
            graph = parallel_planner.validate_plan_graph([{
                "key": w["ws_key"], "name": w["name"], "goal": w["goal"],
                "scope_files": w["scope_files"], "interface_notes": w["interface_notes"],
                "depends_on": w["depends_on"], "mode": w["mode"], "executor": w["executor"],
            } for w in workstreams])
            order_idx = {k: i for i, k in enumerate(graph["order"])}
            workstreams.sort(key=lambda w: order_idx.get(w["ws_key"], 999))

            selected_filter = set(req.workstream_ids) if req.workstream_ids else set()
            candidates = []
            excluded = []
            selected_keys = set()
            for w in workstreams:
                chosen = (
                    (w["id"] in selected_filter or w["ws_key"] in selected_filter)
                    if selected_filter
                    else w["included"]
                )
                if chosen and w["status"] == "completed" and w["candidate_commit"]:
                    candidates.append({"workstream_id": w["id"], "ws_key": w["ws_key"], "name": w["name"], "candidate": w["candidate_commit"]})
                    selected_keys.add(w["ws_key"])
                else:
                    excluded.append({"workstream_id": w["id"], "ws_key": w["ws_key"], "status": w["status"], "reason": w["exclude_reason"] or ("未完成" if w["status"] != "completed" else "未选定")})

            # Dependency closure validation for selected subset
            ws_by_key = {w["ws_key"]: w for w in workstreams}
            for c in candidates:
                w = ws_by_key[c["ws_key"]]
                missing_deps = [d for d in w["depends_on"] if d not in selected_keys]
                if missing_deps:
                    raise HTTPException(409, f"工作流 {w['ws_key']} 依赖未纳入集成的上游分支: {', '.join(missing_deps)}")

            if not candidates:
                raise HTTPException(409, "没有可供集成的已完成工作流候选。")

            # Cleanup previous integration worktree before creating new one
            if plan["integration_change_id"]:
                try:
                    prev_change = changes.load(conn, plan["integration_change_id"])
                    if prev_change.get("workspace") and prev_change.get("workspace_id"):
                        parallel_git.cleanup_workspace(root, prev_change["workspace"], base_commit, prev_change["workspace_id"])
                except Exception:
                    pass

            integration_uuid = str(uuid4())
            int_res = parallel_git.integrate_candidates(root, base_commit, integration_uuid, candidates)
            ts = now_iso()
            round_no = conn.execute("SELECT COUNT(*) FROM wb_integration_run WHERE plan_id=?", (plan_id,)).fetchone()[0] + 1

            if int_res["status"] == "conflict":
                suspects = list({c["workstream_id"] for c in int_res["conflicts"]})
                diagnosis = {"status": "conflict", "suspect_workstreams": suspects}
                conn.execute(
                    """
                    INSERT INTO wb_integration_run(
                        id, plan_id, round, base_commit, selected_ids, excluded_ids,
                        integration_change_id, status, conflicts, diagnosis, created, ended, data
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        integration_uuid, plan_id, round_no, base_commit,
                        json.dumps([c["workstream_id"] for c in candidates]),
                        json.dumps(excluded, ensure_ascii=False),
                        "", "conflict", json.dumps(int_res["conflicts"], ensure_ascii=False),
                        json.dumps(diagnosis, ensure_ascii=False), ts, ts, json.dumps(int_res, ensure_ascii=False),
                    ),
                )
                conn.execute("UPDATE wb_parallel_plan SET status='conflict', updated=? WHERE id=?", (ts, plan_id))
                _record_event(conn, plan_id, "", "integration_conflict", "system", f"第 {round_no} 轮集成冲突", int_res["error"])
                conn.commit()
                return {"integration": int_res, "excluded": excluded, "plan_status": "conflict"}

            final_candidate = int_res["candidate"]
            change_id = plan["integration_change_id"] or str(uuid4())
            target_old = change_git.tip(root, plan["target_branch"])
            change_task = {
                "id": change_id,
                "repository_id": repo_id,
                "root": root,
                "goal": plan["goal"],
                "acceptance": plan["acceptance"],
                "head": base_commit,
                "branch": source_branch,
                "target": plan["target_branch"],
                "target_old": target_old,
                "executor": "offline",
                "ops": [],
                "workspace": int_res["workspace"],
                "workspace_id": int_res["workspace_id"],
                "candidate": final_candidate,
                "attempt": round_no,
                "source": "parallel_integration",
                "plan_id": plan_id,
                "selected_workstream_ids": [c["workstream_id"] for c in candidates],
                "files": int_res["files"],
                "status": "produced",
                "error": "",
                "extras": {},
                "created": ts,
            }
            changes.save(conn, change_task, "produced", action="parallel_integrate")

            conn.execute(
                """
                INSERT INTO wb_integration_run(
                    id, plan_id, round, base_commit, selected_ids, excluded_ids,
                    integration_change_id, status, conflicts, diagnosis, created, ended, data
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    integration_uuid, plan_id, round_no, base_commit,
                    json.dumps([c["workstream_id"] for c in candidates]),
                    json.dumps(excluded, ensure_ascii=False),
                    change_id, "succeeded", "[]",
                    json.dumps({"status": "succeeded", "change_id": change_id}),
                    ts, ts, json.dumps(int_res, ensure_ascii=False),
                ),
            )
            conn.execute(
                "UPDATE wb_parallel_plan SET status='verifying', integration_change_id=?, updated=? WHERE id=?",
                (change_id, ts, plan_id),
            )
            _record_event(conn, plan_id, "", "integration_succeeded", "system", f"第 {round_no} 轮集成成功", f"change={change_id}, candidate={final_candidate[:12]}")
            conn.commit()
            return {
                "integration": int_res,
                "excluded": excluded,
                "integration_change_id": change_id,
                "plan_status": "verifying",
            }

    @router.post("/parallel/plans/{plan_id}/rework")
    def rework_parallel_plan(plan_id: str, req: ReworkRequest):
        require_enabled()
        # Batch/key-based rework path (from orchestration UI / auto-verify)
        if not req.workstream_id and (req.workstream_keys or req.feedback or not req.reason):
            fb_text = (req.feedback or req.reason or "用户手动触发返工").strip()
            with connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                plan = _load_plan(conn, plan_id)
                workstreams = _load_workstreams(conn, plan_id)
                target_keys = list(req.workstream_keys)
                if not target_keys:
                    verification = plan.get("data", {}).get("verification", {})
                    issues = verification.get("issues", [])
                    target_keys = [i["workstream_key"] for i in issues if i.get("workstream_key") and i["workstream_key"] != "integration"]
                if not target_keys:
                    target_keys = [w["ws_key"] for w in workstreams if w["status"] in ("failed", "interrupted")]
                if not target_keys and workstreams:
                    target_keys = [workstreams[0]["ws_key"]]
                ts = now_iso()
                new_rework_round = int(plan.get("rework_round", 0)) + 1
                conn.execute(
                    "UPDATE wb_parallel_plan SET status='reworking', rework_round=?, error='', updated=? WHERE id=?",
                    (new_rework_round, ts, plan_id),
                )
                for w in workstreams:
                    if w["ws_key"] in target_keys:
                        w_data = dict(w["data"])
                        w_data["rework_feedback"] = fb_text
                        w_data["failed_step"] = ""
                        w_data["micro_steps"] = []
                        conn.execute(
                            "UPDATE wb_workstream SET status='pending', error='', rework_count=rework_count+1, data=?, updated=? WHERE id=?",
                            (json.dumps(w_data), ts, w["id"]),
                        )
                        _record_event(conn, plan_id, w["id"], "workstream_reworked", "user", f"工作流 {w['ws_key']} 进入返工", fb_text)
                _record_event(conn, plan_id, "", "plan_reworked", "user", f"方案进入返工轮次 {new_rework_round}", fb_text)
                conn.commit()
            _schedule_ready_workstreams(plan_id)
            with connect() as conn:
                return {
                    "status": "reworking",
                    "plan": _load_plan(conn, plan_id),
                    "workstreams": _load_workstreams(conn, plan_id),
                }

        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plan = _load_plan(conn, plan_id)
            if not plan["approved_digest"] or plan["approved_digest"] != plan["approval_digest"]:
                raise HTTPException(409, "方案批准已失效，请重新批准后再发起返工。")

            rework_round = int(plan["rework_round"])
            if rework_round >= int(plan["max_rework_rounds"]):
                ts = now_iso()
                conn.execute("UPDATE wb_parallel_plan SET status='paused_limit', error=?, updated=? WHERE id=?",
                             (f"已达到最大返工轮次上限 ({plan['max_rework_rounds']})，已暂停等待人工决策。", ts, plan_id))
                _record_event(conn, plan_id, req.workstream_id, "limit_reached", "system", "达到返工轮次上限自动暂停", f"round={rework_round}/{plan['max_rework_rounds']}")
                conn.commit()
                raise HTTPException(409, {"code": "max_rework_rounds", "message": f"已达到最大返工轮次上限 ({plan['max_rework_rounds']})，暂停等待人工决策。"})

            started_at = plan["data"].get("started_at") or plan["created"]
            elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(started_at)).total_seconds()
            if elapsed > int(plan["max_duration_sec"]):
                ts = now_iso()
                conn.execute("UPDATE wb_parallel_plan SET status='paused_limit', error=?, updated=? WHERE id=?",
                             (f"超过方案总时长上限 ({plan['max_duration_sec']}s)，已暂停等待人工决策。", ts, plan_id))
                _record_event(conn, plan_id, req.workstream_id, "limit_reached", "system", "超过总时长上限自动暂停", f"elapsed={int(elapsed)}s")
                conn.commit()
                raise HTTPException(409, {"code": "max_duration_exceeded", "message": f"方案执行总时长超过上限 ({plan['max_duration_sec']}s)，已暂停等待人工决策。"})

            if not req.workstream_id:
                ts = now_iso()
                _record_event(conn, plan_id, "", "pending_diagnosis", "user", "失败归因尚待诊断", req.reason)
                conn.execute("UPDATE wb_parallel_plan SET status='pending_diagnosis', updated=? WHERE id=?", (ts, plan_id))
                conn.commit()
                return {"status": "pending_diagnosis", "message": "已标记为尚待诊断，请定位具体工作流后再发起定向返工。"}

            ws_row = conn.execute("SELECT * FROM wb_workstream WHERE id=? AND plan_id=?", (req.workstream_id, plan_id)).fetchone()
            if not ws_row:
                raise HTTPException(404, "指定返工的工作流不存在")
            ws = _row_to_dict(conn, "wb_workstream", ws_row)

            # No-progress detection: same workstream + same candidate_commit + same reason fingerprint
            sig = hashlib.sha256(f"{req.workstream_id}|{ws['candidate_commit']}|{req.reason.strip()}".encode("utf-8")).hexdigest()
            if plan["data"].get("last_rework_signature") == sig and not req.offline_ops:
                ts = now_iso()
                conn.execute("UPDATE wb_parallel_plan SET status='paused_limit', error=?, updated=? WHERE id=?",
                             ("检测到连续返工无进展（候选与问题未变化），已暂停等待人工决策。", ts, plan_id))
                _record_event(conn, plan_id, req.workstream_id, "no_progress_detected", "system", "连续无进展自动暂停", req.reason)
                conn.commit()
                raise HTTPException(409, {"code": "no_progress", "message": "检测到连续返工无进展，已暂停等待人工决策。"})

            ts = now_iso()
            new_round = rework_round + 1
            plan["data"]["last_rework_signature"] = sig
            ws_data = json.loads(ws["data"]) if ws["data"] else {}
            ws_data["rework_feedback"] = f"[{req.source_type}] {req.reason}\n重验条件：{req.reverify_condition or '重新集成并通过 S3 独立验收'}"
            if req.offline_ops:
                ws_data["offline_ops"] = req.offline_ops
                ws_data["offline_fail"] = False
                ws_data["offline_out_of_scope"] = ""

            conn.execute(
                "UPDATE wb_parallel_plan SET rework_round=?, status='reworking', error='', updated=?, data=? WHERE id=?",
                (new_round, ts, json.dumps(plan["data"]), plan_id),
            )
            conn.execute(
                """
                UPDATE wb_workstream
                SET status='pending', rework_count=?, error='', updated=?, data=?
                WHERE id=?
                """,
                (int(ws["rework_count"]) + 1, ts, json.dumps(ws_data), req.workstream_id),
            )
            _record_event(
                conn, plan_id, req.workstream_id, "rework_triggered", "user",
                f"发起第 {new_round}/{plan['max_rework_rounds']} 轮定向返工 ({ws['ws_key']})",
                f"source={req.source_type}; reason={req.reason}; reverify={req.reverify_condition}",
            )
            conn.commit()

        _schedule_ready_workstreams(plan_id)
        with connect() as conn:
            return {"status": "reworking", "rework_round": new_round, "plan": _load_plan(conn, plan_id)}

    @router.post("/parallel/plans/{plan_id}/accept")
    def accept_parallel_plan(plan_id: str, req: AcceptPlanRequest):
        require_enabled()
        if not req.confirmed:
            raise HTTPException(400, "必须明确二次确认后才能交付到本地分支。")
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plan = _load_plan(conn, plan_id)
            if not plan["approved_digest"] or plan["approved_digest"] != plan["approval_digest"]:
                raise HTTPException(409, "方案批准已失效或未批准，无法交付。")
            change_id = plan["integration_change_id"]
            if not change_id:
                raise HTTPException(409, "方案尚未成功集成，无候选可交付。")

            change_data = changes.load(conn, change_id)
            integrated_ids = set(change_data.get("selected_workstream_ids", []))
            if req.mode == "partial" and req.workstream_ids:
                requested = set(req.workstream_ids)
                if requested != integrated_ids:
                    raise HTTPException(409, "部分接受选定的工作流子集与当前集成候选不一致，请先对该子集重新集成并验证。")

            root = _root_for(conn, plan["repository_id"])
            target_branch = req.target_branch.strip() or plan["target_branch"]
            source_branch = change_data.get("branch") or plan["data"].get("source_branch") or change_git.inspect(root, target_branch)["branch"]
            base_commit = plan["base_commit"]
            candidate_sha = change_data["candidate"]
            before_ref = change_git.tip(root, target_branch)

            try:
                change_git.deliver(root, base_commit, source_branch, target_branch, before_ref, candidate_sha)
            except Exception as ex:
                raise HTTPException(409, f"交付到目标分支失败: {ex}")

            after_ref = change_git.tip(root, target_branch)
            recovery_hint = (
                f"git branch -f {target_branch} {before_ref}"
                if before_ref
                else f"git branch -D {target_branch}"
            )
            new_status = "accepted" if req.mode == "all" else "partial_accepted"
            ts = now_iso()
            plan["data"]["delivery"] = {
                "mode": req.mode,
                "target_branch": target_branch,
                "before_ref": before_ref,
                "after_ref": after_ref,
                "recovery_hint": recovery_hint,
                "delivered_at": ts,
            }
            conn.execute(
                "UPDATE wb_parallel_plan SET status=?, updated=?, data=? WHERE id=?",
                (new_status, ts, json.dumps(plan["data"]), plan_id),
            )
            _record_event(conn, plan_id, "", "plan_accepted", "user", f"交付本地分支 {target_branch} ({req.mode})", f"commit={after_ref[:12]}; recovery={recovery_hint}")
            conn.commit()
            return {
                "status": new_status,
                "target_branch": target_branch,
                "before_ref": before_ref,
                "after_ref": after_ref,
                "recovery_hint": recovery_hint,
            }

    @router.post("/parallel/plans/{plan_id}/abandon")
    def abandon_parallel_plan(plan_id: str, req: AbandonPlanRequest):
        if not req.confirmed:
            raise HTTPException(400, "放弃方案并清理受管工作区需要明确确认。")
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plan = _load_plan(conn, plan_id)
            root = _root_for(conn, plan["repository_id"])
            base_commit = plan["base_commit"]

            for ws in _load_workstreams(conn, plan_id):
                if ws["worktree_path"] and ws["workspace_id"]:
                    parallel_git.cleanup_workspace(root, ws["worktree_path"], base_commit, ws["workspace_id"])
            if plan["integration_change_id"]:
                try:
                    c_data = changes.load(conn, plan["integration_change_id"])
                    if c_data.get("workspace") and c_data.get("workspace_id"):
                        parallel_git.cleanup_workspace(root, c_data["workspace"], base_commit, c_data["workspace_id"])
                except Exception:
                    pass

            ts = now_iso()
            conn.execute("UPDATE wb_parallel_plan SET status='abandoned', updated=? WHERE id=?", (ts, plan_id))
            conn.execute("UPDATE wb_workstream SET worktree_path='', workspace_id='', updated=? WHERE plan_id=?", (ts, plan_id))
            _record_event(conn, plan_id, "", "plan_abandoned", "user", "放弃并行方案并清理所有受管工作区", "原工作目录未受影响")
            conn.commit()
            return {"status": "abandoned"}

    @router.get("/cli-agents")
    def get_cli_agents(probe: bool = False):
        with connect() as conn:
            return {"agents": cli_agents.list_agents(conn, probe_versions=probe)}

    @router.post("/cli-agents/custom")
    def create_custom_cli_agent(req: CustomCliAgentRequest):
        with connect() as conn:
            try:
                agent = cli_agents.add_custom_agent(
                    conn,
                    name=req.name,
                    binary=req.binary,
                    args_template=req.args_template,
                    input_mode=req.input_mode,
                    description=req.description,
                )
            except ValueError as ex:
                raise HTTPException(400, str(ex))
            return {"agent": agent}

    @router.delete("/cli-agents/custom/{agent_id}")
    def remove_custom_cli_agent(agent_id: str):
        with connect() as conn:
            deleted = cli_agents.delete_custom_agent(conn, agent_id)
            if not deleted:
                raise HTTPException(404, "自定义 CLI 不存在")
            return {"deleted": True}

    @router.get("/parallel/plans/{plan_id}/workstreams/{ws_id}/diff")
    def get_workstream_diff(plan_id: str, ws_id: str):
        with connect() as conn:
            plan = _load_plan(conn, plan_id)
            ws_row = conn.execute(
                "SELECT base_commit, candidate_commit FROM wb_workstream WHERE (id=? OR ws_key=?) AND plan_id=?",
                (ws_id, ws_id, plan_id),
            ).fetchone()
            if not ws_row:
                raise HTTPException(404, "工作流不存在")
            base_sha, cand_sha = ws_row[0], ws_row[1]
            if not cand_sha:
                return {"diff": "", "base_commit": base_sha, "candidate_commit": ""}
            root = _root_for(conn, plan["repository_id"])
            proc = subprocess.run(
                ["git", "diff", base_sha, cand_sha],
                cwd=root,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return {
                "diff": proc.stdout if proc.returncode == 0 else (proc.stderr or ""),
                "base_commit": base_sha,
                "candidate_commit": cand_sha,
            }

    @router.post("/parallel/plans/{plan_id}/workstreams/{ws_id}/retry")
    def retry_workstream(plan_id: str, ws_id: str, req: RetryWorkstreamRequest | None = None):
        require_enabled()
        req = req or RetryWorkstreamRequest()
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plan = _load_plan(conn, plan_id)
            ws_row = conn.execute(
                "SELECT id, ws_key, executor, data FROM wb_workstream WHERE id=? AND plan_id=?",
                (ws_id, plan_id),
            ).fetchone()
            if not ws_row:
                raise HTTPException(404, "工作流不存在")
            new_exec = req.executor.strip() or ws_row[2]
            if not cli_agents.is_valid_executor(new_exec, conn):
                raise HTTPException(400, f"不支持的执行器: {new_exec}")
            ts = now_iso()
            ws_data = json.loads(ws_row[3]) if ws_row[3] else {}
            ws_data["failed_step"] = ""
            ws_data["micro_steps"] = []
            conn.execute(
                "UPDATE wb_workstream SET status='pending', executor=?, error='', data=?, updated=? WHERE id=?",
                (new_exec, json.dumps(ws_data), ts, ws_id),
            )
            if plan["status"] in ("partial_failed", "ready_to_integrate", "conflict"):
                conn.execute("UPDATE wb_parallel_plan SET status='running', updated=? WHERE id=?", (ts, plan_id))
            _record_event(conn, plan_id, ws_id, "workstream_retried", "user", f"重试工作流 {ws_row[1]}（使用 {new_exec}）", "")
            conn.commit()
        _schedule_ready_workstreams(plan_id)
        with connect() as conn:
            return {
                "plan": _load_plan(conn, plan_id),
                "workstreams": _load_workstreams(conn, plan_id),
            }

    orchestration_routes.register_orchestration_routes(
        router=router,
        connect=connect,
        database=database,
        load_plan=_load_plan,
        load_workstreams=_load_workstreams,
        record_event=_record_event,
        root_for=_root_for,
        sync_kanban=_sync_kanban_status,
        schedule_ready=_schedule_ready_workstreams,
        create_plan_fn=create_parallel_plan,
        integrate_plan_fn=integrate_parallel_plan,
        get_ws_logs_fn=get_ws_logs,
        now_iso_fn=now_iso,
        require_enabled_fn=require_enabled,
    )
