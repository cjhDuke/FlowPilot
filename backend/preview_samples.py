"""Synthetic preview data for exercising the conflict merge and Git tree pages."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path


MARKER = "conflict-git-tree-ui-v1"
RESUME_MARKER = "conflict-test-resume-v1"
REQUIREMENT_SAMPLE_MARKER = "requirement-claim-performance-v1"
SAMPLE_BATCH = "preview-conflict-batch-001"
PRIORITY_MARKER = "conflict-priority-queue-v1"
PRIORITY_BATCH = "preview-conflict-priority-001"
SAMPLE_RESUME_BATCH = "preview-conflict-resume-batch-001"
SAMPLE_REQUIREMENTS = (
    (
        "验收样例 1：快速领取并创建 Worktree",
        "点击本卡片的「领取」，保留默认分支与 Worktree 根目录后确认。"
        "预期很快完成：进度依次显示检查或同步 main、创建 Worktree、初始化主 Agent，"
        "随后卡片进入「进行中」并可直接打开主 Agent。",
        "high",
        ["验收样例", "领取优化"],
    ),
    (
        "验收样例 2：快速创建新需求",
        "点击需求看板「新建」，填写任意标题与说明后保存。"
        "预期很快出现在「待办」列并弹出创建完成通知，无需刷新整板。",
        "medium",
        ["验收样例", "创建优化"],
    ),
)
BATCH_AGENT_MARKER = "conflict-batch-agent-v1"
BATCH_AGENT_BATCH = "preview-batch-agent-batch-001"
BATCH_AGENT_SESSION = "6d1d9036-0f6e-4335-9df5-b1f488fd39c9"
BATCH_AGENT_PRS = (305, 306)
SAMPLE_SESSIONS = (
    ("preview-conflict-282", 282, 3, "failed", "失败样例 · 隔离副本暂存受阻"),
    ("preview-conflict-274", 274, 1, "completed", "已合并样例 · 可清理工作树"),
    ("preview-conflict-280", 280, 2, "failed", "修复接续样例 · 3 项检查中 2 项通过"),
)
PRIORITY_SESSIONS = (
    ("preview-conflict-301", 301, 1, "历史批次队列样例 · 当前 PR #301"),
    ("preview-conflict-302", 302, 2, "历史批次队列样例 · 候选 PR #302"),
    ("preview-conflict-303", 303, 3, "历史批次队列样例 · 候选 PR #303"),
    ("preview-conflict-304", 304, 4, "历史批次队列样例 · 候选 PR #304"),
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

    _ensure_claim_remote(repo, base)
    worktrees.mkdir(parents=True, exist_ok=True)
    for number, label in (
        (274, "界面整理"), (280, "冲突排序"), (282, "测试追踪"),
        (283, "进程异常终止"), (284, "断点续跑"),
        (301, "当前处理对象"), (302, "等待处理对象 A"),
        (303, "等待处理对象 B"), (304, "等待处理对象 C"),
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


def _ensure_claim_remote(repo: Path, fixture_root: Path) -> None:
    remote = fixture_root / "demo-remote.git"
    if not remote.exists():
        subprocess.run(
            ["git", "init", "--bare", "-b", "main", str(remote)],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
    origin = subprocess.run(
        ["git", "-C", str(repo), "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if origin.returncode != 0:
        _git(repo, "remote", "add", "origin", str(remote))
    elif Path(origin.stdout.strip()).resolve() != remote.resolve():
        _git(repo, "remote", "set-url", "origin", str(remote))
    upstream = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "--symbolic-full-name",
         "main@{upstream}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.strip()
    remote_main = subprocess.run(
        ["git", "-C", str(remote), "rev-parse", "--verify",
         "refs/heads/main^{commit}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.strip()
    local_main = _git(repo, "rev-parse", "refs/heads/main")
    if upstream != "origin/main" or remote_main != local_main:
        try:
            _git(repo, "push", "-u", "origin", "main")
        except subprocess.CalledProcessError:
            pass


def _seed_requirement_claim_samples(conn, repo: Path, now: str) -> bool:
    import kanban

    if conn.execute(
        "SELECT 1 FROM preview_sample_state WHERE name=?",
        (REQUIREMENT_SAMPLE_MARKER,),
    ).fetchone():
        return False
    for title, detail, priority, tags in SAMPLE_REQUIREMENTS:
        kanban._create_card_record(
            conn,
            kanban.CardCreate(
                title=title,
                detail=detail,
                status="backlog",
                priority=priority,
                tags=tags,
                project_repo=str(repo.resolve()),
            ),
        )
    conn.execute(
        "INSERT INTO preview_sample_state(name,seeded_at) VALUES(?,?)",
        (REQUIREMENT_SAMPLE_MARKER, now),
    )
    return True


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


def _seed_priority_batch(conn, repo: Path, worktrees: Path, *, now: str) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO wb_conflict_batch(
               id,repo_root,instruction,status,current_session_id,last_error,
               created,updated,merge_mode,watch_new_prs,parallel_prepare,
               last_discovered_at,auto_cleanup_worktree
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            PRIORITY_BATCH,
            str(repo.resolve()),
            "历史批次队列样例：查看当前 PR、等待队列和批次进度。",
            "paused",
            "preview-conflict-301",
            "",
            _now(2),
            now,
            "manual",
            0,
            1,
            "",
            0,
        ),
    )
    for session_id, number, order, title in PRIORITY_SESSIONS:
        branch = f"conflict/pr-{number}"
        worktree = worktrees / f"pr-{number}"
        conn.execute(
            """INSERT OR REPLACE INTO wb_conflict_session(
                   id,requirement_id,source_kind,batch_id,batch_order,
                   requirement_title,repo_root,worktree_path,branch,base_branch,
                   pr_number,pr_head_ref,pr_head_sha,pr_url,pr_title,pr_body,
                   pr_state,status,last_output,context_summary,created,updated,
                   cleanup_state,context_mode
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                session_id,
                f"preview-requirement-{number}",
                "github_pr",
                PRIORITY_BATCH,
                order,
                title,
                str(repo.resolve()),
                str(worktree.resolve()),
                branch,
                "main",
                number,
                branch,
                f"preview-sha-{number}",
                "",
                title,
                f"合成 PR #{number}，用于验证历史批次队列与进度展示。",
                "open",
                "ready",
                "合成预览：可在左侧会话行与批次摘要中查看队列和处理顺序。",
                "本批次处于暂停状态，恢复后继续处理等待队列。",
                _now(3),
                _now(1),
                "retained",
                "",
            ),
        )
        conn.execute(
            "INSERT OR REPLACE INTO wb_conflict_triage(session_id,report) VALUES(?,?)",
            (session_id, json.dumps(_triage(number), ensure_ascii=False)),
        )
        conn.execute(
            """INSERT OR REPLACE INTO wb_conflict_event(
                   id,session_id,kind,title,detail,data,created
               ) VALUES(?,?,?,?,?,?,?)""",
            (
                f"{session_id}-event-priority",
                session_id,
                "progress",
                "历史批次队列样例已加载",
                f"PR #{number} 已加入等待队列，可在左侧查看批次进度。",
                "{}",
                _now(1),
            ),
        )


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


