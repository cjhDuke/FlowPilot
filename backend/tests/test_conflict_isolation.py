import sqlite3
import subprocess
from types import SimpleNamespace

import conflict_agent
import conflict_cli_workspace


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def test_agent_clone_reuses_dependencies_without_copying_the_target(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "conflict/pr-1")
    _git(repo, "config", "user.email", "flowpilot@example.test")
    _git(repo, "config", "user.name", "FlowPilot Test")
    (repo / ".gitignore").write_text(".venv/\nnode_modules/\n", encoding="utf-8")
    (repo / "app.txt").write_text("base\n", encoding="utf-8")
    _git(repo, "add", ".gitignore", "app.txt")
    _git(repo, "commit", "-m", "base")
    (repo / ".venv").mkdir()
    (repo / ".venv" / "pyvenv.cfg").write_text("home = test\n", encoding="utf-8")

    db = sqlite3.connect(tmp_path / "conflict.sqlite3")
    db.row_factory = sqlite3.Row
    conflict_agent._init(db)
    db.execute(
        "INSERT INTO wb_conflict_session("
        "id,requirement_id,repo_root,worktree_path,branch,created,updated"
        ") VALUES(?,?,?,?,?,?,?)",
        (
            "sid", "req-1", str(repo), str(repo), "conflict/pr-1",
            "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z",
        ),
    )
    db.commit()
    session = dict(db.execute(
        "SELECT * FROM wb_conflict_session WHERE id='sid'",
    ).fetchone())
    lease = SimpleNamespace(sid="sid", version=1, check=lambda _: None)

    with conflict_cli_workspace.isolated(db, lease, session, {}) as (clone, _):
        assert (clone / ".venv" / "pyvenv.cfg").read_text(encoding="utf-8") == "home = test\n"
        clone_path = clone

    assert not clone_path.exists()
    assert (repo / ".venv" / "pyvenv.cfg").exists()
    db.close()
