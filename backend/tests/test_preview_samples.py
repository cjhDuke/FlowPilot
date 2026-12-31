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
        resume_sessions = conn.execute(
            "SELECT id,pr_number,status,last_error,worktree_path FROM wb_conflict_session "
            "WHERE batch_id=? ORDER BY batch_order",
            (preview_samples.SAMPLE_RESUME_BATCH,),
        ).fetchall()
        abnormal = json.loads(conn.execute(
            "SELECT report FROM wb_conflict_triage WHERE session_id=?",
            ("preview-conflict-283",),
        ).fetchone()["report"])
        interrupted = json.loads(conn.execute(
            "SELECT report FROM wb_conflict_triage WHERE session_id=?",
            ("preview-conflict-284",),
        ).fetchone()["report"])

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

    assert [row["pr_number"] for row in resume_sessions] == [283, 284]
    assert all(row["status"] == "failed" for row in resume_sessions)
    assert all(Path(row["worktree_path"]).is_dir() for row in resume_sessions)
    assert "退出码 -1" in resume_sessions[0]["last_error"]
    assert "已保存断点" in resume_sessions[1]["last_error"]
    abnormal_test = abnormal["tests"][0]
    assert abnormal["status"] == "manual"
    assert abnormal_test["abnormal_exit"] is True
    assert abnormal_test["exit_code"] == -1
    assert abnormal_test["baseline"] == "not_run"
    assert abnormal_test["completed_cases"] == 251
    assert "已保留 251 个已通过用例" in abnormal_test["reason"]
    interrupted_test = interrupted["tests"][0]
    assert interrupted["status"] == "manual"
    assert interrupted_test["interrupted"] is True
    assert interrupted_test["blocked_kind"] == "interrupted"
    assert interrupted_test["baseline"] == "not_run"
    assert "已保存断点" in interrupted_test["reason"]
    with _preview_connect(database) as conn:
        conn.execute(
            "DELETE FROM preview_sample_state WHERE name=?",
            (preview_samples.RESUME_MARKER,),
        )
        conn.commit()
    assert preview_samples.seed(lambda: _preview_connect(database), database) is True
    assert preview_samples.seed(lambda: _preview_connect(database), database) is False
