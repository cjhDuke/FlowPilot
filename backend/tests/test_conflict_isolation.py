import sqlite3
import subprocess
from types import SimpleNamespace

import pytest

import conflict_agent
import conflict_cli_workspace


def _git(repo, *args):
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout.strip()


@pytest.fixture
def workspace(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "conflict/batch")
    _git(repo, "config", "user.email", "flowpilot@example.test")
    _git(repo, "config", "user.name", "FlowPilot Test")
    (repo / ".gitignore").write_text(".venv/\n*.log\n", encoding="utf-8")
    (repo / "app.txt").write_text("base\n", encoding="utf-8")
    _git(repo, "add", ".gitignore", "app.txt")
    _git(repo, "commit", "-m", "base")
    (repo / ".venv").mkdir()
    (repo / ".venv" / "pyvenv.cfg").write_text("home = test\n", encoding="utf-8")

    db = sqlite3.connect(tmp_path / "conflict.sqlite3")
    db.row_factory = sqlite3.Row
    conflict_agent._init(db)
    now = conflict_agent._now()
    db.execute(
        """INSERT INTO wb_conflict_session(
               id,requirement_id,source_kind,repo_root,worktree_path,branch,created,updated
           ) VALUES(?,?,?,?,?,?,?,?)""",
        ("sid", "req-1", "batch", str(repo), str(repo), "conflict/batch", now, now),
    )
    db.commit()
    session = dict(db.execute(
        "SELECT * FROM wb_conflict_session WHERE id='sid'",
    ).fetchone())
    lease = SimpleNamespace(sid="sid", check=lambda _: None)
    try:
        yield repo, db, session, lease
    finally:
        db.close()


def _commit(clone, text):
    (clone / "app.txt").write_text(text, encoding="utf-8")
    _git(clone, "add", "app.txt")
    _git(clone, "commit", "-m", "resolve batch")


def test_agent_commit_clone_reuses_dependencies_without_remotes(workspace):
    repo, db, session, lease = workspace
    before = _git(repo, "rev-parse", "HEAD")
    with conflict_cli_workspace.isolated(db, lease, session, {}) as (clone, apply):
        assert (clone / ".venv" / "pyvenv.cfg").read_text(encoding="utf-8") == "home = test\n"
        assert _git(clone, "remote") == ""
        _commit(clone, "merged\n")
        applied = apply()

    assert applied["applied"] is True
    assert applied["head"] == _git(repo, "rev-parse", "HEAD")
    assert applied["head"] != before
    assert (repo / "app.txt").read_text(encoding="utf-8") == "merged\n"
    assert (repo / ".venv" / "pyvenv.cfg").exists()


def test_commit_delivery_rejects_uncommitted_edits(workspace):
    repo, db, session, lease = workspace
    before = _git(repo, "rev-parse", "HEAD")
    with conflict_cli_workspace.isolated(db, lease, session, {}) as (clone, apply):
        (clone / "app.txt").write_text("draft\n", encoding="utf-8")
        with pytest.raises(conflict_cli_workspace.CorrectableEdit, match="未提交"):
            apply()

    assert _git(repo, "rev-parse", "HEAD") == before
    assert (repo / "app.txt").read_text(encoding="utf-8") == "base\n"


def test_commit_delivery_rejects_remote_added_by_agent(workspace):
    _repo, db, session, lease = workspace
    with conflict_cli_workspace.isolated(db, lease, session, {}) as (clone, apply):
        _commit(clone, "merged\n")
        _git(clone, "remote", "add", "origin", "https://example.invalid/repo.git")
        with pytest.raises(RuntimeError, match="远端配置"):
            apply()


def test_commit_delivery_rejects_concurrent_target_edits(workspace):
    repo, db, session, lease = workspace
    with conflict_cli_workspace.isolated(db, lease, session, {}) as (clone, apply):
        _commit(clone, "merged\n")
        (repo / "app.txt").write_text("user edit\n", encoding="utf-8")
        with pytest.raises(RuntimeError, match="工作树发生变化"):
            apply()


def test_commit_delivery_requires_the_owned_branch(workspace):
    _repo, db, session, lease = workspace
    with conflict_cli_workspace.isolated(db, lease, session, {}) as (clone, apply):
        _commit(clone, "merged\n")
        _git(clone, "switch", "--detach")
        with pytest.raises(RuntimeError, match="分离 HEAD"):
            apply()