def _run_git(repo: Path, *args: str):
    env = os.environ.copy()
    env.update({
        "GIT_AUTHOR_NAME": "FlowPilot Preview",
        "GIT_AUTHOR_EMAIL": "preview@flowpilot.invalid",
        "GIT_COMMITTER_NAME": "FlowPilot Preview",
        "GIT_COMMITTER_EMAIL": "preview@flowpilot.invalid",
    })
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", env=env,
    )


def _ensure_batch_agent_fixture(fixture_root: Path, repo: Path, worktrees: Path):
    remote = fixture_root / "batch-demo-upstream.git"
    if not remote.exists():
        subprocess.run(
            ["git", "init", "--bare", str(remote)],
            check=True, capture_output=True, text=True, encoding="utf-8",
        )
    remotes = _git(repo, "remote").split()
    if "upstream" in remotes:
        if _git(repo, "remote", "get-url", "upstream") != str(remote):
            raise RuntimeError("预览远端已变化，保留现场。")
    else:
        _git(repo, "remote", "add", "upstream", str(remote))
    if _git(repo, "remote", "get-url", "--push", "--all", "upstream") != str(remote):
        raise RuntimeError("样例只能使用指定的本地仓库。")
    manifest_path = fixture_root / "batch-agent-sample.json"
    manifest = {}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
    if not manifest or not manifest.get("integration_branch"):
        _git(repo, "checkout", "-q", "main")
        sample = repo / "batch_sample.py"
        if not sample.exists():
            sample.write_text('VALUE = "base"\n', encoding="utf-8")
            _git(repo, "add", "batch_sample.py")
            _git(repo, "commit", "-m", "准备单 Agent 批次预览样例")
        base = _git(repo, "rev-parse", "HEAD")
        _git(repo, "push", "upstream", "main:main")
        heads = {}
        for number in BATCH_AGENT_PRS:
            branch = f"preview/batch-pr-{number}"
            _git(repo, "checkout", "-q", "-b", branch, base)
            (repo / "batch_sample.py").write_text(
                f'VALUE = "pr-{number}"\n', encoding="utf-8",
            )
            _git(repo, "add", "batch_sample.py")
            _git(repo, "commit", "-m", f"preview: PR #{number} 修改 batch_sample.py")
            head = _git(repo, "rev-parse", "HEAD")
            _git(repo, "push", "upstream", f"{head}:refs/pull/{number}/head")
            heads[str(number)] = head
        integration_branch = f"flowpilot/conflict-batch-preview-{base[:8]}-main"
        _git(repo, "checkout", "-q", "-b", integration_branch, base)
        _git(repo, "merge", "--no-ff", heads["305"], "-m", "Merge PR #305")
        merged = _run_git(repo, "merge", "--no-ff", "--no-commit", heads["306"])
        if merged.returncode:
            (repo / "batch_sample.py").write_text(
                'VALUE = "pr-306"\n', encoding="utf-8",
            )
            _git(repo, "add", "batch_sample.py")
        _git(repo, "commit", "-m", "Merge PR #306 并解决冲突")
        integration_head = _git(repo, "rev-parse", "HEAD")
        integration_tree = _git(repo, "rev-parse", "HEAD^{tree}")
        _git(repo, "checkout", "-q", "main")
        manifest = {
            "base": base,
            "heads": heads,
            "integration_branch": integration_branch,
            "integration_head": integration_head,
            "integration_tree": integration_tree,
            "remote": "upstream",
        }
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8",
        )
    target = worktrees / "batch-agent-integration"
    if not target.is_dir():
        worktrees.mkdir(parents=True, exist_ok=True)
        _git(repo, "worktree", "add", str(target), manifest["integration_branch"])
    manifest["integration_worktree"] = str(target.resolve())
    return manifest


