"""Opt-in synthetic logs for exercising module-scoped masked log export."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
import sqlite3

import runtime_isolation


MARKER = "masked-log-export-demo-v1"
_SECRET = "sk-demo-1234567890abcdef"
_GITHUB_TOKEN = "ghp_demo1234567890abcdef"
_PRIVATE_KEY = (
    "-----BEGIN PRIVATE KEY-----\n"
    "MIIEowIBAAKCAQEAdemo-only-key-material\n"
    "-----END PRIVATE KEY-----"
)
_USER_PATH = r"C:\Users\DemoUser\projects\flowpilot-demo"


def _now(offset_minutes: int = 0) -> str:
    return (
        datetime.now(timezone.utc) - timedelta(minutes=offset_minutes)
    ).isoformat().replace("+00:00", "Z")


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone()
    )


def _insert_main_agent(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, "wb_main_agent_event"):
        conn.execute(
            """INSERT OR REPLACE INTO wb_main_agent_event(
                   id,agent_id,turn_message_id,task_id,actor,kind,title,detail,data,created
               ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                "log-demo-main-event-1",
                "log-demo-main-agent",
                "log-demo-turn-1",
                "log-demo-task-1",
                "sub_agent",
                "command_result",
                "命令执行失败（合成样例）",
                f"工具在 {_USER_PATH} 执行失败。",
                json.dumps(
                    {
                        "command": "python -m pytest",
                        "exit_code": 1,
                        "stderr": f"failed to authenticate with {_SECRET}",
                    },
                    ensure_ascii=False,
                ),
                _now(28),
            ),
        )
    if _table_exists(conn, "wb_main_agent_task"):
        conn.execute(
            """INSERT OR REPLACE INTO wb_main_agent_task(
                   id,agent_id,title,task_type,instruction,scope,expected_output,
                   permission,executor_kind,executor_id,executor_name,model,
                   reasoning_effort,status,result,error,metadata,created,started,
                   finished,updated
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "log-demo-task-1",
                "log-demo-main-agent",
                "修复合成测试失败",
                "implementation_general",
                "仅用于开发验收的合成任务，不包含真实用户输入。",
                "合成模块日志导出",
                "定位失败并给出修复建议",
                "code",
                "cli",
                "codex",
                "Codex CLI · 合成",
                "demo-model",
                "high",
                "failed",
                "",
                f"测试进程退出：{_PRIVATE_KEY}",
                "{}",
                _now(29),
                _now(29),
                _now(27),
                _now(27),
            ),
        )


def _insert_conflict(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, "wb_conflict_session"):
        conn.execute(
            """INSERT OR REPLACE INTO wb_conflict_session(
                   id,requirement_id,source_kind,requirement_title,pr_number,
                   status,last_error,created,updated
               ) VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                "log-demo-conflict-session",
                "log-demo-requirement",
                "github_pr",
                "冲突合并日志样例",
                901,
                "failed",
                f"测试输出包含令牌 {_GITHUB_TOKEN}",
                _now(35),
                _now(20),
            ),
        )
    if _table_exists(conn, "wb_conflict_event"):
        conn.execute(
            """INSERT OR REPLACE INTO wb_conflict_event(
                   id,session_id,kind,title,detail,data,created
               ) VALUES(?,?,?,?,?,?,?)""",
            (
                "log-demo-conflict-event-1",
                "log-demo-conflict-session",
                "error",
                "提交前门禁失败（合成样例）",
                f"测试进程读取了 {_USER_PATH}，认证失败：{_SECRET}",
                json.dumps(
                    {"stage": "request_delivery", "stderr": f"Bearer {_SECRET}"},
                    ensure_ascii=False,
                ),
                _now(21),
            ),
        )


def _insert_changes(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, "wb_change_event"):
        conn.execute(
            """INSERT OR REPLACE INTO wb_change_event(
                   task,created,status,digest,request_id,action,detail
               ) VALUES(?,?,?,?,?,?,?)""",
            (
                "log-demo-change",
                _now(18),
                "failed",
                "demo-digest",
                "log-demo-change-request",
                "verify",
                f"验证失败：{_USER_PATH}",
            ),
        )
    if _table_exists(conn, "wb_check_run"):
        conn.execute(
            """INSERT OR REPLACE INTO wb_check_run(
                   id,task,repo,request_id,fingerprint,status,data
               ) VALUES(?,?,?,?,?,?,?)""",
            (
                "log-demo-check-run",
                "log-demo-change",
                _USER_PATH,
                "log-demo-check-request",
                "demo-fingerprint",
                "failed",
                json.dumps(
                    {
                        "id": "log-demo-check-run",
                        "check_id": "pytest",
                        "task": "log-demo-change",
                        "created": _now(17),
                        "status": "failed",
                        "candidate": {
                            "status": "failed",
                            "command": "python -m pytest",
                            "exit_code": 1,
                            "output": (
                                f"FAILED: 合成用例断言失败\n"
                                f"Authorization: Bearer {_SECRET}\n"
                                f"workspace: {_USER_PATH}"
                            ),
                        },
                    },
                    ensure_ascii=False,
                ),
            ),
        )


