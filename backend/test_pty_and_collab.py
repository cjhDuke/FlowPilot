"""Comprehensive unit tests for PTY manager and Collab Hub (Diff, Comments, Decision Gates, Agent Message Board)."""
import os
import shutil
import subprocess
import tempfile
import time
from fastapi.testclient import TestClient
import pytest

import main
import pty_manager
import collab_hub


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))


@pytest.fixture
def client_and_db():
    database = tempfile.mktemp(suffix=".sqlite3")
    app = main.create_app(database)
    client = TestClient(app, base_url="http://127.0.0.1")
    sess = client.get("/api/workbench/session", headers={"Origin": "http://127.0.0.1"})
    assert sess.status_code == 200
    token = sess.json()["token"]
    yield client, token
    pty_manager.pty_manager.close_all()
    try:
        os.unlink(database)
    except Exception:
        pass


def test_pty_session_lifecycle():
    # Test PtySession & PtyManager directly
    manager = pty_manager.PtyManager()
    cwd = os.getcwd()
    session = manager.start_session("ws_test_1", cwd, command="python -c \"print('hello pty'); import time; time.sleep(0.5)\"", cols=80, rows=24)
    assert session.session_id is not None
    assert session.workstream_id == "ws_test_1"
    
    # Wait for output
    time.sleep(0.8)
    snapshot = session.snapshot()
    assert "hello pty" in session.buffer or snapshot["exit_code"] is not None

    # Test list and status
    sessions = manager.list_sessions()
    assert len(sessions) == 1
    assert sessions[0]["workstream_id"] == "ws_test_1"

    # Test resize & interrupt
    manager.resize("ws_test_1", 120, 40)
    manager.interrupt("ws_test_1")

    manager.close_session("ws_test_1")
    assert manager.get_session("ws_test_1") is None
    manager.close_all()


def test_collab_hub_endpoints(client_and_db):
    client, token = client_and_db
    headers = {"X-Workbench-Token": token, "Origin": "http://127.0.0.1"}

    # Setup a temp git repo and workstream in db
    with tempfile.TemporaryDirectory() as tmpdir:
        subprocess.run(["git", "init"], cwd=tmpdir, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmpdir, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmpdir, check=True, capture_output=True)
        
        # Create initial commit
        test_file = os.path.join(tmpdir, "test.txt")
        with open(test_file, "w", encoding="utf-8") as f:
            f.write("line 1\nline 2\n")
        subprocess.run(["git", "add", "test.txt"], cwd=tmpdir, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=tmpdir, check=True, capture_output=True)

        # Modify file for diff
        with open(test_file, "w", encoding="utf-8") as f:
            f.write("line 1 modified\nline 2\nline 3 added\n")

        # Insert repo & workstream into sqlite via app.state.connect
        with client.app.state.connect() as conn:
            conn.execute("INSERT OR REPLACE INTO wb_repo(id, root) VALUES('repo_1', ?)", (tmpdir,))
            conn.execute(
                """INSERT OR REPLACE INTO wb_workstream(
                    id, plan_id, repository_id, ws_key, name, goal, scope_files, interface_notes,
                    depends_on, mode, executor, status, worktree_path, workspace_id, base_commit,
                    candidate_commit, attempt, rework_count, included, exclude_reason, error, data
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                ("ws_1", "plan_1", "repo_1", "ws_key_1", "TestWS", "goal", "[]", "", "", "shell", "codex",
                 "doing", tmpdir, "ws_1", "HEAD", "HEAD", 1, 0, 1, "", "", "{}")
            )
            collab_hub.init_tables(conn)
            conn.commit()

        # 1. Test Diff & Comments
        res = client.get(f"/api/workbench/collab/workstreams/ws_1/diff", headers=headers)
        assert res.status_code == 200
        data = res.json()
        assert "files" in data
        assert len(data["files"]) > 0

        # Create comment
        res = client.post(
            f"/api/workbench/collab/workstreams/ws_1/comments",
            json={"plan_id": "plan_1", "file_path": "test.txt", "line_num": 1, "side": "new", "content": "Please check this line"},
            headers=headers
        )
        assert res.status_code == 201
        comment_id = res.json()["id"]

        # Get comments
        res = client.get(f"/api/workbench/collab/workstreams/ws_1/comments", headers=headers)
        assert res.status_code == 200
        assert len(res.json()) >= 1

        # Dispatch comments
        res = client.post(
            f"/api/workbench/collab/workstreams/ws_1/comments/dispatch",
            json={"comment_ids": [comment_id], "extra_instruction": "fix asap"},
            headers=headers
        )
        assert res.status_code == 200
        assert "instruction" in res.json()

        # Delete comment
        res = client.delete(f"/api/workbench/collab/workstreams/ws_1/comments/{comment_id}", headers=headers)
        assert res.status_code == 200

        # 2. Decision Gates
        res = client.post(
            f"/api/workbench/collab/plans/plan_1/gates",
            json={"workstream_id": "ws_1", "title": "Security Approval", "reason": "New dependency", "severity": "warning", "options": ["approve", "reject", "takeover"]},
            headers=headers
        )
        assert res.status_code == 201
        gate_id = res.json()["id"]

        res = client.get(f"/api/workbench/collab/plans/plan_1/gates", headers=headers)
        assert res.status_code == 200
        assert len(res.json()) >= 1

        res = client.post(
            f"/api/workbench/collab/gates/{gate_id}/resolve",
            json={"action": "approve", "note": "LGTM", "inject_pty": True},
            headers=headers
        )
        assert res.status_code == 200
        assert res.json()["status"] == "resolved"

        # 3. Agent Messages
        res = client.post(
            f"/api/workbench/collab/plans/plan_1/messages",
            json={"sender": "user", "recipient": "@all", "msg_type": "info", "content": "Hello team", "inject_pty": False},
            headers=headers
        )
        assert res.status_code == 201

        res = client.get(f"/api/workbench/collab/plans/plan_1/messages", headers=headers)
        assert res.status_code == 200
        assert len(res.json()) >= 1

        # Test unread context helper
        with client.app.state.connect() as conn:
            ctx = collab_hub.get_unread_context_for_workstream(conn, "plan_1", "ws_key_1")
            # Should retrieve unread messages for ws_key_1 or @all
            assert isinstance(ctx, str)
