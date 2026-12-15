"""End-to-end and fault-injection tests for S6 parallel development, integration, and bounded rework."""
from __future__ import annotations

import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

import main
import parallel


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return res.stdout.strip()


def _make_node_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "FlowPilot Test")
    (path / "math_mod.mjs").write_text("export function add(a, b) { return a + b; }\n", encoding="utf-8")
    (path / "ui_mod.mjs").write_text("export function formatSum(x) { return `sum=${x}`; }\n", encoding="utf-8")
    (path / "app.test.mjs").write_text(
        "import assert from 'node:assert/strict';\n"
        "import { add } from './math_mod.mjs';\n"
        "import { formatSum } from './ui_mod.mjs';\n"
        "assert.equal(add(2, 3), 5);\n"
        "assert.equal(formatSum(5), 'sum=5');\n"
        "console.log('1 passed');\n",
        encoding="utf-8",
    )
    _git(path, "add", ".")
    _git(path, "commit", "-m", "initial")
    # Untracked local file in original working dir must stay untouched throughout S6
    (path / "local_notes.txt").write_text("keep me untouched", encoding="utf-8")
    return path


def _wb_client(tmp_path: Path, monkeypatch, *, enable_parallel: bool = True, db_path: Path | None = None):
    monkeypatch.setenv("FLOWPILOT_PARALLEL", "1" if enable_parallel else "0")
    monkeypatch.setenv("FLOWPILOT_PEER_REVIEW", "1")
    monkeypatch.setenv("FLOWPILOT_CHANGES", "1")
    monkeypatch.setenv("FLOWPILOT_CHECKS", "1")
    db = db_path or (tmp_path / "flowpilot.sqlite3")
    app = main.create_app(db)
    client = TestClient(app, base_url="http://127.0.0.1:8111")
    sess = client.get(
        "/api/workbench/session",
        headers={"origin": "http://127.0.0.1:8111", "sec-fetch-site": "same-origin"},
    )
    assert sess.status_code == 200
    headers = {
        "x-workbench-token": sess.json()["token"],
        "origin": "http://127.0.0.1:8111",
        "sec-fetch-site": "same-origin",
    }
    return client, headers, db


