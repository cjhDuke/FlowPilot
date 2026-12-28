"""Synthetic preview data for exercising the conflict merge and Git tree pages."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path


MARKER = "conflict-git-tree-ui-v1"
RESUME_MARKER = "conflict-test-resume-v1"
SAMPLE_BATCH = "preview-conflict-batch-001"
SAMPLE_RESUME_BATCH = "preview-conflict-resume-batch-001"
SAMPLE_SESSIONS = (
    ("preview-conflict-282", 282, 3, "failed", "失败样例 · 隔离副本暂存受阻"),
    ("preview-conflict-274", 274, 1, "completed", "已合并样例 · 可清理工作树"),
    ("preview-conflict-280", 280, 2, "failed", "修复接续样例 · 3 项检查中 2 项通过"),
)


def _now(days_ago: int = 0) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


def _git(repo: Path, *args: str) -> str:
    env = os.environ.copy()
    env.update({
        "GIT_AUTHOR_NAME": "FlowPilot Preview",
        "GIT_AUTHOR_EMAIL": "preview@flowpilot.invalid",
        "GIT_COMMITTER_NAME": "FlowPilot Preview",
        "GIT_COMMITTER_EMAIL": "preview@flowpilot.invalid",
    })
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    return result.stdout.strip()


def _ensure_repo(base: Path, repo: Path, worktrees: Path) -> Path:
    if not (repo / ".git").exists():
        repo.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "init", "-b", "main", str(repo)],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        (repo / "README.md").write_text(
            "# FlowPilot 冲突合并预览样例\n\n"
            "此仓库由 FLOWPILOT_PREVIEW=1 自动创建，仅用于验证 UI。\n",
            encoding="utf-8",
        )
        _git(repo, "add", "README.md")
        _git(repo, "commit", "-m", "初始化预览样例仓库")
        (repo / "CHANGELOG.md").write_text(
            "# 预览变更\n\n- 增加 PR #274、#280、#282 的合成冲突会话。\n",
            encoding="utf-8",
        )
        _git(repo, "add", "CHANGELOG.md")
        _git(repo, "commit", "-m", "准备冲突合并验收数据")

    worktrees.mkdir(parents=True, exist_ok=True)
    for number, label in (
        (274, "界面整理"), (280, "冲突排序"), (282, "测试追踪"),
        (283, "进程异常终止"), (284, "断点续跑"),
    ):
        target = worktrees / f"pr-{number}"
        branch = f"conflict/pr-{number}"
        if target.is_dir():
            continue
        try:
            _git(repo, "worktree", "add", "-b", branch, str(target), "main")
        except subprocess.CalledProcessError:
            existing = _git(repo, "branch", "--list", branch)
            if not existing:
                raise
            _git(repo, "worktree", "add", str(target), branch)
        notes = target / "preview-notes"
        notes.mkdir(exist_ok=True)
        (notes / f"pr-{number}.md").write_text(
            f"# PR #{number}\n\n{label}的合成改动。\n",
            encoding="utf-8",
        )
        _git(target, "add", "preview-notes")
        _git(target, "commit", "-m", f"preview: PR #{number} {label}")
    return repo


def _triage(number: int) -> dict:
    tests = [
        {
            "file": "frontend/conflict-agent.test.mjs",
            "status": "passed" if number != 280 else "failed",
            "required": True,
            "selection_reason": "左侧排序与批量删除的核心交互测试",
            "elapsed_seconds": 1.4,
            "exit_code": 0 if number != 280 else 1,
            "failures": [] if number != 280 else [{
                "id": f"preview-{number}-bulk-delete",
                "kind": "new",
                "case": "批量删除后保留被阻塞会话并汇总失败",
                "detail": "合成失败：请展开查看阻断提交的测试输出。",
            }],
        },
        {
            "file": "backend/tests/test_conflict_batch.py",
            "status": "passed",
            "required": True,
            "selection_reason": "PR 编号升序与批次位置",
            "elapsed_seconds": 2.1,
            "exit_code": 0,
            "failures": [],
        },
        {
            "file": "frontend/git-tree-sync.test.mjs",
            "status": "passed",
            "required": False,
            "selection_reason": "Git 树操作栏配色回归",
            "elapsed_seconds": 0.8,
            "exit_code": 0,
            "failures": [],
        },
    ]
    return {
        "status": "failed" if number == 280 else "passed",
        "summary": "2/3 项通过，1 项阻断提交" if number == 280 else "3/3 项通过",
        "planned": len(tests),
        "recovery": {
            "round": 1, "prior_rounds": 2, "limit": 8, "elapsed": 38, "minutes": 90,
            "stalled": 1, "stopped": True, "strategy": "等待确认批量删除失败原因",
            "fixed": [tests[1]["file"]], "blocking": [tests[0]["file"]],
            "cause": "批量删除时遗漏了被阻塞会话。",
            "history": [{"round": 2, "attempt": 2, "strategy": "核对批次位置",
                         "changed": True, "files": ["backend/conflict_agent.py"],
                         "result": "已修复排序，仍需处理批量删除的失败提示。"}],
        } if number == 280 else {},
        "selection_source": "agent",
        "selection_scope": "affected_modules",
        "selection_summary": "覆盖冲突会话排序、批量删除和 Git 树操作栏。",
        "tests": tests,
        "conflicts": ["frontend/dist/conflict-agent.js"],
        "base": "preview-base-001",
    }


def _resume_triage(number: int) -> dict:
    if number == 283:
        reason = (
            "pytest 进程异常终止，退出码 -1。"
            "已保留 251 个已通过用例，自动续跑后仍异常终止。"
        )
        test = {
            "file": "pytest",
            "status": "blocked",
            "required": True,
            "abnormal_exit": True,
            "exit_code": -1,
            "blocked_kind": "terminated",
            "baseline": "not_run",
            "timeout": 1200,
            "elapsed_seconds": 733,
            "completed_cases": 251,
            "selection_reason": "固定交付门禁：执行项目完整测试套件",
            "reason": reason,
            "passed_cases": [
                "backend/tests/test_conflict_checks.py::test_abnormal_exit",
            ],
            "attempts": [
                {
                    "status": "blocked",
                    "abnormal_exit": True,
                    "exit_code": -1,
                    "timeout": 575,
                    "elapsed_seconds": 733,
                    "completed_cases": 251,
                    "reason": "pytest 进程异常终止，退出码 -1。",
                    "output": "251 passed, 1 terminated before summary\n(no FAILED lines)",
                },
                {
                    "status": "blocked",
                    "abnormal_exit": True,
                    "exit_code": -1,
                    "timeout": 575,
                    "elapsed_seconds": 418,
                    "completed_cases": 0,
                    "reason": "pytest 进程异常终止，退出码 -1。",
                    "output": "续跑后进程再次异常终止（合成样例）",
                },
            ],
            "shards": [
                {"index": 1, "status": "passed", "completed_cases": 100, "exit_code": 0},
                {"index": 2, "status": "passed", "completed_cases": 100, "exit_code": 0},
                {
                    "index": 3, "status": "blocked", "abnormal_exit": True,
                    "completed_cases": 51, "exit_code": -1,
                },
            ],
            "shard_count": 14,
            "failures": [],
        }
        summary = (
            "1 项测试进程异常终止，已保留已通过用例。"
            "1 项阻断，0 项既有相关失败，0 项既有无关失败。"
        )
    else:
        reason = "验证因服务关闭中断，已保存断点，重启后可继续。"
        test = {
            "file": "pytest",
            "status": "blocked",
            "required": True,
            "interrupted": True,
            "blocked_kind": "interrupted",
            "baseline": "not_run",
            "timeout": 575,
            "elapsed_seconds": 96,
            "completed_cases": 42,
            "selection_reason": "固定交付门禁：执行项目完整测试套件",
            "reason": reason,
            "passed_cases": [
                "backend/tests/test_conflict_checks.py::test_interruption",
            ],
            "attempts": [{
                "status": "blocked",
                "interrupted": True,
                "timeout": 575,
                "elapsed_seconds": 96,
                "completed_cases": 42,
                "reason": reason,
                "output": "服务关闭，保留已通过用例并保存断点（合成样例）",
            }],
            "shard_count": 14,
            "failures": [],
        }
        summary = reason
    return {
        "status": "manual",
        "summary": summary,
        "planned": 1,
        "selection_source": "fixed_gate",
        "selection_scope": "full",
        "selection_summary": "固定交付门禁：执行项目完整测试套件（合成验收样例）。",
        "base": "preview-base-001",
        "conflicts": ["backend/conflict_checks.py"],
        "tests": [test],
    }


def _seed_resume_samples(conn, repo: Path, worktrees: Path) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO wb_conflict_batch(
               id,repo_root,instruction,status,current_session_id,last_error,
               created,updated,merge_mode,watch_new_prs,parallel_prepare,
               last_discovered_at,auto_cleanup_worktree
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            SAMPLE_RESUME_BATCH,
            str(repo.resolve()),
            "合成验收：进程异常终止与断点续跑",
            "failed",
            "preview-conflict-284",
            "合成样例：全量 pytest 曾异常终止，并在服务关闭后保留断点。",
            _now(5),
            _now(),
            "manual",
            0,
            1,
            "",
            0,
        ),
    )
    samples = (
        (
            "preview-conflict-283", 283, 1, "全量 pytest 异常终止后保留断点",
            "pytest 进程异常终止，退出码 -1。已保留 251 个已通过用例，自动续跑后仍异常终止。",
            "异常终止样例：展开提交前测试可核对退出码、已保留用例与基线状态。",
        ),
        (
            "preview-conflict-284", 284, 2, "服务关闭中断后从断点续跑",
            "验证因服务关闭中断，已保存断点，重启后可继续。",
            "断点续跑样例：展开提交前测试可核对中断原因、断点用例与基线状态。",
        ),
    )
    for session_id, number, order, title, error, context in samples:
        branch = f"conflict/pr-{number}"
        worktree = worktrees / f"pr-{number}"
        conn.execute(
            """INSERT OR REPLACE INTO wb_conflict_session(
                   id,requirement_id,source_kind,batch_id,batch_order,
                   requirement_title,repo_root,worktree_path,branch,base_branch,
                   pr_number,pr_head_ref,pr_head_sha,pr_url,pr_title,pr_body,
                   pr_state,status,last_output,context_summary,created,updated,
                   cleanup_state,context_mode,last_error
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                session_id, f"preview-requirement-{number}", "github_pr",
                SAMPLE_RESUME_BATCH, order, title, str(repo.resolve()),
                str(worktree.resolve()), branch, "main", number, branch,
                f"preview-sha-{number}", "", title,
                f"合成 PR #{number}，仅用于预览进程异常终止和断点续跑状态。",
                "open", "failed", context, context, _now(5), _now(1),
                "retained", "manual_resume" if number == 284 else "", error,
            ),
        )
        conn.execute(
            "INSERT OR REPLACE INTO wb_conflict_triage(session_id,report) VALUES(?,?)",
            (
                session_id,
                json.dumps(_resume_triage(number), ensure_ascii=False),
            ),
        )
        conn.execute(
            """INSERT OR REPLACE INTO wb_conflict_message(
                   id,session_id,role,content,metadata,created
               ) VALUES(?,?,?,?,?,?)""",
            (
                f"{session_id}-message-1", session_id, "assistant", context,
                "{}", _now(1),
            ),
        )
        conn.execute(
            """INSERT OR REPLACE INTO wb_conflict_event(
                   id,session_id,kind,title,detail,data,created
               ) VALUES(?,?,?,?,?,?,?)""",
            (
                f"{session_id}-event-1", session_id, "progress",
                "验证中断，已保存断点" if number == 284 else "预览样例已加载",
                error, "{}", _now(1),
            ),
        )


