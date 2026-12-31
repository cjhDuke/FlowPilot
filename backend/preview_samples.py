"""Synthetic preview data for exercising the current Agent-owned conflict flow."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path


REQUIREMENT_SAMPLE_MARKER = "requirement-claim-performance-v1"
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
    _ensure_claim_remote(repo, base)
    worktrees.mkdir(parents=True, exist_ok=True)
    return repo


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
        "解决 batch_sample.py 冲突，自行验证并提交整批验收。"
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
            "已完成隔离合并并复核改动，验收前未更新远端。",
            _now(1), now,
        ),
    )
    conn.execute(
        """INSERT OR REPLACE INTO wb_conflict_batch(
               id,repo_root,instruction,status,current_session_id,last_error,created,updated,
               last_discovered_at,agent_session_id,integration_branch,
               integration_worktree_path,integration_base,integration_head,integration_tree,
               verified_base,verified_head,verified_tree,verification_status,
               publish_state,published_head,publish_error,published_at
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            batch_id, str(repo.resolve()), instruction, "waiting_acceptance",
            pr_sessions[BATCH_AGENT_PRS[0]], "", _now(1), now,
            "", agent_id, manifest["integration_branch"],
            str(worktree), base, integration_head, integration_tree,
            base, integration_head, integration_tree, "agent_review",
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
            "verification_status": "agent_review",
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
        "status": "agent_review", "summary": "合成样例已检查 2 个独立合并提交。",
        "batch_mode": True,
        "batch_inputs": {"base": base, "head": integration_head, "tree": integration_tree,
                         "branch": manifest["integration_branch"], "pulls": manifest["heads"]},
        "base": base, "head": integration_head, "tree": integration_tree,
        "updated": now,
    }
    conn.execute(
        "INSERT OR REPLACE INTO wb_conflict_triage(session_id,report) VALUES(?,?)",
        (agent_id, json.dumps(report, ensure_ascii=False)),
    )
    timeline = [
        ("message", "user", "请合并 PR #305 与 #306，保留搜索与键盘导航的双方功能，"
         "并自行验证。", ""),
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
        ("message", "assistant", "已确认合并提交和工作树状态，准备验证合并结果。", ""),
        ("event", "command", "Agent 运行测试", "pytest -q", {"command": "pytest -q"}),
        ("message", "assistant", "Agent 自测完成，整批等待人工验收；验收前不会更新远端。", ""),
        ("event", "progress", "批次待整批验收",
         "2 个 PR 均保留独立 merge commit；验收前远端保持不变。", {}),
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
    """Seed isolated preview data once and never touch a normal database."""
    if os.environ.get("FLOWPILOT_PREVIEW") != "1":
        return False

    database = Path(database).resolve()
    fixture_root = database.parent / "preview-samples"
    repo = _ensure_repo(
        fixture_root,
        fixture_root / "demo-project",
        fixture_root / "worktrees",
    )

    import conflict_agent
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
        now = _now()
        changed = _seed_requirement_claim_samples(conn, repo, now)
        seeded = bool(conn.execute(
            "SELECT 1 FROM preview_sample_state WHERE name=?",
            (BATCH_AGENT_MARKER,),
        ).fetchone())
        sample_ready = (fixture_root / "batch-project" / ".git").exists()
        if not seeded or not sample_ready:
            _seed_batch_agent_sample(
                conn, repo, fixture_root / "worktrees", fixture_root, now=now,
            )
            conn.execute(
                "INSERT OR REPLACE INTO preview_sample_state(name,seeded_at) VALUES(?,?)",
                (BATCH_AGENT_MARKER, now),
            )
            changed = True
        if changed:
            conn.commit()
        return changed