def _insert_git(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, "git_operation_log"):
        conn.execute(
            """INSERT OR REPLACE INTO git_operation_log(
                   id,repo,action,status,branch,target,before_sha,after_sha,
                   snapshot,message,created
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                9001,
                _USER_PATH,
                "merge",
                "failed",
                "feat/log-demo",
                "origin/main",
                "1111111111111111111111111111111111111111",
                "2222222222222222222222222222222222222222",
                "DEMO_ONLY_SNAPSHOT",
                f"合并失败：远端认证使用 {_GITHUB_TOKEN}",
                _now(16),
            ),
        )
    if _table_exists(conn, "git_agent_session"):
        conn.execute(
            """INSERT OR REPLACE INTO git_agent_session(
                   session,repo,path,target,phase,status,agent,harness,executor,
                   note,summary,changed_files,tests,error,validation,created,updated
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "log-demo-git-agent",
                _USER_PATH,
                _USER_PATH,
                "origin/main",
                "conflict",
                "failed",
                "system",
                "external",
                "codex",
                "仅用于开发验收的合成 Git 会话。",
                "合并主分支时发生冲突。",
                json.dumps(["src/demo.py"], ensure_ascii=False),
                json.dumps(["pytest -q"], ensure_ascii=False),
                f"认证失败：{_SECRET}",
                json.dumps({"detail": {"token": _SECRET}}, ensure_ascii=False),
                _now(16),
                _now(15),
            ),
        )


def _insert_parallel(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, "wb_parallel_event"):
        conn.execute(
            """INSERT OR REPLACE INTO wb_parallel_event(
                   seq,plan_id,workstream_id,created,event_type,actor,summary,detail
               ) VALUES(?,?,?,?,?,?,?,?)""",
            (
                9001,
                "log-demo-plan",
                "log-demo-workstream",
                _now(14),
                "workstream_failed",
                "system",
                "并行工作流失败（合成样例）",
                f"工作区 {_USER_PATH} 中测试输出包含 {_GITHUB_TOKEN}",
            ),
        )
    if _table_exists(conn, "wb_handoff_event"):
        conn.execute(
            """INSERT OR REPLACE INTO wb_handoff_event(
                   seq,review_id,change_id,created,actor,target,attempt,event_type,
                   ack_status,request_id,detail
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                9001,
                "log-demo-review",
                "log-demo-change",
                _now(13),
                "system",
                "reviewer",
                1,
                "review_failed",
                "unknown",
                "log-demo-handoff-request",
                f"审查回传失败：{_SECRET}",
            ),
        )


def _insert_workflow(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, "wb_workflow_run"):
        conn.execute(
            """INSERT OR REPLACE INTO wb_workflow_run(
                   id,repository_id,template_key,template_version,template_digest,
                   goal,acceptance,status,approval_digest,resolved_policy_json,
                   inputs,dag,data,created,updated
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "log-demo-workflow-run",
                "log-demo-repo",
                "small-fix",
                1,
                "demo-template-digest",
                "合成工作流目标（不应导出）",
                "合成工作流验收（不应导出）",
                "failed",
                "demo-approval-digest",
                "{}",
                "DEMO_ONLY_INPUT",
                "DEMO_ONLY_DAG",
                "{}",
                _now(12),
                _now(11),
            ),
        )
    if _table_exists(conn, "wb_workflow_run_event"):
        conn.execute(
            """INSERT OR REPLACE INTO wb_workflow_run_event(
                   seq,run_id,created,event_type,node_key,actor,status,summary,detail,data
               ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                9001,
                "log-demo-workflow-run",
                _now(11),
                "node_failed",
                "verify",
                "system",
                "failed",
                "验证节点失败（合成样例）",
                f"节点执行异常：{_USER_PATH}",
                json.dumps(
                    {"error": f"token={_SECRET}", "stderr": "demo failure"},
                    ensure_ascii=False,
                ),
            ),
        )


def seed(connect, database) -> bool:
    """Load synthetic logs only when FLOWPILOT_LOG_SAMPLES=1 is explicit."""
    if os.environ.get("FLOWPILOT_LOG_SAMPLES") != "1":
        return False
    context = runtime_isolation.discover_worktree()
    if runtime_isolation.same_file_path(database, context.main_database):
        raise RuntimeError("合成日志样例只能写入隔离数据库，拒绝写入主数据库。")
    with connect() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS log_export_demo_state(
                   name TEXT PRIMARY KEY,
                   seeded_at TEXT NOT NULL
               )"""
        )
        if conn.execute(
            "SELECT 1 FROM log_export_demo_state WHERE name=?",
            (MARKER,),
        ).fetchone():
            return False
        _insert_main_agent(conn)
        _insert_conflict(conn)
        _insert_changes(conn)
        _insert_git(conn)
        _insert_parallel(conn)
        _insert_workflow(conn)
        conn.execute(
            "INSERT INTO log_export_demo_state(name,seeded_at) VALUES(?,?)",
            (MARKER, _now()),
        )
    return True