def seed(connect, database) -> bool:
    """Seed the isolated preview database once; never runs outside preview mode."""
    if os.environ.get("FLOWPILOT_PREVIEW") != "1":
        return False

    database = Path(database).resolve()
    fixture_root = database.parent / "preview-samples"
    repo = fixture_root / "demo-project"
    worktrees = fixture_root / "worktrees"
    _ensure_repo(fixture_root, repo, worktrees)

    import conflict_agent
    import conflict_cli_workspace
    import kanban

    with connect() as conn:
        conflict_agent._init(conn)
        kanban.save_board_settings(conn, str(repo.resolve()), source="local")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS preview_sample_state (
                   name TEXT PRIMARY KEY,
                   seeded_at TEXT NOT NULL
               )"""
        )
        main_seeded = bool(conn.execute(
            "SELECT 1 FROM preview_sample_state WHERE name=?", (MARKER,),
        ).fetchone())
        resume_seeded = bool(conn.execute(
            "SELECT 1 FROM preview_sample_state WHERE name=?", (RESUME_MARKER,),
        ).fetchone())
        if main_seeded and resume_seeded:
            return False
        if main_seeded:
            _seed_resume_samples(conn, repo, worktrees)
            conn.execute(
                "INSERT INTO preview_sample_state(name,seeded_at) VALUES(?,?)",
                (RESUME_MARKER, _now()),
            )
            conn.commit()
            return True

        now = _now()
        conn.execute(
            """INSERT OR REPLACE INTO wb_conflict_batch(
                   id,repo_root,instruction,status,current_session_id,last_error,
                   created,updated,merge_mode,watch_new_prs,parallel_prepare,
                   last_discovered_at,auto_cleanup_worktree
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                SAMPLE_BATCH,
                str(repo.resolve()),
                "按 PR 编号处理合成冲突样例",
                "failed",
                "preview-conflict-280",
                "合成样例：PR #280 有一项阻断提交的测试。",
                _now(3),
                now,
                "manual",
                0,
                1,
                "",
                0,
            ),
        )

        updated_offsets = {"preview-conflict-282": 0, "preview-conflict-280": 1, "preview-conflict-274": 2}
        titles = {
            274: "优化冲突合并信息区展开机制",
            280: "左侧栏按 PR 编号排序并支持批量删除",
            282: "加深 Git 树操作栏配色对比",
        }
        for session_id, number, order, status, _label in SAMPLE_SESSIONS:
            branch = f"conflict/pr-{number}"
            worktree = worktrees / f"pr-{number}"
            conn.execute(
                """INSERT INTO wb_conflict_session(
                       id,requirement_id,source_kind,batch_id,batch_order,
                       requirement_title,repo_root,worktree_path,branch,base_branch,
                       pr_number,pr_head_ref,pr_head_sha,pr_url,pr_title,pr_body,
                       pr_state,status,last_output,context_summary,created,updated,
                       cleanup_state,context_mode,last_error
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    session_id,
                    f"preview-requirement-{number}",
                    "github_pr",
                    SAMPLE_BATCH,
                    order,
                    titles[number],
                    str(repo.resolve()),
                    str(worktree.resolve()),
                    branch,
                    "main",
                    number,
                    branch,
                    f"preview-sha-{number}",
                    "",
                    titles[number],
                    f"合成 PR #{number}，仅用于预览冲突合并与 Git 树交互。",
                    "open",
                    status,
                    f"PR #{number} 合成处理摘要：请展开提交前测试、PR 详情与工作树、仓库锁进行验收。",
                    ("用户要求：保留被阻塞会话。\n已复测：批次位置。\n最近阻断：批量删除遗漏失败提示。"
                     if number == 280 else f"当前预览会话用于核对 PR #{number} 的排序、展开和批量删除体验。"),
                    _now(4),
                    _now(updated_offsets[session_id]),
                    "retained", "manual_resume" if number == 280 else "",
                    "合成样例 · " + conflict_cli_workspace.staging_error(
                        'error: open("frontend/ui-smoke.cjs"): Permission denied\n'
                        'error: unable to index file \'frontend/ui-smoke.cjs\'\n'
                        'fatal: updating files failed', 4,
                    ) if number == 282 else "",
                ),
            )
            conn.execute(
                "INSERT OR REPLACE INTO wb_conflict_triage(session_id,report) VALUES(?,?)",
                (session_id, json.dumps(_triage(number), ensure_ascii=False)),
            )
            conn.execute(
                """INSERT INTO wb_conflict_message(id,session_id,role,content,metadata,created)
                   VALUES(?,?,?,?,?,?)""",
                (
                    f"{session_id}-message-1",
                    session_id,
                    "assistant",
                    f"PR #{number} 预览会话已准备好，可检查测试、工作树、仓库锁与本页批量删除交互。",
                    "{}",
                    _now(1),
                ),
            )
            conn.execute(
                """INSERT INTO wb_conflict_event(id,session_id,kind,title,detail,data,created)
                   VALUES(?,?,?,?,?,?,?)""",
                (
                    f"{session_id}-event-1",
                    session_id,
                    "progress",
                    "预览样例已加载",
                    f"PR #{number} 的合成测试与工作树已准备完成。",
                    "{}",
                    _now(1),
                ),
            )

        conn.execute(
            """INSERT INTO wb_conflict_session(
                   id,requirement_id,source_kind,batch_order,requirement_title,
                   repo_root,worktree_path,branch,base_branch,pr_number,pr_title,
                   pr_body,pr_state,status,archived,archived_at,worktree_deleted,
                   cleanup_state,created,updated
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "preview-conflict-269",
                "preview-requirement-269",
                "github_pr",
                0,
                "已归档会话样例",
                str(repo.resolve()),
                "",
                "conflict/pr-269",
                "main",
                269,
                "已归档会话样例",
                "用于验证已归档会话展开区。",
                "open",
                "completed",
                1,
                _now(2),
                1,
                "deleted",
                _now(8),
                _now(2),
            ),
        )
        _seed_resume_samples(conn, repo, worktrees)
        conn.execute(
            "INSERT INTO preview_sample_state(name,seeded_at) VALUES(?,?)",
            (MARKER, now),
        )
        conn.execute(
            "INSERT INTO preview_sample_state(name,seeded_at) VALUES(?,?)",
            (RESUME_MARKER, now),
        )
        conn.commit()
    return True