def _wait_workstreams(client, headers, plan_id: str, timeout: float = 15.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        res = client.get(f"/api/workbench/parallel/plans/{plan_id}", headers=headers)
        assert res.status_code == 200
        body = res.json()
        active = [w for w in body["workstreams"] if w["included"] and w["status"] in ("pending", "queued", "running")]
        if not active:
            return body
        time.sleep(0.1)
    raise AssertionError("Timed out waiting for parallel workstreams to settle")


def test_s6_full_lifecycle_rework_review_accept(tmp_path: Path, monkeypatch):
    repo = _make_node_repo(tmp_path / "repo_full")
    client, headers, _db = _wb_client(tmp_path, monkeypatch)

    repo_id = client.post("/api/workbench/repositories", headers=headers, json={"path": str(repo)}).json()["id"]

    # Configure S3 check using Python (no external deps needed) to verify integrated modules
    chk_put = client.put(
        f"/api/workbench/repositories/{repo_id}/checks",
        headers=headers,
        json={
            "revision": 0,
            "items": [{
                "id": "chk-int",
                "name": "集成契约校验",
                "kind": "build",
                "required": True,
                "requirement": "math_mod 支持 multiply 且 ui_mod 正确格式化",
                "argv": [
                    sys.executable, "-c",
                    "from pathlib import Path; "
                    "m = Path('math_mod.mjs').read_text(); "
                    "u = Path('ui_mod.mjs').read_text(); "
                    "assert 'multiply' in m and 'a * b' in m, 'multiply broken'; "
                    "assert 'formatProduct' in u, 'formatProduct missing'; "
                    "print('Ran 1 test in 0.001s\\n\\nOK')"
                ],
                "cwd": ".",
                "timeout": 30,
            }],
        },
    )
    assert chk_put.status_code == 200, chk_put.text

    # 1. Create parallel plan with 2 independent workstreams (ws-math intentionally buggy on attempt 1)
    created = client.post(
        "/api/workbench/parallel/plans",
        headers=headers,
        json={
            "repository_id": repo_id,
            "goal": "并行新增乘法函数与前端格式化输出",
            "acceptance": "math_mod.mjs 导出 multiply(a,b)=a*b，ui_mod.mjs 导出 formatProduct",
            "target_branch": "feat/s6-parallel-full",
            "planner_tool": "offline",
            "default_executor": "offline",
            "max_rework_rounds": 2,
            "max_parallel": 2,
            "interface_contract": "math_mod.mjs 导出 multiply(a, b)；ui_mod.mjs 导出 formatProduct(x)",
            "workstreams": [
                {
                    "key": "ws-math",
                    "name": "数学模块",
                    "goal": "新增 multiply",
                    "scope_files": ["math_mod.mjs"],
                    "depends_on": [],
                    "mode": "parallel",
                    "executor": "offline",
                    "offline_ops": [{"path": "math_mod.mjs", "content": "export function add(a, b) { return a + b; }\nexport function multiply(a, b) { return a + b; }\n"}],
                },
                {
                    "key": "ws-ui",
                    "name": "界面格式化",
                    "goal": "新增 formatProduct",
                    "scope_files": ["ui_mod.mjs"],
                    "depends_on": [],
                    "mode": "parallel",
                    "executor": "offline",
                    "offline_ops": [{"path": "ui_mod.mjs", "content": "export function formatSum(x) { return `sum=${x}`; }\nexport function formatProduct(x) { return `prod=${x}`; }\n"}],
                },
            ],
        },
    )
    assert created.status_code == 200, created.text
    plan = created.json()["plan"]
    plan_id = plan["id"]
    ws_math_id = next(w["id"] for w in created.json()["workstreams"] if w["ws_key"] == "ws-math")

    # 2. Approve & Start parallel execution
    app_res = client.post(
        f"/api/workbench/parallel/plans/{plan_id}/approve",
        headers=headers,
        json={"request_id": str(uuid4()), "approval_digest": plan["approval_digest"], "confirmed": True, "allow_external": False},
    )
    assert app_res.status_code == 200, app_res.text

    start_res = client.post(f"/api/workbench/parallel/plans/{plan_id}/start", headers=headers)
    assert start_res.status_code == 200, start_res.text

    settled = _wait_workstreams(client, headers, plan_id)
    assert all(w["status"] == "completed" and w["candidate_commit"] for w in settled["workstreams"])
    # Distinct worktrees
    assert settled["workstreams"][0]["worktree_path"] != settled["workstreams"][1]["worktree_path"]

    # 3. Integrate -> bridges into wb_change
    int1 = client.post(f"/api/workbench/parallel/plans/{plan_id}/integrate", headers=headers, json={})
    assert int1.status_code == 200, int1.text
    change_id = int1.json()["integration_change_id"]
    assert change_id

    # Verify integrated diff via standard S2 endpoint
    diff_res = client.get(f"/api/workbench/changes/{change_id}/diff", headers=headers)
    assert diff_res.status_code == 200, diff_res.text
    assert {f["path"] for f in diff_res.json()["files"]} == {"math_mod.mjs", "ui_mod.mjs"}

    # 4. Run S3 check -> fails because multiply returned a + b
    prev1 = client.post(f"/api/workbench/changes/{change_id}/checks/preview", headers=headers, json={"check_id": "chk-int"})
    assert prev1.status_code == 200, prev1.text
    run1 = client.post(
        f"/api/workbench/changes/{change_id}/checks/runs",
        headers=headers,
        json={"check_id": "chk-int", "request_id": str(uuid4()), "confirmation": prev1.json()["confirmation"], "confirmed": True},
    )
    assert run1.status_code == 200, run1.text
    # Poll S3 check completion
    deadline = time.time() + 15
    latest1 = None
    while time.time() < deadline:
        chk_state1 = client.get(f"/api/workbench/changes/{change_id}/checks", headers=headers).json()
        latest1 = chk_state1["items"][0].get("latest") if chk_state1.get("items") else None
        if latest1 and latest1["status"] not in ("running", "queued"):
            break
        time.sleep(0.1)
    assert latest1 and latest1["status"] == "failed"

    # 5. Trigger targeted rework on ws-math
    rw = client.post(
        f"/api/workbench/parallel/plans/{plan_id}/rework",
        headers=headers,
        json={
            "workstream_id": ws_math_id,
            "reason": "S3 集成测试失败：multiply 实现错误，返回了 a + b",
            "source_type": "check_failure",
            "reverify_condition": "重新集成并通过 chk-int",
            "offline_ops": [{"path": "math_mod.mjs", "content": "export function add(a, b) { return a + b; }\nexport function multiply(a, b) { return a * b; }\n"}],
        },
    )
    assert rw.status_code == 200, rw.text
    assert rw.json()["rework_round"] == 1
    _wait_workstreams(client, headers, plan_id)

    # 6. Re-integrate & re-verify with S3 -> passes
    int2 = client.post(f"/api/workbench/parallel/plans/{plan_id}/integrate", headers=headers, json={})
    assert int2.status_code == 200, int2.text
    prev2 = client.post(f"/api/workbench/changes/{change_id}/checks/preview", headers=headers, json={"check_id": "chk-int"})
    assert prev2.status_code == 200, prev2.text
    run2 = client.post(
        f"/api/workbench/changes/{change_id}/checks/runs",
        headers=headers,
        json={"check_id": "chk-int", "request_id": str(uuid4()), "confirmation": prev2.json()["confirmation"], "confirmed": True},
    )
    assert run2.status_code == 200, run2.text
    deadline = time.time() + 15
    latest2 = None
    while time.time() < deadline:
        chk_state2 = client.get(f"/api/workbench/changes/{change_id}/checks", headers=headers).json()
        latest2 = chk_state2["items"][0].get("latest") if chk_state2.get("items") else None
        if latest2 and latest2["status"] not in ("running", "queued"):
            break
        time.sleep(0.1)
    assert latest2 and latest2["status"] == "passed"

    # 7. Run S5 offline peer review on integrated candidate
    pr_prev = client.post(
        f"/api/workbench/changes/{change_id}/peer-reviews/preview",
        headers=headers,
        json={"reviewer_tool": "offline", "questions": "请确认集成后的 multiply 与 formatProduct 契约一致"},
    )
    assert pr_prev.status_code == 200, pr_prev.text
    review_id = pr_prev.json()["review_id"]
    pr_start = client.post(
        f"/api/workbench/changes/{change_id}/peer-reviews/{review_id}/start",
        headers=headers,
        json={"request_id": str(uuid4()), "confirmation": pr_prev.json()["confirmation"], "confirmed": True, "allow_external": False},
    )
    assert pr_start.status_code == 200, pr_start.text
    deadline = time.time() + 10
    while time.time() < deadline:
        prs = client.get(f"/api/workbench/changes/{change_id}/peer-reviews", headers=headers).json()["reviews"]
        if prs and prs[0]["status"] in ("completed", "failed", "delivery_failed"):
            break
        time.sleep(0.1)
    assert prs[0]["status"] == "completed" and prs[0]["delivery_status"] == "delivered"

    # 8. Accept to local target branch; verify original working tree untouched & recovery hint returned
    acc = client.post(
        f"/api/workbench/parallel/plans/{plan_id}/accept",
        headers=headers,
        json={"request_id": str(uuid4()), "confirmed": True, "mode": "all"},
    )
    assert acc.status_code == 200, acc.text
    assert acc.json()["target_branch"] == "feat/s6-parallel-full"
    assert "git branch -D feat/s6-parallel-full" in acc.json()["recovery_hint"]
    assert (repo / "local_notes.txt").read_text(encoding="utf-8") == "keep me untouched"
    assert "multiply" not in (repo / "math_mod.mjs").read_text(encoding="utf-8")  # working dir not overwritten
    delivered_math = _git(repo, "show", "feat/s6-parallel-full:math_mod.mjs")
    assert "a * b" in delivered_math


def test_s6_conflict_and_no_silent_overwrite(tmp_path: Path, monkeypatch):
    repo = _make_node_repo(tmp_path / "repo_conflict")
    client, headers, _db = _wb_client(tmp_path, monkeypatch)
    repo_id = client.post("/api/workbench/repositories", headers=headers, json={"path": str(repo)}).json()["id"]

    created = client.post(
        "/api/workbench/parallel/plans",
        headers=headers,
        json={
            "repository_id": repo_id,
            "goal": "模拟修改同一接口产生冲突",
            "target_branch": "feat/s6-conflict",
            "workstreams": [
                {
                    "key": "ws-a", "name": "分支A", "goal": "改 add 签名 A",
                    "scope_files": ["math_mod.mjs"], "mode": "parallel", "executor": "offline",
                    "offline_ops": [{"path": "math_mod.mjs", "content": "export function add(a, b, c = 0) { return a + b + c; }\n"}],
                },
                {
                    "key": "ws-b", "name": "分支B", "goal": "改 add 签名 B",
                    "scope_files": ["math_mod.mjs"], "mode": "parallel", "executor": "offline",
                    "offline_ops": [{"path": "math_mod.mjs", "content": "export function add(x, y) { return Number(x) + Number(y); }\n"}],
                },
            ],
        },
    ).json()
    plan_id = created["plan"]["id"]
    client.post(
        f"/api/workbench/parallel/plans/{plan_id}/approve",
        headers=headers,
        json={"request_id": str(uuid4()), "approval_digest": created["plan"]["approval_digest"], "confirmed": True},
    )
    client.post(f"/api/workbench/parallel/plans/{plan_id}/start", headers=headers)
    _wait_workstreams(client, headers, plan_id)

    int_res = client.post(f"/api/workbench/parallel/plans/{plan_id}/integrate", headers=headers, json={})
    assert int_res.status_code == 200, int_res.text
    assert int_res.json()["plan_status"] == "conflict"
    conflicts = int_res.json()["integration"]["conflicts"]
    assert conflicts and conflicts[0]["file"] == "math_mod.mjs"
    assert (repo / "local_notes.txt").read_text(encoding="utf-8") == "keep me untouched"


def test_s6_branch_failure_dependency_and_partial_accept(tmp_path: Path, monkeypatch):
    repo = _make_node_repo(tmp_path / "repo_partial")
    client, headers, _db = _wb_client(tmp_path, monkeypatch)
    repo_id = client.post("/api/workbench/repositories", headers=headers, json={"path": str(repo)}).json()["id"]

    created = client.post(
        "/api/workbench/parallel/plans",
        headers=headers,
        json={
            "repository_id": repo_id,
            "goal": "测试分支失败、依赖排除与部分接受",
            "target_branch": "feat/s6-partial",
            "workstreams": [
                {
                    "key": "ws-ok", "name": "独立成功分支", "goal": "新增独立工具",
                    "scope_files": ["ui_mod.mjs"], "mode": "parallel", "executor": "offline",
                    "offline_ops": [{"path": "ui_mod.mjs", "content": "export function formatSum(x) { return `ok=${x}`; }\n"}],
                },
                {
                    "key": "ws-fail", "name": "失败上游", "goal": "故意失败",
                    "scope_files": ["math_mod.mjs"], "mode": "parallel", "executor": "offline",
                    "offline_fail": True,
                },
                {
                    "key": "ws-down", "name": "依赖失败分支的下游", "goal": "依赖 ws-fail",
                    "scope_files": ["app.test.mjs"], "depends_on": ["ws-fail"], "mode": "serial", "executor": "offline",
                },
            ],
        },
    ).json()
    plan_id = created["plan"]["id"]
    ws_ok = next(w for w in created["workstreams"] if w["ws_key"] == "ws-ok")
    ws_fail = next(w for w in created["workstreams"] if w["ws_key"] == "ws-fail")

    client.post(
        f"/api/workbench/parallel/plans/{plan_id}/approve",
        headers=headers,
        json={"request_id": str(uuid4()), "approval_digest": created["plan"]["approval_digest"], "confirmed": True},
    )
    client.post(f"/api/workbench/parallel/plans/{plan_id}/start", headers=headers)
    # Wait for ws-ok and ws-fail to settle (ws-down stays pending because ws-fail failed)
    deadline = time.time() + 10
    while time.time() < deadline:
        detail = client.get(f"/api/workbench/parallel/plans/{plan_id}", headers=headers).json()
        st = {w["ws_key"]: w["status"] for w in detail["workstreams"]}
        if st["ws-ok"] == "completed" and st["ws-fail"] == "failed":
            break
        time.sleep(0.1)
    assert st["ws-ok"] == "completed" and st["ws-fail"] == "failed" and st["ws-down"] == "pending"

    # Toggle exclude ws-fail -> detects affected dependent ws-down
    tog = client.post(
        f"/api/workbench/parallel/plans/{plan_id}/workstreams/{ws_fail['id']}/toggle",
        headers=headers,
        json={"included": False, "reason": "上游失败暂不纳入", "cascade": True},
    )
    assert tog.status_code == 200, tog.text
    assert "ws-down" in tog.json()["affected_dependents"]

    # Integrate only ws-ok and partial accept
    int_res = client.post(
        f"/api/workbench/parallel/plans/{plan_id}/integrate",
        headers=headers,
        json={"workstream_ids": [ws_ok["id"]]},
    )
    assert int_res.status_code == 200, int_res.text
    acc = client.post(
        f"/api/workbench/parallel/plans/{plan_id}/accept",
        headers=headers,
        json={"request_id": str(uuid4()), "confirmed": True, "mode": "partial", "workstream_ids": [ws_ok["id"]]},
    )
    assert acc.status_code == 200, acc.text
    assert acc.json()["status"] == "partial_accepted"
    assert "ok=" in _git(repo, "show", "feat/s6-partial:ui_mod.mjs")

    # Abandon cleans up remaining worktrees
    ab = client.post(
        f"/api/workbench/parallel/plans/{plan_id}/abandon",
        headers=headers,
        json={"request_id": str(uuid4()), "confirmed": True},
    )
    assert ab.status_code == 200 and ab.json()["status"] == "abandoned"


def test_s6_midway_requirement_change_revokes_approval(tmp_path: Path, monkeypatch):
    repo = _make_node_repo(tmp_path / "repo_midway")
    client, headers, _db = _wb_client(tmp_path, monkeypatch)
    repo_id = client.post("/api/workbench/repositories", headers=headers, json={"path": str(repo)}).json()["id"]

    created = client.post(
        "/api/workbench/parallel/plans",
        headers=headers,
        json={
            "repository_id": repo_id,
            "goal": "初始需求",
            "workstreams": [{
                "key": "ws-1", "name": "模块1", "goal": "修改 math",
                "scope_files": ["math_mod.mjs"], "mode": "parallel", "executor": "offline",
            }],
        },
    ).json()
    plan_id = created["plan"]["id"]
    client.post(
        f"/api/workbench/parallel/plans/{plan_id}/approve",
        headers=headers,
        json={"request_id": str(uuid4()), "approval_digest": created["plan"]["approval_digest"], "confirmed": True},
    )
    client.post(f"/api/workbench/parallel/plans/{plan_id}/start", headers=headers)
    settled = _wait_workstreams(client, headers, plan_id)
    orig_cand = settled["workstreams"][0]["candidate_commit"]
    assert orig_cand

    # Midway requirement change revokes old approval but keeps existing candidate commit
    upd = client.put(
        f"/api/workbench/parallel/plans/{plan_id}",
        headers=headers,
        json={"goal": "中途变更后的新需求"},
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["approval_revoked"] is True
    assert upd.json()["plan"]["approved_digest"] == ""
    assert upd.json()["workstreams"][0]["candidate_commit"] == orig_cand

    # Attempting to integrate with revoked approval is rejected (409)
    blocked = client.post(f"/api/workbench/parallel/plans/{plan_id}/integrate", headers=headers, json={})
    assert blocked.status_code == 409


def test_s6_rework_limit_feature_flag_and_backup(tmp_path: Path, monkeypatch):
    repo = _make_node_repo(tmp_path / "repo_limit")
    # Pre-seed an existing pre-S6 DB containing wb_repo to verify automatic .pre-s6-*.sqlite3 backup
    db_path = tmp_path / "upgrade_test.sqlite3"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("CREATE TABLE wb_repo(id TEXT PRIMARY KEY, root TEXT UNIQUE)")
        conn.commit()

    client, headers, db = _wb_client(tmp_path, monkeypatch, enable_parallel=True, db_path=db_path)
    backups = list(db.parent.glob(f"{db.stem}.pre-s6-*.sqlite3"))
    assert len(backups) == 1

    repo_id = client.post("/api/workbench/repositories", headers=headers, json={"path": str(repo)}).json()["id"]
    created = client.post(
        "/api/workbench/parallel/plans",
        headers=headers,
        json={
            "repository_id": repo_id,
            "goal": "验证返工上限与无进展停机",
            "max_rework_rounds": 1,
            "workstreams": [{
                "key": "ws-1", "name": "模块1", "goal": "改 math",
                "scope_files": ["math_mod.mjs"], "mode": "parallel", "executor": "offline",
            }],
        },
    ).json()
    plan_id = created["plan"]["id"]
    ws_id = created["workstreams"][0]["id"]
    client.post(
        f"/api/workbench/parallel/plans/{plan_id}/approve",
        headers=headers,
        json={"request_id": str(uuid4()), "approval_digest": created["plan"]["approval_digest"], "confirmed": True},
    )
    client.post(f"/api/workbench/parallel/plans/{plan_id}/start", headers=headers)
    _wait_workstreams(client, headers, plan_id)

    # Round 1 succeeds
    rw1 = client.post(
        f"/api/workbench/parallel/plans/{plan_id}/rework",
        headers=headers,
        json={"workstream_id": ws_id, "reason": "第一次返工"},
    )
    assert rw1.status_code == 200
    _wait_workstreams(client, headers, plan_id)

    # Round 2 hits max_rework_rounds=1 -> 409 paused_limit
    rw2 = client.post(
        f"/api/workbench/parallel/plans/{plan_id}/rework",
        headers=headers,
        json={"workstream_id": ws_id, "reason": "第二次返工"},
    )
    assert rw2.status_code == 409
    assert client.get(f"/api/workbench/parallel/plans/{plan_id}", headers=headers).json()["plan"]["status"] == "paused_limit"

    # Feature flag FLOWPILOT_PARALLEL=0 blocks new creation but allows read-only query
    monkeypatch.setenv("FLOWPILOT_PARALLEL", "0")
    assert client.get(f"/api/workbench/parallel/plans/{plan_id}", headers=headers).status_code == 200
    blocked = client.post(
        "/api/workbench/parallel/plans",
        headers=headers,
        json={"repository_id": repo_id, "goal": "禁用时新建"},
    )
    assert blocked.status_code == 403
