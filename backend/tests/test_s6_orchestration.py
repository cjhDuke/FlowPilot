"""Tests for S6 parallel orchestration features."""
from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path
from fastapi.testclient import TestClient

import pytest

import repositories
import parallel
import parallel_planner
import cli_agents


@pytest.fixture
def temp_repo_and_db(tmp_path):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    (repo_dir / "main.py").write_text("print('hello')", encoding="utf-8")
    (repo_dir / "backend").mkdir()
    (repo_dir / "backend" / "app.py").write_text("app = 1", encoding="utf-8")

    # init git repo
    repositories._git(repo_dir, "init")
    repositories._git(repo_dir, "config", "user.name", "Test")
    repositories._git(repo_dir, "config", "user.email", "test@test.com")
    repositories._git(repo_dir, "add", ".")
    repositories._git(repo_dir, "commit", "-m", "initial commit")

    db_path = tmp_path / "workbench.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS wb_repo (id TEXT PRIMARY KEY, name TEXT, root TEXT, created TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS requirement (id TEXT PRIMARY KEY, status TEXT, updated TEXT, title TEXT, detail TEXT, branch TEXT, worktree TEXT, project_repo TEXT)")
        conn.commit()
    parallel.init_tables(str(db_path))

    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "INSERT INTO wb_repo (id, name, root, created) VALUES (?, ?, ?, ?)",
            ("repo-1", "TestRepo", str(repo_dir), "2026-01-01T00:00:00Z"),
        )
        conn.execute(
            "INSERT INTO requirement (id, status, updated, title, detail, branch, worktree, project_repo) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("req-1", "todo", "2026-01-01T00:00:00Z", "Test Requirement", "", "", "", ""),
        )
        conn.commit()

    return repo_dir, str(db_path), "repo-1"


def test_requirement_pool_lifecycle_sync(temp_repo_and_db):
    repo_dir, db_path, repo_id = temp_repo_and_db

    # Insert a requirement with branch='feat/req-pool-sync', status='backlog'
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO requirement (id, status, updated, title, detail, branch, worktree, project_repo) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("req-pool-1", "backlog", "2026-01-01T00:00:00Z", "Pool Sync Title", "Pool Acceptance Detail", "feat/req-pool-sync", "", "repo-1"),
        )
        conn.commit()

    from fastapi import FastAPI, APIRouter
    app = FastAPI()
    router = APIRouter()
    from contextlib import contextmanager

    @contextmanager
    def mock_connect():
        c = sqlite3.connect(db_path)
        try:
            yield c
        finally:
            c.close()

    class MockScheduler:
        def enqueue(self, *args, **kwargs):
            pass

    parallel.register(router, mock_connect, db_path, MockScheduler(), "token")
    app.include_router(router)
    client = TestClient(app)

    # Dispatch without target_branch, expecting it to be picked up from requirement table
    r = client.post("/orchestrate/dispatch", json={
        "repository_id": repo_id,
        "goal": "Test requirement pool sync lifecycle",
        "requirement_id": "req-pool-1",
        "planner_tool": "offline",
        "default_executor": "offline",
    })
    assert r.status_code == 200, r.text
    data = r.json()
    assert "plan_id" in data
    plan_id = data["plan_id"]
    plan = data["plan"]
    assert plan["target_branch"] == "feat/req-pool-sync"
    assert plan["data"].get("requirement_title") == "Pool Sync Title"

    # Verify requirement status is now 'doing'
    with sqlite3.connect(db_path) as conn:
        row = conn.execute("SELECT status FROM requirement WHERE id='req-pool-1'").fetchone()
        assert row[0] == "doing"

    # Set all workstreams for this plan to 'completed'
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE wb_workstream SET status='completed' WHERE plan_id=?", (plan_id,))
        conn.commit()

    # Call verify
    rv = client.post(f"/parallel/plans/{plan_id}/verify")
    assert rv.status_code == 200, rv.text
    v_data = rv.json()
    assert v_data["passed"] is True

    # Verify requirement status is now automatically 'review'
    with sqlite3.connect(db_path) as conn:
        row = conn.execute("SELECT status FROM requirement WHERE id='req-pool-1'").fetchone()
        assert row[0] == "review"

    # Call confirm
    rc = client.post(f"/parallel/plans/{plan_id}/confirm", json={"confirmed": True, "note": "All good"})
    assert rc.status_code == 200, rc.text

    # Verify requirement status is now 'done'
    with sqlite3.connect(db_path) as conn:
        row = conn.execute("SELECT status FROM requirement WHERE id='req-pool-1'").fetchone()
        assert row[0] == "done"


def test_truncate_brief_limits_to_15_characters():
    assert parallel_planner.truncate_brief("  \n任务介绍\n  ") == "任务介绍"
    assert parallel_planner.truncate_brief("abcdefghijklmnop") == "abcdefghijklmn…"


