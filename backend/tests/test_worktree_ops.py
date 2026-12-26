"""Regression tests for Issue #119: safe worktree removal, process-tree timeout,
cross-entry mutex, cancellation boundaries, detached HEAD, and partial-state recovery.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

import git_tree
import process_tree
import worktree_env
import worktree_ops


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


def _link_directory(source: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(source), str(target))
    else:
        os.symlink(source, target, target_is_directory=True)


def _drop_worktree_registration(target: Path) -> None:
    gitfile = target / ".git"
    if gitfile.exists():
        line = gitfile.read_text(encoding="utf-8").strip()
        if line.startswith("gitdir:"):
            admin = Path(line.split(":", 1)[1].strip())
            if not admin.is_absolute():
                admin = (target / admin).resolve()
            shutil.rmtree(admin, ignore_errors=True)
        gitfile.unlink()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-b", "main")
    _git(r, "config", "user.name", "FlowPilot Test")
    _git(r, "config", "user.email", "test@example.com")
    (r / ".gitignore").write_text(".venv/\nnode_modules/\n", encoding="utf-8")
    (r / "README.md").write_text("hello\n", encoding="utf-8")
    _git(r, "add", ".gitignore", "README.md")
    _git(r, "commit", "-m", "init")
    (r / ".venv").mkdir()
    (r / ".venv" / "marker.txt").write_text("shared", encoding="utf-8")
    return r


def test_process_tree_run_managed_kills_child_tree_on_timeout():
    """Timeout must kill both wrapper and child processes without hanging pipes."""
    script = (
        "import subprocess, sys, time; "
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
        "print(p.pid, flush=True); "
        "time.sleep(30)"
    )
    t0 = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        process_tree.run_managed([sys.executable, "-c", script], timeout=0.6)
    elapsed = time.monotonic() - t0
    assert elapsed < 5.0
    assert getattr(caught.value, "tree_terminated", False) is True


def test_process_tree_run_managed_honors_cancel_event():
    cancel = threading.Event()
    threading.Timer(0.25, cancel.set).start()
    t0 = time.monotonic()
    with pytest.raises(process_tree.ProcessCancelledError) as caught:
        process_tree.run_managed(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            timeout=10,
            cancel_event=cancel,
        )
    assert time.monotonic() - t0 < 3.0
    assert caught.value.tree_terminated is True


def test_detached_head_worktree_can_be_deleted(repo: Path, tmp_path: Path):
    target = tmp_path / "wt-detached"
    git_tree.create_worktree(str(repo), path=str(target), mode="detached", start="HEAD")
    assert target.is_dir()

    result = git_tree.delete_worktree(str(repo), path=str(target))
    assert not target.exists()
    state = worktree_ops.inspect_worktree_state(repo, target)
    assert state["partial_state"] == "removed"
    assert state["dir_exists"] is False
    assert state["git_registered"] is False
    assert (repo / ".venv" / "marker.txt").is_file()
    assert result["path"] == str(target.resolve())


def test_active_worktree_data_link_is_removed_without_touching_repo(repo: Path, tmp_path: Path):
    data = repo / "data"
    data.mkdir()
    (data / "keep.txt").write_text("important", encoding="utf-8")
    target = tmp_path / "wt-data-link"
    git_tree.create_worktree(str(repo), path=str(target), branch="feat/data-link", create=True, start="HEAD")
    _link_directory(data, target / "data")

    git_tree.delete_worktree(str(repo), path=str(target))

    state = worktree_ops.inspect_worktree_state(repo, target)
    assert not target.exists()
    assert state["git_registered"] is False
    assert (data / "keep.txt").read_text(encoding="utf-8") == "important"


def test_dir_only_data_link_is_recovered_safely(repo: Path, tmp_path: Path):
    data = repo / "data"
    data.mkdir()
    (data / "keep.txt").write_text("important", encoding="utf-8")
    orphan = tmp_path / "wt-orphan-data-link"
    orphan.mkdir()
    _link_directory(data, orphan / "data")

    result = git_tree.delete_worktree(str(repo), path=str(orphan))

    assert result.get("recovered") is True
    assert not orphan.exists()
    assert (data / "keep.txt").read_text(encoding="utf-8") == "important"


def test_locked_worktree_remains_protected_even_with_force(repo: Path, tmp_path: Path):
    target = tmp_path / "wt-locked"
    git_tree.create_worktree(str(repo), path=str(target), branch="feat/locked", create=True, start="HEAD")
    _git(repo, "worktree", "lock", str(target))
    try:
        with pytest.raises(git_tree.GitError) as caught:
            git_tree.delete_worktree(str(repo), path=str(target), force=True)
        assert "锁定" in str(caught.value)
        assert target.is_dir()
    finally:
        _git(repo, "worktree", "unlock", str(target))


def test_cross_entry_mutex_blocks_concurrent_operations(repo: Path, tmp_path: Path, monkeypatch):
    target = tmp_path / "wt-mutex"
    git_tree.create_worktree(str(repo), path=str(target), branch="feat/mutex", create=True, start="HEAD")

    entered = threading.Event()
    release = threading.Event()
    orig_inspect = worktree_env.inspect_removal

    def slow_inspect(path, **kwargs):
        entered.set()
        release.wait(timeout=5)
        return orig_inspect(path, **kwargs)

    monkeypatch.setattr(worktree_env, "inspect_removal", slow_inspect)

    job = worktree_ops.start_worktree_delete_job(
        entry="git_tree",
        repo=str(repo),
        worktree_path=str(target),
        branch="feat/mutex",
    )
    assert entered.wait(timeout=5)

    with pytest.raises(worktree_ops.WorktreeBusyError) as caught:
        worktree_ops.start_worktree_delete_job(
            entry="main_agent",
            repo=str(repo),
            worktree_path=str(target),
            branch="feat/mutex",
        )
    assert "工作树管理" in str(caught.value)
    assert caught.value.active_job["job_id"] == job["job_id"]

    release.set()
    for _ in range(100):
        cur = worktree_ops.get_worktree_job(job["job_id"])
        if cur and cur["status"] != "running":
            break
        time.sleep(0.05)
    final = worktree_ops.get_worktree_job(job["job_id"])
    assert final and final["status"] == "succeeded"


def test_cancel_before_physical_delete_preserves_directory(repo: Path, tmp_path: Path, monkeypatch):
    target = tmp_path / "wt-cancel"
    git_tree.create_worktree(str(repo), path=str(target), branch="feat/cancel", create=True, start="HEAD")

    entered = threading.Event()

    def slow_inspect(path, *, timeout=30, cancel_event=None):
        entered.set()
        while cancel_event is not None and not cancel_event.is_set():
            time.sleep(0.02)
        raise process_tree.ProcessCancelledError(["git", "status"], tree_terminated=True)

    monkeypatch.setattr(worktree_env, "inspect_removal", slow_inspect)

    job = worktree_ops.start_worktree_delete_job(
        entry="main_agent",
        repo=str(repo),
        worktree_path=str(target),
        branch="feat/cancel",
    )
    assert entered.wait(timeout=5)
    cancelled = worktree_ops.cancel_worktree_job(job["job_id"])
    assert cancelled["status"] == "cancelled"
    assert cancelled["tree_terminated"] is True
    assert target.is_dir()
    assert worktree_ops.inspect_worktree_state(repo, target)["partial_state"] == "active"


def test_partial_deletion_dir_only_and_git_only_recovery(repo: Path, tmp_path: Path):
    # Case 1: dir_only (Git registration gone, orphaned dir with shared .venv link remains)
    orphan = tmp_path / "wt-orphan"
    orphan.mkdir()
    worktree_env.link_shared_env(repo, orphan)
    state1 = worktree_ops.inspect_worktree_state(repo, orphan)
    assert state1["partial_state"] == "dir_only"

    res1 = git_tree.delete_worktree(str(repo), path=str(orphan))
    assert res1.get("recovered") is True
    assert not orphan.exists()
    assert (repo / ".venv" / "marker.txt").is_file()

    # Case 2: git_only (dir removed externally, Git worktree entry remains)
    ghost = tmp_path / "wt-ghost"
    git_tree.create_worktree(str(repo), path=str(ghost), branch="feat/ghost", create=True, start="HEAD")
    worktree_env.unlink_shared_env(ghost)
    worktree_ops._remove_dir_safely(ghost)
    state2 = worktree_ops.inspect_worktree_state(repo, ghost)
    assert state2["partial_state"] == "git_only"

    res2 = git_tree.delete_worktree(str(repo), path=str(ghost))
    assert res2.get("recovered") is True
    assert worktree_ops.inspect_worktree_state(repo, ghost)["partial_state"] == "removed"


def test_remove_dir_safely_retries_after_acl_repair(tmp_path: Path, monkeypatch):
    target = tmp_path / "wt-acl"
    (target / ".pytest_cache").mkdir(parents=True)
    (target / ".pytest_cache" / "README.md").write_text("cache", encoding="utf-8")

    real_rmtree = worktree_ops.shutil.rmtree
    calls = {"count": 0}

    def flaky_rmtree(path, *args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise PermissionError("拒绝访问")
        return real_rmtree(path, *args, **kwargs)

    repaired: list[Path] = []
    monkeypatch.setattr(worktree_ops.shutil, "rmtree", flaky_rmtree)
    monkeypatch.setattr(
        worktree_env,
        "repair_windows_access",
        lambda path, worktree=None: repaired.append(path) or True,
    )

    worktree_ops._remove_dir_safely(target)

    assert repaired == [target]
    assert calls["count"] == 2
    assert not target.exists()


def test_git_remove_leaving_orphan_dir_is_cleaned(repo: Path, tmp_path: Path, monkeypatch):
    target = tmp_path / "wt-leftover"
    git_tree.create_worktree(
        str(repo), path=str(target), branch="feat/leftover", create=True, start="HEAD",
    )
    original_run = git_tree._run

    def fake_run(base, args, **kwargs):
        if list(args)[:2] == ["worktree", "remove"]:
            gitfile = target / ".git"
            if gitfile.exists():
                line = gitfile.read_text(encoding="utf-8").strip()
                if line.startswith("gitdir:"):
                    admin = Path(line.split(":", 1)[1].strip())
                    if not admin.is_absolute():
                        admin = (target / admin).resolve()
                    shutil.rmtree(admin, ignore_errors=True)
                gitfile.unlink()
            return subprocess.CompletedProcess(list(args), 0, b"", b"")
        return original_run(base, args, **kwargs)

    monkeypatch.setattr(git_tree, "_run", fake_run)

    result = git_tree.delete_worktree(str(repo), path=str(target), force=True)

    assert result["path"] == str(target.resolve())
    assert not target.exists()
    assert worktree_ops.inspect_worktree_state(repo, target)["partial_state"] == "removed"


def test_git_remove_directory_not_empty_after_registration_removed_recovers(
    repo: Path, tmp_path: Path, monkeypatch,
):
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "keep.txt").write_text("node modules", encoding="utf-8")
    target = tmp_path / "wt-dir-not-empty"
    branch = "feat/dir-not-empty"
    git_tree.create_worktree(
        str(repo), path=str(target), branch=branch, create=True, start="HEAD",
    )
    (target / "local.txt").write_text("uncommitted", encoding="utf-8")
    (target / "committed.txt").write_text("keep commit", encoding="utf-8")
    _git(target, "add", "committed.txt")
    _git(target, "commit", "-m", "worktree commit")
    commit = _git(repo, "rev-parse", branch)
    _git(repo, "update-ref", "refs/remotes/origin/keep", commit)

    original_run = git_tree._run
    prune_calls = []

    def fake_run(base, args, **kwargs):
        if list(args)[:2] == ["worktree", "remove"]:
            _drop_worktree_registration(target)
            return subprocess.CompletedProcess(
                list(args), 1, b"",
                b"fatal: failed to delete worktree: Directory not empty",
            )
        if list(args)[:2] == ["worktree", "prune"]:
            prune_calls.append(list(args))
        return original_run(base, args, **kwargs)

    monkeypatch.setattr(git_tree, "_run", fake_run)

    result = git_tree.delete_worktree(str(repo), path=str(target), force=True)

    assert result["path"] == str(target.resolve())
    assert result["branch"] == branch
    assert not target.exists()
    assert worktree_ops.inspect_worktree_state(repo, target)["partial_state"] == "removed"
    assert prune_calls == []
    assert (repo / ".venv" / "marker.txt").read_text(encoding="utf-8") == "shared"
    assert (repo / "node_modules" / "keep.txt").read_text(encoding="utf-8") == "node modules"
    assert _git(repo, "rev-parse", f"refs/heads/{branch}") == commit
    assert _git(repo, "rev-parse", "refs/remotes/origin/keep") == commit


def test_remove_dir_safely_retries_transient_directory_not_empty(
    tmp_path: Path, monkeypatch,
):
    target = tmp_path / "wt-transient"
    (target / "nested").mkdir(parents=True)
    (target / "nested" / "file.txt").write_text("busy", encoding="utf-8")
    real_rmtree = worktree_ops.shutil.rmtree
    calls = {"count": 0}

    def flaky_rmtree(path, *args, **kwargs):
        calls["count"] += 1
        if calls["count"] < 3:
            raise PermissionError("[WinError 145] Directory not empty")
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(worktree_ops.shutil, "rmtree", flaky_rmtree)
    monkeypatch.setattr(worktree_ops.time, "sleep", lambda _seconds: None)

    worktree_ops._remove_dir_safely(target)

    assert calls["count"] == 3
    assert not target.exists()


def test_persistent_residual_directory_occupation_fails_after_limited_retries(
    repo: Path, tmp_path: Path, monkeypatch,
):
    target = tmp_path / "wt-busy"
    branch = "feat/busy"
    git_tree.create_worktree(
        str(repo), path=str(target), branch=branch, create=True, start="HEAD",
    )
    (target / "locked.txt").write_text("keep", encoding="utf-8")
    original_run = git_tree._run

    def fake_run(base, args, **kwargs):
        if list(args)[:2] == ["worktree", "remove"]:
            _drop_worktree_registration(target)
            return subprocess.CompletedProcess(
                list(args), 1, b"",
                b"fatal: failed to delete worktree: Directory not empty",
            )
        return original_run(base, args, **kwargs)

    calls = {"count": 0}
    real_rmtree = worktree_ops.shutil.rmtree

    def always_busy(path, *args, **kwargs):
        if kwargs.get("ignore_errors"):
            return real_rmtree(path, *args, **kwargs)
        calls["count"] += 1
        raise PermissionError("[WinError 32] file is in use")

    monkeypatch.setattr(git_tree, "_run", fake_run)
    monkeypatch.setattr(worktree_ops.shutil, "rmtree", always_busy)
    monkeypatch.setattr(worktree_env, "repair_windows_access", lambda *args, **kwargs: False)
    monkeypatch.setattr(worktree_ops.time, "sleep", lambda _seconds: None)

    with pytest.raises(git_tree.GitError) as caught:
        git_tree.delete_worktree(str(repo), path=str(target), force=True)

    assert "清理残留目录失败" in str(caught.value)
    assert calls["count"] == worktree_ops.REMOVAL_RETRY_ATTEMPTS
    assert target.is_dir()
    assert worktree_ops.inspect_worktree_state(repo, target)["partial_state"] == "dir_only"
    assert _git(repo, "rev-parse", f"refs/heads/{branch}")
    assert (repo / ".venv" / "marker.txt").read_text(encoding="utf-8") == "shared"


def test_inspect_worktree_state_avoids_dirty_status_scans(
    repo: Path, tmp_path: Path, monkeypatch,
):
    target = tmp_path / "wt-fast-state"
    git_tree.create_worktree(
        str(repo), path=str(target), branch="feat/fast-state", create=True, start="HEAD",
    )

    def fail_status(*args, **kwargs):
        raise AssertionError("工作树清理不应扫描所有工作树的 dirty 状态")

    monkeypatch.setattr(git_tree, "_status", fail_status)

    state = worktree_ops.inspect_worktree_state(repo, target)
    assert state["partial_state"] == "active"
    git_tree.delete_worktree(str(repo), path=str(target), force=False)
    assert not target.exists()


def test_db_writes_not_blocked_during_worktree_check(repo: Path, tmp_path: Path, monkeypatch):
    """Ensure SQLite database accepts concurrent writes while worktree check runs."""
    db_file = tmp_path / "test.sqlite3"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE probe (id INTEGER PRIMARY KEY, val TEXT)")
    conn.commit()
    conn.close()

    target = tmp_path / "wt-db"
    git_tree.create_worktree(str(repo), path=str(target), branch="feat/db", create=True, start="HEAD")

    entered = threading.Event()
    release = threading.Event()
    orig_inspect = worktree_env.inspect_removal

    def slow_inspect(path, **kwargs):
        entered.set()
        release.wait(timeout=5)
        return orig_inspect(path, **kwargs)

    monkeypatch.setattr(worktree_env, "inspect_removal", slow_inspect)

    job = worktree_ops.start_worktree_delete_job(
        entry="main_agent",
        repo=str(repo),
        worktree_path=str(target),
        branch="feat/db",
    )
    assert entered.wait(timeout=5)

    # Concurrent write must succeed immediately with short timeout
    c2 = sqlite3.connect(db_file, timeout=0.5)
    c2.execute("BEGIN IMMEDIATE")
    c2.execute("INSERT INTO probe(val) VALUES ('ok')")
    c2.commit()
    c2.close()

    release.set()
    for _ in range(100):
        cur = worktree_ops.get_worktree_job(job["job_id"])
        if cur and cur["status"] != "running":
            break
        time.sleep(0.05)
    assert worktree_ops.get_worktree_job(job["job_id"])["status"] == "succeeded"
