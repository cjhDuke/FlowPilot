"""Dev-only GitHub Issue recovery fixture loaded through explicit environment config."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import github_issue_attachments
import github_issues
import kanban
import requirement_attachments

ENV_MODE = "FLOWPILOT_GITHUB_SYNC_DEMO"
DEMO_GITHUB_REPO = "flowpilot-demo/issue-recovery"
DEMO_ISSUE_NUMBER = 901
DEMO_ASSIGNEE = "本地验收负责人"

_installed_mode = ""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def configured_mode():
    return os.environ.get(ENV_MODE, "").strip().lower()


def _demo_info():
    owner, name = DEMO_GITHUB_REPO.split("/", 1)
    return {
        "owner": owner,
        "name": name,
        "full_name": DEMO_GITHUB_REPO,
        "html_url": f"https://github.com/{DEMO_GITHUB_REPO}",
        "remote": "upstream",
        "default_branch": "main",
    }


def _demo_card():
    stamp = "2026-12-28T08:00:00Z"
    return {
        "id": github_issues.issue_id(DEMO_GITHUB_REPO, DEMO_ISSUE_NUMBER),
        "title": f"GitHub Issue #{DEMO_ISSUE_NUMBER}：恢复误判删除的本地需求",
        "detail": "这是开发验收样例：同步后应恢复 Issue 关联，同时保留本地状态、负责人和附件。",
        "status": "backlog",
        "priority": "high",
        "assignee": "octocat",
        "tags": ["GitHub同步", "验收样例", "本地数据保留"],
        "github_repo": DEMO_GITHUB_REPO,
        "github_number": DEMO_ISSUE_NUMBER,
        "github_url": f"https://github.com/{DEMO_GITHUB_REPO}/issues/{DEMO_ISSUE_NUMBER}",
        "github_updated_at": stamp,
        "created": stamp,
        "updated": stamp,
    }


def _same_repo(value, root):
    try:
        return Path(value).resolve() == root.resolve()
    except (OSError, TypeError, ValueError):
        return False


def _seed(connect, root):
    repo = str(root.resolve())
    card = _demo_card()
    with connect("初始化 GitHub 同步验收样例") as conn:
        kanban.save_board_settings(
            conn, repo, "github", "upstream", DEMO_GITHUB_REPO,
        )
        existing = conn.execute(
            "SELECT id FROM requirement WHERE id=?",
            (card["id"],),
        ).fetchone()
        if existing is None:
            kanban._insert_github_card(conn, card, repo)
            kanban.mark_github_issue_deleted(conn, card["id"])
        conn.execute(
            """UPDATE requirement
               SET status='doing',assignee=?,plan_group=?,plan_key=?,
                   github_issue_deleted=1,github_number=NULL,github_url='',
                   github_updated_at='',updated=?
               WHERE id=?""",
            (
                DEMO_ASSIGNEE, "本地数据保留", "DEMO",
                _now(), card["id"],
            ),
        )
        attachment_count = conn.execute(
            """SELECT COUNT(*) FROM requirement_attachment
               WHERE requirement_id=? AND filename=?""",
            (card["id"], "本地保留说明.txt"),
        ).fetchone()[0]
        if not attachment_count:
            requirement_attachments.save_many(
                conn,
                card["id"],
                [(
                    "本地保留说明.txt",
                    "这是一条仅用于开发验收的本地附件；恢复 GitHub Issue 后应继续保留。\n".encode(
                        "utf-8",
                    ),
                )],
            )


def _install_github_overrides(root, mode):
    original_repo_info = github_issues.repo_info
    original_pull_issues = github_issues.pull_issues
    original_attachments = github_issue_attachments.sync_issue_attachments

    def repo_info(repo_path, remote="upstream"):
        if _same_repo(repo_path, root):
            return _demo_info()
        return original_repo_info(repo_path, remote)

    def pull_issues(conn, repo_path, remote="upstream"):
        if not _same_repo(repo_path, root):
            return original_pull_issues(conn, repo_path, remote=remote)
        if mode == "error":
            raise RuntimeError(
                "模拟 GitHub 同步异常：服务端数据库写入失败（验收样例）。",
            )
        return {
            "repository": _demo_info(),
            "issues": [_demo_card()],
            "list_complete": True,
        }

    def sync_issue_attachments(conn, repo_path, card, **kwargs):
        if _same_repo(repo_path, root):
            return {
                "uploaded": 0,
                "downloaded": 0,
                "removed": 0,
                "failed": 0,
                "errors": [],
            }
        return original_attachments(conn, repo_path, card, **kwargs)

    github_issues.repo_info = repo_info
    github_issues.pull_issues = pull_issues
    github_issue_attachments.sync_issue_attachments = sync_issue_attachments


def install(connect, root):
    global _installed_mode
    mode = configured_mode()
    if not mode:
        return ""
    if mode not in {"restore", "error"}:
        raise RuntimeError(
            f"{ENV_MODE} 仅支持 restore 或 error，当前为：{mode}",
        )
    if _installed_mode:
        return _installed_mode
    root = Path(root).resolve()
    os.environ.setdefault(
        "FLOWPILOT_REQUIREMENT_ATTACHMENT_DIR",
        str(root / ".trash" / "github-sync-demo-attachments"),
    )
    _seed(connect, root)
    _install_github_overrides(root, mode)
    _installed_mode = mode
    return mode
