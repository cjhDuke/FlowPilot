"""Unit tests for S6 core modules (parallel_git and parallel_planner)."""
from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from pathlib import Path

import pytest

import parallel_git
import parallel_planner
import repositories


@pytest.fixture
def sample_repo():
    """Create a temporary git repository for testing."""
    tmp_dir = tempfile.mkdtemp(prefix="flowpilot_s6_test_")
    repo_path = Path(tmp_dir).resolve()

    repositories._git(repo_path, "init")
    repositories._git(repo_path, "config", "user.name", "Test User")
    repositories._git(repo_path, "config", "user.email", "test@local")

    (repo_path / "backend").mkdir(exist_ok=True)
    (repo_path / "backend" / "app.py").write_text("# app.py\nprint('hello')\n", encoding="utf-8")
    (repo_path / "backend" / "scheduler.py").write_text("# scheduler.py\n", encoding="utf-8")

    repositories._git(repo_path, "add", ".")
    repositories._git(repo_path, "commit", "-m", "Initial commit")

    base_commit = repositories._git(repo_path, "rev-parse", "HEAD").decode("ascii").strip()

    yield str(repo_path), base_commit

    shutil.rmtree(tmp_dir, ignore_errors=True)


def test_parallel_git_workstreams_and_scope(sample_repo):
    repo_root, base_commit = sample_repo

    scopes = parallel_git.validate_scope_paths(["backend/app.py", "backend/tests/"])
    assert "backend/app.py" in scopes
    assert "backend/tests/" in scopes

    check = parallel_git.check_changed_files_in_scope(["backend/app.py", "backend/other.py"], ["backend/app.py", "backend/tests/"])
    assert check["ok"] is False
    assert "backend/other.py" in check["out_of_scope"]

    ws1_id = str(uuid.uuid4())
    ws1 = parallel_git.create_workstream_workspace(repo_root, base_commit, ws1_id)
    assert Path(ws1["workspace"]).is_dir()

    app_path = Path(ws1["workspace"]) / "backend" / "app.py"
    app_path.write_text("# app.py modified\nprint('ws1')\n", encoding="utf-8")

    commit_res = parallel_git.commit_workstream_changes(
        repo_root, ws1["workspace"], base_commit, ["backend/app.py"], "feat: update app.py in ws1"
    )
    assert commit_res["candidate"]

    ws2_id = str(uuid.uuid4())
    ws2 = parallel_git.create_workstream_workspace(repo_root, base_commit, ws2_id)
    sched_path = Path(ws2["workspace"]) / "backend" / "scheduler.py"
    sched_path.write_text("# scheduler modified\n", encoding="utf-8")

    with pytest.raises(ValueError, match="改动超出获批文件范围"):
        parallel_git.commit_workstream_changes(
            repo_root, ws2["workspace"], base_commit, ["backend/app.py"], "feat: illegal change"
        )

    parallel_git.cleanup_workspace(repo_root, ws2["workspace"], base_commit, ws2_id)
    parallel_git.cleanup_workspace(repo_root, ws1["workspace"], base_commit, ws1_id)


