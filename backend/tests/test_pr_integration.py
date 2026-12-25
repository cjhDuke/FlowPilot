import sqlite3
import subprocess
from pathlib import Path

import pytest

import pr_integration


def _git(path, *args):
    result = subprocess.run(
        ["git", "-C", str(path), *args],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    return result.stdout.strip()


def _fixture(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "repo"
    remote = tmp_path / "upstream.git"
    root.mkdir()
    remote.mkdir()
    _git(remote, "init", "--bare")
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.test")
    (root / "base.txt").write_text("seed\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "seed")
    _git(root, "remote", "add", "upstream", str(remote))
    _git(root, "push", "upstream", "main")
    conn = sqlite3.connect(tmp_path / "flow.sqlite3")
    conn.row_factory = sqlite3.Row
    conn.executescript(pr_integration.SCHEMA + """
        CREATE TABLE IF NOT EXISTS git_worktree_base (
            repo TEXT NOT NULL,
            path TEXT NOT NULL,
            base_branch TEXT NOT NULL DEFAULT '',
            updated TEXT NOT NULL,
            PRIMARY KEY(repo, path)
        );
    """)
    return root, remote, conn


def test_integration_worktree_is_unique_and_fast_forwards(tmp_path, monkeypatch):
    root, _remote, conn = _fixture(tmp_path, monkeypatch)
    first = pr_integration.ensure_worktree(conn, root, "main", remote="upstream")
    second = pr_integration.ensure_worktree(conn, root, "main", remote="upstream")

    assert first["worktree_path"] == second["worktree_path"]
    assert first["branch"] == "flowpilot/integration-main"
    assert Path(first["worktree_path"]).is_dir()
    assert first["head_sha"] == second["head_sha"]

    (root / "base.txt").write_text("new target\n", encoding="utf-8")
    _git(root, "commit", "-am", "advance target")
    _git(root, "push", "upstream", "main")
    target_sha = _git(root, "rev-parse", "main")

    synced = pr_integration.sync_target(conn, root, "main", remote="upstream")
    assert synced["action"] == "fast-forward"
    assert synced["before"] == first["head_sha"]
    assert synced["after"] == target_sha
    assert _git(Path(first["worktree_path"]), "rev-parse", "HEAD") == target_sha


def test_integration_validation_rejects_stale_base_and_wrong_tree(tmp_path, monkeypatch):
    root, _remote, conn = _fixture(tmp_path, monkeypatch)
    binding = pr_integration.ensure_worktree(conn, root, "main", remote="upstream")
    pr_worktree = tmp_path / "pr"
    _git(root, "worktree", "add", "-b", "pr", str(pr_worktree), "main")
    (pr_worktree / "feature.txt").write_text("feature\n", encoding="utf-8")
    _git(pr_worktree, "add", ".")
    _git(pr_worktree, "commit", "-m", "feature")
    pr_sha = _git(pr_worktree, "rev-parse", "HEAD")
    pr_tree = _git(pr_worktree, "rev-parse", "HEAD^{tree}")
    session = {
        "id": "session-1",
        "source_kind": "github_pr",
        "status": "awaiting_acceptance",
        "repo_root": str(root),
        "base_branch": "main",
        "pr_number": 7,
        "pr_head_sha": pr_sha,
        "worktree_path": str(pr_worktree),
        "branch": "pr",
    }

    valid = pr_integration.validate_for_merge(
        conn, session, {"base": binding["head_sha"], "tree": pr_tree},
    )
    assert valid["valid"] is True and valid["pr_head_sha"] == pr_sha

    with pytest.raises(RuntimeError, match="目录树"):
        pr_integration.validate_for_merge(
            conn, session, {"base": binding["head_sha"], "tree": "0" * 40},
        )
    with pytest.raises(RuntimeError, match="基线"):
        pr_integration.validate_for_merge(
            conn, session, {"base": "1" * 40, "tree": pr_tree},
        )


def test_integration_worktree_rejects_unapproved_local_commits(tmp_path, monkeypatch):
    root, _remote, conn = _fixture(tmp_path, monkeypatch)
    binding = pr_integration.ensure_worktree(conn, root, "main", remote="upstream")
    worktree = Path(binding["worktree_path"])
    (worktree / "base.txt").write_text("unapproved\n", encoding="utf-8")
    _git(worktree, "commit", "-am", "local integration edit")
    local_sha = _git(worktree, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match="只能接收已验证"):
        pr_integration.sync_target(conn, root, "main", remote="upstream")
    assert _git(worktree, "rev-parse", "HEAD") == local_sha


def test_remove_integration_preserves_branch_and_refuses_dirty_tree(tmp_path, monkeypatch):
    root, _remote, conn = _fixture(tmp_path, monkeypatch)
    binding = pr_integration.ensure_worktree(conn, root, "main", remote="upstream")
    worktree = Path(binding["worktree_path"])
    (worktree / "base.txt").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="未保存改动"):
        pr_integration.remove_for_project(conn, root, "main", confirm=True)

    _git(worktree, "restore", "base.txt")
    removed = pr_integration.remove_for_project(conn, root, "main", confirm=True)
    assert removed["removed"] is True and removed["branch_retained"] is True
    assert not worktree.exists()
    assert _git(root, "show-ref", "--verify", "refs/heads/flowpilot/integration-main")
