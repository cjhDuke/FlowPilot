import sqlite3
import subprocess
import threading
import time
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
    conn = sqlite3.connect(
        tmp_path / "flow.sqlite3", check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.executescript(pr_integration.SCHEMA + """
        CREATE TABLE IF NOT EXISTS probe (
            id INTEGER PRIMARY KEY
        );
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


def _external_write(db_path):
    connection = sqlite3.connect(str(db_path), timeout=0.2)
    try:
        started = time.monotonic()
        connection.execute("INSERT INTO probe(id) VALUES(?)", (time.time_ns(),))
        connection.commit()
        return time.monotonic() - started
    finally:
        connection.close()


def test_ensure_worktree_releases_sqlite_write_lock_before_slow_fetch(
    tmp_path, monkeypatch,
):
    root, _remote, conn = _fixture(tmp_path, monkeypatch)
    entered, release = threading.Event(), threading.Event()
    original_fetch = pr_integration._fetch_target
    result = {}

    def slow_fetch(*args, **kwargs):
        entered.set()
        assert release.wait(15)
        return original_fetch(*args, **kwargs)

    def run():
        try:
            result["value"] = pr_integration.ensure_worktree(
                conn, root, "main", remote="upstream",
            )
        except BaseException as error:
            result["error"] = error

    conn.execute("INSERT INTO probe(id) VALUES(1)")
    assert conn.in_transaction
    monkeypatch.setattr(pr_integration, "_fetch_target", slow_fetch)
    worker = threading.Thread(target=run)
    worker.start()
    try:
        assert entered.wait(15)
        assert not conn.in_transaction
        elapsed = _external_write(tmp_path / "flow.sqlite3")
        assert elapsed < 1.0
    finally:
        release.set()
        worker.join(15)
    assert not worker.is_alive()
    assert "error" not in result, result.get("error")
    assert Path(result["value"]["worktree_path"]).is_dir()
    assert not conn.in_transaction


def test_sync_target_releases_sqlite_write_lock_during_fetch_and_merge(
    tmp_path, monkeypatch,
):
    root, _remote, conn = _fixture(tmp_path, monkeypatch)
    binding = pr_integration.ensure_worktree(
        conn, root, "main", remote="upstream",
    )
    (root / "base.txt").write_text("advanced\n", encoding="utf-8")
    _git(root, "commit", "-am", "advance remote target")
    _git(root, "push", "upstream", "main")

    fetch_entered, fetch_release = threading.Event(), threading.Event()
    merge_entered, merge_release = threading.Event(), threading.Event()
    original_fetch = pr_integration._fetch_target
    original_run = pr_integration.git_tree._run
    result = {}

    def slow_fetch(*args, **kwargs):
        fetch_entered.set()
        assert fetch_release.wait(15)
        return original_fetch(*args, **kwargs)

    def slow_run(cwd, args, **kwargs):
        if args and args[0] == "merge" and "--ff-only" in args:
            merge_entered.set()
            assert merge_release.wait(15)
        return original_run(cwd, args, **kwargs)

    def run():
        try:
            result["value"] = pr_integration.sync_target(
                conn, root, "main", remote="upstream",
            )
        except BaseException as error:
            result["error"] = error

    monkeypatch.setattr(pr_integration, "_fetch_target", slow_fetch)
    monkeypatch.setattr(pr_integration.git_tree, "_run", slow_run)
    worker = threading.Thread(target=run)
    worker.start()
    try:
        assert fetch_entered.wait(15)
        assert not conn.in_transaction
        assert _external_write(tmp_path / "flow.sqlite3") < 1.0
        fetch_release.set()
        assert merge_entered.wait(15)
        assert not conn.in_transaction
        assert _external_write(tmp_path / "flow.sqlite3") < 1.0
    finally:
        fetch_release.set()
        merge_release.set()
        worker.join(15)
    assert not worker.is_alive()
    assert "error" not in result, result.get("error")
    assert result["value"]["after"] != binding["head_sha"]
    assert not conn.in_transaction


def test_record_merge_commits_and_returns_without_open_transaction(
    tmp_path, monkeypatch,
):
    root, _remote, conn = _fixture(tmp_path, monkeypatch)
    binding = pr_integration.ensure_worktree(
        conn, root, "main", remote="upstream",
    )
    entered, release = threading.Event(), threading.Event()
    observed = {}
    result = {}

    def slow_sync(*args, **kwargs):
        entered.set()
        assert release.wait(15)
        writer = sqlite3.connect(str(tmp_path / "flow.sqlite3"), timeout=0.2)
        try:
            observed["last_pr"] = writer.execute(
                "SELECT last_pr_number FROM wb_pr_integration",
            ).fetchone()[0]
            writer.execute("INSERT INTO probe(id) VALUES(2)")
            writer.commit()
        finally:
            writer.close()
        return {
            "status": "up-to-date",
            "head_sha": binding["head_sha"],
        }

    def run():
        try:
            result["value"] = pr_integration.record_merge(
                conn,
                {
                    "id": "session-7",
                    "repo_root": str(root),
                    "base_branch": "main",
                    "base_remote": "upstream",
                    "pr_number": 7,
                },
                {"merged": True, "pr_number": 7},
            )
        except BaseException as error:
            result["error"] = error

    monkeypatch.setattr(pr_integration, "sync_target", slow_sync)
    worker = threading.Thread(target=run)
    worker.start()
    try:
        assert entered.wait(15)
        assert not conn.in_transaction
        assert _external_write(tmp_path / "flow.sqlite3") < 1.0
    finally:
        release.set()
        worker.join(15)
    assert not worker.is_alive()
    assert "error" not in result, result.get("error")
    assert observed["last_pr"] == 7
    assert result["value"]["sync_ok"] is True
    assert not conn.in_transaction


def test_record_merge_sync_failure_keeps_record_and_no_transaction(
    tmp_path, monkeypatch,
):
    root, _remote, conn = _fixture(tmp_path, monkeypatch)
    pr_integration.ensure_worktree(
        conn, root, "main", remote="upstream",
    )
    conn.execute("INSERT INTO probe(id) VALUES(3)")
    assert conn.in_transaction

    def failing_sync(_conn, *_args, **_kwargs):
        assert not _conn.in_transaction
        raise RuntimeError("模拟同步目标分支失败")

    monkeypatch.setattr(pr_integration, "sync_target", failing_sync)
    result = pr_integration.record_merge(
        conn,
        {
            "id": "session-8",
            "repo_root": str(root),
            "base_branch": "main",
            "base_remote": "upstream",
            "pr_number": 8,
        },
        {"merged": True, "pr_number": 8},
    )
    assert result["recorded"] is True
    assert result["merged"] is True
    assert result["sync_ok"] is False
    assert "模拟同步目标分支失败" in result["message"]
    assert not conn.in_transaction
    saved = conn.execute(
        "SELECT last_pr_number,last_session_id FROM wb_pr_integration",
    ).fetchone()
    assert tuple(saved) == (8, "session-8")