def test_integration_non_conflicting_and_conflicting(sample_repo):
    repo_root, base_commit = sample_repo

    ws1_id = str(uuid.uuid4())
    ws1 = parallel_git.create_workstream_workspace(repo_root, base_commit, ws1_id)
    (Path(ws1["workspace"]) / "backend" / "app.py").write_text("print('change 1')\n", encoding="utf-8")
    res1 = parallel_git.commit_workstream_changes(repo_root, ws1["workspace"], base_commit, [], "commit 1")
    cand1 = res1["candidate"]
    parallel_git.cleanup_workspace(repo_root, ws1["workspace"], base_commit, ws1_id)

    ws2_id = str(uuid.uuid4())
    ws2 = parallel_git.create_workstream_workspace(repo_root, base_commit, ws2_id)
    (Path(ws2["workspace"]) / "backend" / "scheduler.py").write_text("# scheduler v2\n", encoding="utf-8")
    res2 = parallel_git.commit_workstream_changes(repo_root, ws2["workspace"], base_commit, [], "commit 2")
    cand2 = res2["candidate"]
    parallel_git.cleanup_workspace(repo_root, ws2["workspace"], base_commit, ws2_id)

    candidates = [
        {"workstream_id": ws1_id, "name": "App WS", "candidate": cand1},
        {"workstream_id": ws2_id, "name": "Scheduler WS", "candidate": cand2}
    ]
    int_uuid = str(uuid.uuid4())
    int_res = parallel_git.integrate_candidates(repo_root, base_commit, int_uuid, candidates)
    assert int_res["status"] == "succeeded"
    assert int_res["candidate"]
    assert "backend/app.py" in int_res["files"]
    assert "backend/scheduler.py" in int_res["files"]

    parallel_git.cleanup_workspace(repo_root, int_res["workspace"], base_commit, int_uuid)

    ws_a_id = str(uuid.uuid4())
    ws_a = parallel_git.create_workstream_workspace(repo_root, base_commit, ws_a_id)
    (Path(ws_a["workspace"]) / "backend" / "app.py").write_text("print('branch A')\n", encoding="utf-8")
    res_a = parallel_git.commit_workstream_changes(repo_root, ws_a["workspace"], base_commit, [], "commit A")
    cand_a = res_a["candidate"]
    parallel_git.cleanup_workspace(repo_root, ws_a["workspace"], base_commit, ws_a_id)

    ws_b_id = str(uuid.uuid4())
    ws_b = parallel_git.create_workstream_workspace(repo_root, base_commit, ws_b_id)
    (Path(ws_b["workspace"]) / "backend" / "app.py").write_text("print('branch B')\n", encoding="utf-8")
    res_b = parallel_git.commit_workstream_changes(repo_root, ws_b["workspace"], base_commit, [], "commit B")
    cand_b = res_b["candidate"]
    parallel_git.cleanup_workspace(repo_root, ws_b["workspace"], base_commit, ws_b_id)

    conflict_candidates = [
        {"workstream_id": ws_a_id, "name": "WS A", "candidate": cand_a},
        {"workstream_id": ws_b_id, "name": "WS B", "candidate": cand_b}
    ]
    int_conflict_uuid = str(uuid.uuid4())
    conflict_res = parallel_git.integrate_candidates(repo_root, base_commit, int_conflict_uuid, conflict_candidates)
    assert conflict_res["status"] == "conflict"
    assert len(conflict_res["conflicts"]) > 0
    assert conflict_res["conflicts"][0]["file"] == "backend/app.py"


def test_parallel_planner_graph_and_digest():
    workstreams = [
        {
            "key": "core",
            "name": "Core",
            "goal": "Build core",
            "scope_files": ["backend/core.py"],
            "mode": "parallel",
            "executor": "offline"
        },
        {
            "key": "test",
            "name": "Test",
            "goal": "Build tests",
            "scope_files": ["backend/tests/test_core.py"],
            "depends_on": ["core"],
            "mode": "serial",
            "executor": "offline"
        }
    ]

    val = parallel_planner.validate_plan_graph(workstreams)
    assert val["order"] == ["core", "test"]

    cyclic_ws = [
        {"key": "a", "name": "A", "goal": "A", "depends_on": ["b"]},
        {"key": "b", "name": "B", "goal": "B", "depends_on": ["a"]}
    ]
    with pytest.raises(ValueError, match="循环"):
        parallel_planner.validate_plan_graph(cyclic_ws)

    plan_payload = {
        "repository_id": "repo-1",
        "goal": "Implement feature X",
        "acceptance": "All tests pass",
        "base_commit": "abcdef1234567890",
        "workstreams": workstreams
    }
    digest1 = parallel_planner.compute_plan_digest(plan_payload)
    digest2 = parallel_planner.compute_plan_digest(plan_payload)
    assert digest1 == digest2
    assert len(digest1) == 64

    plan_payload_modified = dict(plan_payload)
    plan_payload_modified["goal"] = "Implement feature Y"
    digest3 = parallel_planner.compute_plan_digest(plan_payload_modified)
    assert digest3 != digest1

    offline_plan = parallel_planner.generate_plan_offline("Add a new endpoint", "Returns 200", ["backend/app.py", "frontend/app.js"])
    assert offline_plan["title"]
    assert len(offline_plan["workstreams"]) >= 2
