import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import check_runner
import conflict_agent
import kanban
import preview_samples
from sqlite_runtime import connect as sqlite_connect


@pytest.fixture(scope="session", autouse=True)
def _leave_pytest_temps_removable(tmp_path_factory):
    yield
    if os.name == "nt":
        check_runner._make_tree_writable(tmp_path_factory.getbasetemp())


def _preview_connect(database: Path):
    return sqlite_connect(database, operation="preview fixture test", row_factory=True)


def _git_ok(repo: Path, *args: str):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def test_preview_samples_seed_current_agent_batch_once(tmp_path, monkeypatch):
    database = tmp_path / "preview.sqlite3"
    with _preview_connect(database) as conn:
        conflict_agent._init(conn)
        kanban.init(conn)
        conn.commit()

    monkeypatch.delenv("FLOWPILOT_PREVIEW", raising=False)
    assert preview_samples.seed(lambda: _preview_connect(database), database) is False

    monkeypatch.setenv("FLOWPILOT_PREVIEW", "1")
    assert preview_samples.seed(lambda: _preview_connect(database), database) is True
    assert preview_samples.seed(lambda: _preview_connect(database), database) is False

    with _preview_connect(database) as conn:
        sessions = conn.execute(
            "SELECT id,source_kind,pr_number,status FROM wb_conflict_session "
            "WHERE id=? OR batch_id=? ORDER BY batch_order",
            (
                preview_samples.BATCH_AGENT_SESSION,
                preview_samples.BATCH_AGENT_BATCH,
            ),
        ).fetchall()
        batch = conn.execute(
            "SELECT * FROM wb_conflict_batch WHERE id=?",
            (preview_samples.BATCH_AGENT_BATCH,),
        ).fetchone()
        report = json.loads(conn.execute(
            "SELECT report FROM wb_conflict_triage WHERE session_id=?",
            (preview_samples.BATCH_AGENT_SESSION,),
        ).fetchone()["report"])
        board = kanban.get_board_settings(conn)
        requirements = conn.execute(
            "SELECT title,status FROM requirement WHERE project_repo=? "
            "ORDER BY position",
            (board["repo"],),
        ).fetchall()
        messages = conn.execute(
            "SELECT COUNT(*) FROM wb_conflict_message WHERE session_id=?",
            (preview_samples.BATCH_AGENT_SESSION,),
        ).fetchone()[0]
        events = conn.execute(
            "SELECT COUNT(*) FROM wb_conflict_event WHERE session_id=?",
            (preview_samples.BATCH_AGENT_SESSION,),
        ).fetchone()[0]

    assert [(row["source_kind"], row["pr_number"]) for row in sessions] == [
        ("batch", None),
        ("github_pr", 305),
        ("github_pr", 306),
    ]
    assert sessions[0]["id"] == preview_samples.BATCH_AGENT_SESSION
    assert batch is not None
    assert batch["agent_session_id"] == preview_samples.BATCH_AGENT_SESSION
    assert batch["status"] == "waiting_acceptance"
    assert batch["verification_status"] == "agent_review"
    assert batch["publish_state"] == "pending"
    assert report["status"] == "agent_review"
    assert report["batch_mode"] is True
    assert "tests" not in report
    assert messages and events
    assert Path(board["repo"]).is_dir()
    assert (Path(board["repo"]) / ".git").exists()
    assert [row["title"] for row in requirements] == [
        item[0] for item in preview_samples.SAMPLE_REQUIREMENTS
    ]

    upstream = _git_ok(
        Path(board["repo"]), "rev-parse", "--abbrev-ref",
        "--symbolic-full-name", "main@{upstream}",
    )
    assert upstream.returncode == 0
    assert upstream.stdout.strip() == "origin/main"

    remote = Path(board["repo"]).parent / "demo-remote.git"
    assert remote.is_dir()
    check_runner._make_tree_writable(remote)
    shutil.rmtree(remote)
    preview_samples.seed(lambda: _preview_connect(database), database)
    assert _git_ok(remote, "rev-parse", "--verify", "refs/heads/main").returncode == 0
    assert _git_ok(remote, "show-ref").returncode == 0