def _seed_batch_agent_sample(conn, repo: Path, worktrees: Path,
                             fixture_root: Path, *, now: str) -> None:
    import conflict_batch_integration as batch_integration

    repo = fixture_root / "batch-project"
    if not repo.exists():
        repo.mkdir()
        _git(repo, "init", "-b", "main")
        (repo / "README.md").write_text("# 合成批次验收仓库\n", encoding="utf8")
        _git(repo, "add", "README.md")
        _git(repo, "commit", "-m", "预览初始化")
    manifest = _ensure_batch_agent_fixture(fixture_root, repo, worktrees)
    base = manifest["base"]
    integration_head = manifest["integration_head"]
    integration_tree = manifest["integration_tree"]
    worktree = Path(manifest["integration_worktree"])
    batch_id = BATCH_AGENT_BATCH
    agent_id = BATCH_AGENT_SESSION
    instruction = (
        "单 Agent 批次预览：在隔离集成分支自主合并 PR #305 与 #306，"
        "解决 batch_sample.py 冲突，固定门禁通过后整批一次验收并统一更新远端。"
    )
    pr_sessions = {
        number: f"preview-batch-agent-pr-{number}" for number in BATCH_AGENT_PRS
    }
    items = [
        {"id": pr_sessions[number], "pr_number": number,
         "pr_head_sha": manifest["heads"][str(number)]}
        for number in BATCH_AGENT_PRS
    ]
    evidence = batch_integration.inspect_merges(worktree, base, items)
    if not evidence["all_merged"] or not evidence["clean"]:
        raise RuntimeError("样例本地集成未完成。")
    checks = [record["merge_commit"] for record in evidence["merges"]]
    by_pr = {
        int(entry["pr_number"]): entry
        for entry in evidence.get("merges") or []
    }
    conn.execute(
        """INSERT OR REPLACE INTO wb_conflict_session(
               id,requirement_id,source_kind,batch_id,batch_order,requirement_title,
               repo_root,worktree_path,branch,base_branch,base_remote,pr_body,
               pr_state,status,cli_id,provider_mode,provider_id,model,reasoning_effort,
               last_output,created,updated
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            agent_id, f"batch:{batch_id}", "batch", "", 0, "单 Agent 批次预览",
            str(repo.resolve()), str(worktree), manifest["integration_branch"],
            "main", manifest["remote"], instruction, "open", "awaiting_acceptance",
            "codex", "official", "", "", "",
            "已完成隔离合并并通过固定门禁，验收前未更新远端。",
            _now(1), now,
        ),
    )
    conn.execute(
        """INSERT OR REPLACE INTO wb_conflict_batch(
               id,repo_root,instruction,status,current_session_id,last_error,created,updated,
               merge_mode,watch_new_prs,parallel_prepare,auto_cleanup_worktree,
               last_discovered_at,agent_session_id,integration_branch,
               integration_worktree_path,integration_base,integration_head,integration_tree,
               verified_base,verified_head,verified_tree,verification_status,
               publish_state,published_head,publish_error,published_at
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            batch_id, str(repo.resolve()), instruction, "waiting_acceptance",
            pr_sessions[BATCH_AGENT_PRS[0]], "", _now(1), now,
            "manual", 0, 1, 0, "", agent_id, manifest["integration_branch"],
            str(worktree), base, integration_head, integration_tree,
            base, integration_head, integration_tree, "passed",
            "pending", "", "", "",
        ),
    )
    titles = {
        305: "单 Agent 批次样例 · PR #305 调整 batch_sample.py",
        306: "单 Agent 批次样例 · PR #306 修改同一文件并制造冲突",
    }
    for order, number in enumerate(BATCH_AGENT_PRS, 1):
        entry = dict(by_pr.get(number) or {})
        entry.update({
            "verification_status": "passed",
            "verification_summary": "合成样例已检查 2 个独立合并提交。",
            "verified_base": base,
            "verified_head": integration_head,
            "verified_tree": integration_tree,
            "publish_status": "pending",
        })
        conn.execute(
            """INSERT OR REPLACE INTO wb_conflict_session(
                   id,requirement_id,source_kind,batch_id,batch_order,requirement_title,
                   repo_root,worktree_path,branch,base_branch,base_remote,pr_number,
                   pr_head_ref,pr_head_sha,pr_url,pr_title,pr_body,pr_state,status,
                   integration_commit,integration_tree,integration_state,
                   integration_evidence,created,updated
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                pr_sessions[number], f"preview-batch-agent-requirement-{number}",
                "github_pr", batch_id, order, titles[number],
                str(repo.resolve()), "", f"preview/batch-pr-{number}", "main",
                manifest["remote"], number, f"preview/batch-pr-{number}",
                manifest["heads"][str(number)], "", titles[number],
                f"合成 PR #{number}，用于验证单 Agent 隔离集成与整批验收界面。",
                "open", "awaiting_acceptance", entry.get("merge_commit") or "",
                entry.get("tree") or integration_tree, "merged",
                json.dumps(entry, ensure_ascii=False), _now(1), now,
            ),
        )
    report = {
        "status": "passed", "summary": "合成样例已检查 2 个独立合并提交。",
        "batch_mode": True,
        "batch_inputs": {"base": base, "head": integration_head, "tree": integration_tree,
                         "branch": manifest["integration_branch"], "pulls": manifest["heads"]},
        "base": base, "head": integration_head, "tree": integration_tree,
        "planned": 1, "planned_cases": len(checks), "updated": now,
        "required_case_ids": checks,
        "tests": [{
            "file": "本地提交关系检查（合成样例）", "status": "passed", "reason": "已核对双亲提交",
            "failures": [], "completed_cases": len(checks), "passed_cases": checks,
            "cases": [{"id": commit, "name": f"PR #{n} 的独立合并提交",
                       "status": "passed", "required": True}
                      for n, commit in zip(BATCH_AGENT_PRS, checks)],
        }],
    }
    conn.execute(
        "INSERT OR REPLACE INTO wb_conflict_triage(session_id,report) VALUES(?,?)",
        (agent_id, json.dumps(report, ensure_ascii=False)),
    )
    timeline = [
        ("message", "user", "请合并 PR #305 与 #306，保留搜索与键盘导航的双方功能，"
         "并按项目固定门禁验证。", ""),
        ("event", "progress", "检查冲突文件", "git diff --name-only --diff-filter=U",
         {"command": "git diff --name-only --diff-filter=U"}),
        ("message", "assistant", "已检查 batch_sample.py 的冲突，先合入 PR #305，"
         "再处理 PR #306。", ""),
        ("event", "command", "合入 PR #305", "git merge --no-ff <PR #305>",
         {"command": "git merge --no-ff <PR #305>"}),
        ("message", "assistant", "PR #305 已形成独立 merge commit，继续合入 PR #306。", ""),
        ("event", "command", "合入 PR #306", "git merge --no-ff <PR #306>",
         {"command": "git merge --no-ff <PR #306>"}),
        ("message", "assistant", "PR #306 的冲突已在隔离分支解决，双方有效功能均保留。", ""),
        ("event", "command", "提交冲突修复", "git commit -m 'Merge PR #306'",
         {"command": "git commit -m 'Merge PR #306'"}),
        ("message", "assistant", "已确认合并提交和工作树状态，准备交付固定门禁。", ""),
        ("event", "command", "运行固定门禁", "pytest -q", {"command": "pytest -q"}),
        ("message", "assistant", "固定门禁已通过，整批等待人工验收；验收前不会更新远端。", ""),
        ("event", "progress", "批次待整批验收",
         "2 个 PR 均保留独立 merge commit；固定门禁通过；验收前远端保持不变。", {}),
    ]
    started = datetime.now(timezone.utc) - timedelta(minutes=6)
    for index, item in enumerate(timeline):
        created = (started + timedelta(seconds=index * 30)).isoformat()
        if item[0] == "message":
            conn.execute(
                """INSERT OR REPLACE INTO wb_conflict_message(
                       id,session_id,role,content,metadata,created
                   ) VALUES(?,?,?,?,?,?)""",
                (
                    f"{agent_id}-message-{index}", agent_id, item[1], item[2],
                    "{}", created,
                ),
            )
        else:
            conn.execute(
                """INSERT OR REPLACE INTO wb_conflict_event(
                       id,session_id,kind,title,detail,data,created
                   ) VALUES(?,?,?,?,?,?,?)""",
                (
                    f"{agent_id}-event-{index}", agent_id, item[1], item[2], item[3],
                    json.dumps(item[4], ensure_ascii=False), created,
                ),
            )


def batch_workspace(session):
    if session["id"] != BATCH_AGENT_SESSION:
        return None
    repo = Path(session["repo_root"]).resolve()
    remote = repo.parent / "batch-demo-upstream.git"
    if (repo.name != "batch-project" or not remote.is_dir()
            or _git(repo, "remote", "get-url", "upstream") != str(remote)
            or _git(repo, "remote", "get-url", "--push", "--all", "upstream") != str(remote)):
        raise RuntimeError("预览仓库只允许使用隔离的本地远端。")
    return {"path": repo, "upstream_remote": "upstream",
            "base": {"full_name": "preview/batch-project", "git_url": str(remote)}}


def seed_dev_batch(connect, database):
    """Never change the user's board, repository selection or sync settings."""
    with connect() as conn:
        if conn.execute("SELECT 1 FROM wb_conflict_session LIMIT 1").fetchone():
            return
        root = Path(database).parent / "preview-samples"
        root.mkdir(parents=True, exist_ok=True)
        _seed_batch_agent_sample(conn, None, root / "worktrees", root, now=_now())
        conn.commit()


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
        requirement_seeded = _seed_requirement_claim_samples(conn, repo, _now())
        seeded_markers = {
            name: bool(conn.execute(
                "SELECT 1 FROM preview_sample_state WHERE name=?", (name,),
            ).fetchone())
            for name in (MARKER, PRIORITY_MARKER, RESUME_MARKER, BATCH_AGENT_MARKER)
        }
        if seeded_markers[MARKER]:
            changed = requirement_seeded
            if not seeded_markers[PRIORITY_MARKER]:
                _seed_priority_batch(conn, repo, worktrees, now=_now())
                conn.execute(
                    "INSERT OR REPLACE INTO preview_sample_state(name,seeded_at) VALUES(?,?)",
                    (PRIORITY_MARKER, _now()),
                )
                changed = True
            if not seeded_markers[RESUME_MARKER]:
                _seed_resume_samples(conn, repo, worktrees)
                conn.execute(
                    "INSERT OR REPLACE INTO preview_sample_state(name,seeded_at) VALUES(?,?)",
                    (RESUME_MARKER, _now()),
                )
                changed = True
            if not seeded_markers[BATCH_AGENT_MARKER]:
                _seed_batch_agent_sample(conn, repo, worktrees, fixture_root, now=_now())
                conn.execute(
                    "INSERT OR REPLACE INTO preview_sample_state(name,seeded_at) VALUES(?,?)",
                    (BATCH_AGENT_MARKER, _now()),
                )
                changed = True
            if changed:
                conn.commit()
            return changed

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
        conn.execute(
            "INSERT INTO preview_sample_state(name,seeded_at) VALUES(?,?)",
            (MARKER, now),
        )
        if not seeded_markers[PRIORITY_MARKER]:
            _seed_priority_batch(conn, repo, worktrees, now=now)
            conn.execute(
                "INSERT OR REPLACE INTO preview_sample_state(name,seeded_at) VALUES(?,?)",
                (PRIORITY_MARKER, now),
            )
        if not seeded_markers[RESUME_MARKER]:
            _seed_resume_samples(conn, repo, worktrees)
            conn.execute(
                "INSERT OR REPLACE INTO preview_sample_state(name,seeded_at) VALUES(?,?)",
                (RESUME_MARKER, now),
            )
        if not seeded_markers[BATCH_AGENT_MARKER]:
            _seed_batch_agent_sample(conn, repo, worktrees, fixture_root, now=now)
            conn.execute(
                "INSERT OR REPLACE INTO preview_sample_state(name,seeded_at) VALUES(?,?)",
                (BATCH_AGENT_MARKER, now),
            )
        conn.commit()
    return True