def test_orchestration_and_cli_agents(temp_repo_and_db):
    repo_dir, db_path, repo_id = temp_repo_and_db

    from fastapi import FastAPI, APIRouter
    app = FastAPI()
    router = APIRouter()
    from contextlib import contextmanager

    @contextmanager
    def mock_connect():
        c = sqlite3.connect(db_path)
        try:
            yield c
        finally:
            c.close()

    class MockScheduler:
        def enqueue(self, *args, **kwargs):
            pass

    parallel.register(router, mock_connect, db_path, MockScheduler(), "token")
    app.include_router(router)
    client = TestClient(app)

    # 1. GET /cli-agents/profiles
    r1 = client.get("/cli-agents/profiles")
    assert r1.status_code == 200
    assert "profiles" in r1.json()

    # 2. PUT /cli-agents/{agent_id}/profile
    r2 = client.put("/cli-agents/codex/profile", json={
        "enabled": True,
        "strengths": {"coding": 5},
        "preferred_roles": ["backend"],
        "model_override": "gpt-4o",
        "cost_tier": "low",
        "notes": "test note",
    })
    assert r2.status_code == 200
    assert r2.json()["profile"]["agent_id"] == "codex"

    # 3. POST /cli-agents/{agent_id}/test
    r3 = client.post("/cli-agents/codex/test")
    assert r3.status_code == 200

    # 4. POST /orchestrate/dispatch
    r4 = client.post("/orchestrate/dispatch", json={
        "repository_id": repo_id,
        "goal": "Build orchestration engine",
        "acceptance": "All endpoints operational",
        "requirement_id": "req-1",
        "planner_tool": "offline",
        "default_executor": "offline",
        "auto_route": True,
        "auto_rework": True,
        "planner_provider": "local",
        "planner_model": "planner-model-x",
        "verify_executor": "codex",
        "verify_model": "verify-model-y",
        "verify_prompt": "请检查实现并输出 JSON。",
    })
    assert r4.status_code == 200
    d_data = r4.json()
    assert "plan_id" in d_data
    plan_id = d_data["plan_id"]
    assert d_data["plan"]["data"]["planner_provider"] == "local"
    assert d_data["plan"]["data"]["planner_model"] == "planner-model-x"
    assert d_data["plan"]["data"]["verify_executor"] == "codex"
    assert d_data["plan"]["data"]["verify_model"] == "verify-model-y"
    assert d_data["plan"]["data"]["verify_prompt"] == "请检查实现并输出 JSON。"

    # 5. POST /parallel/plans/{plan_id}/launch
    r5 = client.post(f"/parallel/plans/{plan_id}/launch")
    assert r5.status_code == 200
    assert r5.json()["status"] == "running"

    # Get workstreams
    with sqlite3.connect(db_path) as conn:
        ws_list = parallel._load_workstreams(conn, plan_id)
        assert len(ws_list) > 0
        ws_id = ws_list[0]["id"]
    assert all(len(w["brief"]) <= 15 for w in ws_list)

    # Workstream model and brief survive update and load.
    current = client.get(f"/parallel/plans/{plan_id}").json()["workstreams"]
    updated = [{"key": w["ws_key"], "name": w["name"], "goal": w["goal"], "scope_files": w["scope_files"], "depends_on": w["depends_on"], "executor": w["executor"], "model": "work-model", "brief": "这是一个超过十五个字符的工作流介绍"} for w in current]
    assert client.put(f"/parallel/plans/{plan_id}", json={"workstreams": updated}).status_code == 200
    with sqlite3.connect(db_path) as conn:
        saved = parallel._load_workstreams(conn, plan_id)
    assert all(w["model"] == "work-model" and len(w["brief"]) <= 15 for w in saved)

    # 6. GET /parallel/plans/{plan_id}/workstreams/{ws_id}/logs
    r6 = client.get(f"/parallel/plans/{plan_id}/workstreams/{ws_id}/logs?since=0")
    assert r6.status_code == 200
    assert "logs" in r6.json()

    # 7. POST /parallel/plans/{plan_id}/verify (Success & Failure with auto_rework)
    monkeypatch = pytest.MonkeyPatch()
    calls = []
    def fake_verifier(executor, prompt, cwd, **kwargs):
        calls.append((executor, kwargs.get("model"), kwargs.get("mode")))
        return {"stdout": '{"passed": true, "summary": "CLI 验收通过", "issues": []}'}
    monkeypatch.setattr(cli_agents, "execute_cli_agent", fake_verifier)
    monkeypatch.setattr(cli_agents, "list_agents", lambda *a, **k: [{"id": "codex", "installed": True}])
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE wb_workstream SET status='completed' WHERE plan_id=?", (plan_id,))
        conn.commit()
    r7 = client.post(f"/parallel/plans/{plan_id}/verify")
    assert r7.status_code == 200
    assert calls and calls[0] == ("codex", "verify-model-y", "readonly")
    assert r7.json()["verification"]["verifier_mode"] == "cli"
    monkeypatch.undo()

    # 8. POST /parallel/plans/{plan_id}/rework
    r8 = client.post(f"/parallel/plans/{plan_id}/rework", json={
        "workstream_keys": [],
        "feedback": "Please fix issues",
    })
    assert r8.status_code == 200
    assert r8.json()["status"] == "reworking"

    # 9. POST /parallel/plans/{plan_id}/confirm
    r9 = client.post(f"/parallel/plans/{plan_id}/confirm", json={
        "confirmed": True,
        "note": "Accepted",
    })
    assert r9.status_code == 200
    assert r9.json()["status"] == "accepted"

    # Verify requirement status updated to done in DB
    with sqlite3.connect(db_path) as conn:
        req_row = conn.execute("SELECT status FROM requirement WHERE id='req-1'").fetchone()
        assert req_row[0] == "done"

    # 10. POST /parallel/plans/{plan_id}/iterate
    r10 = client.post(f"/parallel/plans/{plan_id}/iterate", json={
        "feedback": "Add bonus feature",
    })
    assert r10.status_code == 200
    assert r10.json()["plan"]["status"] == "planned"
