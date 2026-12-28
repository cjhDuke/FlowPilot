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


def test_preview_samples_are_opt_in_and_idempotent(tmp_path, monkeypatch):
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
            "SELECT id,pr_number,context_mode,last_error FROM wb_conflict_session "
            "WHERE batch_id=? ORDER BY batch_order",
            (preview_samples.SAMPLE_BATCH,),
        ).fetchall()
        board = kanban.get_board_settings(conn)
        triage = conn.execute(
            "SELECT report FROM wb_conflict_triage WHERE session_id=?",
            ("preview-conflict-280",),
        ).fetchone()
        requirements = conn.execute(
            "SELECT title,status FROM requirement WHERE project_repo=? "
            "ORDER BY position",
            (board["repo"],),
        ).fetchall()
        priority_batch = conn.execute(
            "SELECT * FROM wb_conflict_batch WHERE id=?",
            (preview_samples.PRIORITY_BATCH,),
        ).fetchone()
        priority_sessions = conn.execute(
            "SELECT id,pr_number,status,batch_order,batch_priority "
            "FROM wb_conflict_session WHERE batch_id=? ORDER BY batch_order",
            (preview_samples.PRIORITY_BATCH,),
        ).fetchall()

    assert [row["pr_number"] for row in sessions] == [274, 280, 282]
    assert priority_batch["status"] == "paused"
    assert priority_batch["current_session_id"] == "preview-conflict-301"
    assert [row["pr_number"] for row in priority_sessions] == [301, 302, 303, 304]
    assert [row["batch_order"] for row in priority_sessions] == [1, 2, 3, 4]
    assert all(row["status"] == "ready" and row["batch_priority"] == 0 for row in priority_sessions)
    assert Path(board["repo"]).is_dir()
    assert (Path(board["repo"]) / ".git").exists()
    assert [row["title"] for row in requirements] == [
        item[0] for item in preview_samples.SAMPLE_REQUIREMENTS
    ]
    assert all(row["status"] == "backlog" for row in requirements)
    upstream = subprocess.run(
        ["git", "-C", board["repo"], "rev-parse", "--abbrev-ref",
         "--symbolic-full-name", "main@{upstream}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert upstream.returncode == 0
    assert upstream.stdout.strip() == "origin/main"

    remote = Path(board["repo"]).parent / "demo-remote.git"
    assert remote.is_dir()
    check_runner._make_tree_writable(remote)
    shutil.rmtree(remote)
    preview_samples.seed(lambda: _preview_connect(database), database)
    remote_main = subprocess.run(
        ["git", "-C", str(remote), "rev-parse", "--verify", "refs/heads/main"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    local_main = subprocess.run(
        ["git", "-C", board["repo"], "rev-parse", "refs/heads/main"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert remote_main.returncode == 0
    assert remote_main.stdout.strip() == local_main.stdout.strip()
    assert "阻断提交" in triage["report"]
    assert sessions[1]["context_mode"] == "manual_resume"
    assert "隔离副本暂存失败" in sessions[2]["last_error"]
    assert "frontend/ui-smoke.cjs" in sessions[2]["last_error"]
    report = json.loads(triage["report"])
    assert report["planned"] == len(report["tests"])
    assert report["recovery"]["blocking"] == [report["tests"][0]["file"]]
