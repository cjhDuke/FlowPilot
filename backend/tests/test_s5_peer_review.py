"""Comprehensive automated tests for S5 cross-agent independent review & traceable handoff."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import main
import peer_review
import review_adapters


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


def _make_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "FlowPilot Test")
    (path / "app.py").write_text("def calc(x):\n    return x + 1\n", encoding="utf-8")
    _git(path, "add", "app.py")
    _git(path, "commit", "-m", "initial")
    return path


def _wb_client(tmp_path: Path, monkeypatch, *, enable_peer_review: bool = True):
    monkeypatch.setenv("FLOWPILOT_PEER_REVIEW", "1" if enable_peer_review else "0")
    monkeypatch.setenv("FLOWPILOT_CHANGES", "1")
    monkeypatch.setenv("FLOWPILOT_CHECKS", "1")
    db_path = tmp_path / "flowpilot.sqlite3"
    app = main.create_app(db_path)
    client = TestClient(app, base_url="http://127.0.0.1:8111")
    sess = client.get("/api/workbench/session", headers={
        "origin": "http://127.0.0.1:8111",
        "sec-fetch-site": "same-origin",
    })
    assert sess.status_code == 200
    token = sess.json()["token"]
    headers = {
        "x-workbench-token": token,
        "origin": "http://127.0.0.1:8111",
        "sec-fetch-site": "same-origin",
    }
    return client, headers, db_path


def _bind_and_produce_change(client, headers, repo_dir: Path, content: str, goal: str = "支持负数校验"):
    r = client.post("/api/workbench/repositories", headers=headers, json={"path": str(repo_dir)})
    assert r.status_code == 200, r.text
    repo_id = r.json()["id"]

    prev = client.post("/api/workbench/changes/preview", headers=headers, json={
        "repository_id": repo_id,
        "goal": goal,
        "acceptance": "负数输入抛出 ValueError，正常输入返回 x + 1",
        "target": f"flowpilot/s5-{uuid4().hex[:6]}",
        "executor": "offline",
        "ops": [{"kind": "modify", "path": "app.py", "content": content}],
    })
    assert prev.status_code == 200, prev.text
    task = prev.json()

    start = client.post(f"/api/workbench/changes/{task['id']}/attempts", headers=headers, json={
        "request_id": str(uuid4()),
        "digest": task["digest"],
        "confirmed": True,
        "allow_external": False,
    })
    assert start.status_code == 200, start.text

    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        detail = client.get(f"/api/workbench/changes/{task['id']}", headers=headers).json()
        if detail["status"] in ("produced", "failed"):
            assert detail["status"] == "produced", detail
            return repo_id, detail
        time.sleep(0.05)
    raise AssertionError("Change task did not finish in time")


def _wait_review(client, headers, change_id: str, review_id: str, timeout: float = 6.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        res = client.get(f"/api/workbench/changes/{change_id}/peer-reviews", headers=headers)
        assert res.status_code == 200, res.text
        for rev in res.json()["reviews"]:
            if rev["id"] == review_id and rev["status"] in ("completed", "failed", "cancelled", "interrupted"):
                return rev
        time.sleep(0.05)
    raise AssertionError("Peer review did not finish in time")


def test_s5_upgrade_backup_and_reviewers_probe(tmp_path, monkeypatch):
    # Pre-create a DB with wb_change but without wb_peer_review
    db_path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("CREATE TABLE wb_change(id TEXT PRIMARY KEY, repository_id TEXT NOT NULL, status TEXT NOT NULL, data TEXT NOT NULL)")
        conn.execute("INSERT INTO wb_change VALUES('c1','r1','produced','{}')")
        conn.commit()

    peer_review.init_tables(db_path)
    backups = list(tmp_path.glob("legacy.pre-s5-*.sqlite3"))
    assert len(backups) == 1
    assert backups[0].stat().st_size > 0

    client, headers, _ = _wb_client(tmp_path / "app", monkeypatch)
    r = client.get("/api/workbench/tools/reviewers", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is True
    assert set(body["reviewers"].keys()) == {"aliyun", "claude", "codex_independent"}
    assert "fingerprint" not in body["reviewers"]["aliyun"]
    assert body["reviewers"]["codex_independent"]["cross_tool"] is False


def test_s5_full_handoff_stale_and_revise_loop(tmp_path, monkeypatch):
    repo_dir = _make_repo(tmp_path / "repo")
    before_head = _git(repo_dir, "rev-parse", "HEAD")
    client, headers, _ = _wb_client(tmp_path / "app", monkeypatch)

    # 1. Produce candidate containing TODO (simulated missed requirement)
    _, task = _bind_and_produce_change(
        client, headers, repo_dir,
        content="def calc(x):\n    # TODO: check negative values\n    return x + 1\n",
    )

    # 2. Preview peer review
    prev = client.post(f"/api/workbench/changes/{task['id']}/peer-reviews/preview", headers=headers, json={
        "reviewer_tool": "offline",
        "questions": "请重点检查负数边界处理是否遗漏",
    })
    assert prev.status_code == 200, prev.text
    p = prev.json()
    assert p["package"]["goal"] == task["goal"]
    assert "app.py" in p["package"]["diff_files"]
    assert "只读审查" in p["package"]["allowed_operations"]

    # Wrong confirmation must fail
    bad = client.post(f"/api/workbench/changes/{task['id']}/peer-reviews/{p['id']}/start", headers=headers, json={
        "request_id": str(uuid4()),
        "confirmation": "wrong-token",
        "confirmed": True,
        "allow_external": False,
    })
    assert bad.status_code == 409

    # Valid start with idempotency check
    req_id = str(uuid4())
    s1 = client.post(f"/api/workbench/changes/{task['id']}/peer-reviews/{p['id']}/start", headers=headers, json={
        "request_id": req_id,
        "confirmation": p["confirmation"],
        "confirmed": True,
        "allow_external": False,
    })
    assert s1.status_code == 200, s1.text
    s2 = client.post(f"/api/workbench/changes/{task['id']}/peer-reviews/{p['id']}/start", headers=headers, json={
        "request_id": req_id,
        "confirmation": p["confirmation"],
        "confirmed": True,
        "allow_external": False,
    })
    assert s2.status_code == 200

    rev = _wait_review(client, headers, task["id"], p["id"])
    assert rev["status"] == "completed"
    assert rev["delivery_status"] == "delivered"
    assert rev["stale"] is False
    assert len(rev["findings"]) == 2
    assert any(f["severity"] == "blocker" for f in rev["findings"])
    assert rev["missed_requirements"]

    # Check unresolved blocker flag
    listing = client.get(f"/api/workbench/changes/{task['id']}/peer-reviews", headers=headers).json()
    assert listing["has_unresolved_blockers"] is True

    blocker = next(f for f in rev["findings"] if f["severity"] == "blocker")
    question = next(f for f in rev["findings"] if f["severity"] == "question")

    # Reject without rationale must fail 422
    no_rat = client.post(
        f"/api/workbench/changes/{task['id']}/peer-reviews/{p['id']}/findings/{question['id']}",
        headers=headers,
        json={"disposition": "rejected", "rationale": "   "},
    )
    assert no_rat.status_code == 422

    # Accept blocker & reject question with rationale
    acc = client.post(
        f"/api/workbench/changes/{task['id']}/peer-reviews/{p['id']}/findings/{blocker['id']}",
        headers=headers,
        json={"disposition": "accepted", "rationale": "确实漏了负数检查，马上补齐"},
    )
    assert acc.status_code == 200
    rej = client.post(
        f"/api/workbench/changes/{task['id']}/peer-reviews/{p['id']}/findings/{question['id']}",
        headers=headers,
        json={"disposition": "rejected", "rationale": "内部函数暂不需外部文档"},
    )
    assert rej.status_code == 200

    listing2 = client.get(f"/api/workbench/changes/{task['id']}/peer-reviews", headers=headers).json()
    assert listing2["has_unresolved_blockers"] is False

    # 3. Handoff revise back to dev with fixed code
    hr = client.post(
        f"/api/workbench/changes/{task['id']}/peer-reviews/{p['id']}/handoff-revise",
        headers=headers,
        json={
            "request_id": str(uuid4()),
            "digest": task["digest"],
            "confirmed": True,
            "extra_note": "补齐负数 ValueError 检查",
            "ops": [{"kind": "modify", "path": "app.py", "content": "def calc(x):\n    if x < 0:\n        raise ValueError('x must be >= 0')\n    return x + 1\n"}],
        },
    )
    assert hr.status_code == 200, hr.text
    revised = hr.json()
    assert revised["status"] == "draft"
    assert revised["attempt"] == 2
    assert revised["source_review_id"] == p["id"]
    assert "内部函数暂不需外部文档" in revised["feedback"]

    # Re-run attempt 2 -> produces new candidate
    run2 = client.post(f"/api/workbench/changes/{task['id']}/attempts", headers=headers, json={
        "request_id": str(uuid4()),
        "digest": revised["digest"],
        "confirmed": True,
        "allow_external": False,
    })
    assert run2.status_code == 200, run2.text
    deadline = time.monotonic() + 60
    while True:
        t2 = client.get(f"/api/workbench/changes/{task['id']}", headers=headers).json()
        if t2["status"] != "running" or time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    assert t2["status"] == "produced", t2
    assert t2["candidate"] != task["candidate"]

    # 4. Old review must still be readable and explicitly marked stale with old snapshot
    after = client.get(f"/api/workbench/changes/{task['id']}/peer-reviews", headers=headers).json()
    old_rev = next(r for r in after["reviews"] if r["id"] == p["id"])
    assert old_rev["stale"] is True
    assert old_rev["applies_to_candidate"] == task["candidate"]
    assert old_rev["applies_to_snapshot"] != after["current_snapshot"]
    assert any(ev["event_type"] == "sent_back_to_dev" for ev in old_rev["events"])

    # Original repo HEAD and working tree untouched
    assert _git(repo_dir, "rev-parse", "HEAD") == before_head
    assert _git(repo_dir, "status", "--porcelain") == ""


def test_s5_delivery_failure_redelivers_without_rerunning_adapter(tmp_path, monkeypatch):
    repo_dir = _make_repo(tmp_path / "repo")
    client, headers, _ = _wb_client(tmp_path / "app", monkeypatch)
    _, task = _bind_and_produce_change(client, headers, repo_dir, content="def calc(x):\n    return x + 2\n")

    call_count = 0
    real_exec = review_adapters.execute_offline_review

    def counted_exec(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        return real_exec(*args, **kwargs)

    monkeypatch.setattr(review_adapters, "execute_offline_review", counted_exec)

    prev = client.post(f"/api/workbench/changes/{task['id']}/peer-reviews/preview", headers=headers, json={
        "reviewer_tool": "offline",
        "simulate_mode": "fail_delivery",
    }).json()

    st = client.post(f"/api/workbench/changes/{task['id']}/peer-reviews/{prev['id']}/start", headers=headers, json={
        "request_id": str(uuid4()),
        "confirmation": prev["confirmation"],
        "confirmed": True,
        "allow_external": False,
    })
    assert st.status_code == 200

    rev = _wait_review(client, headers, task["id"], prev["id"])
    assert rev["status"] == "completed"
    assert rev["delivery_status"] == "delivery_failed"
    assert call_count == 1

    # Redeliver must NOT call adapter again
    rd = client.post(f"/api/workbench/changes/{task['id']}/peer-reviews/{prev['id']}/redeliver", headers=headers, json={
        "request_id": str(uuid4()),
    })
    assert rd.status_code == 200, rd.text
    assert rd.json()["delivery_status"] == "delivered"
    assert call_count == 1

    after = client.get(f"/api/workbench/changes/{task['id']}/peer-reviews", headers=headers).json()
    rev_after = next(r for r in after["reviews"] if r["id"] == prev["id"])
    assert rev_after["delivery_status"] == "delivered"
    assert len(rev_after["findings"]) >= 1
    assert any(ev["event_type"] == "delivery_failed" for ev in rev_after["events"])
    assert any(ev["event_type"] == "delivered" for ev in rev_after["events"])


def test_s5_tool_failure_never_fabricates_pass_and_preserves_change(tmp_path, monkeypatch):
    repo_dir = _make_repo(tmp_path / "repo")
    client, headers, _ = _wb_client(tmp_path / "app", monkeypatch)
    _, task = _bind_and_produce_change(client, headers, repo_dir, content="def calc(x):\n    return x + 3\n")

    prev = client.post(f"/api/workbench/changes/{task['id']}/peer-reviews/preview", headers=headers, json={
        "reviewer_tool": "offline",
        "simulate_mode": "fail_tool",
    }).json()

    st = client.post(f"/api/workbench/changes/{task['id']}/peer-reviews/{prev['id']}/start", headers=headers, json={
        "request_id": str(uuid4()),
        "confirmation": prev["confirmation"],
        "confirmed": True,
        "allow_external": False,
    })
    assert st.status_code == 200

    rev = _wait_review(client, headers, task["id"], prev["id"])
    assert rev["status"] == "failed"
    assert rev["verdict"] == "none"
    assert rev["delivery_status"] == "unknown"
    assert "模拟审查工具不可用" in rev["error"]

    # Change candidate must remain intact
    change_after = client.get(f"/api/workbench/changes/{task['id']}", headers=headers).json()
    assert change_after["status"] == "produced"
    assert change_after["candidate"] == task["candidate"]


def test_s5_feature_flag_disable_keeps_readonly_history(tmp_path, monkeypatch):
    repo_dir = _make_repo(tmp_path / "repo")
    client, headers, _ = _wb_client(tmp_path / "app", monkeypatch, enable_peer_review=False)
    _, task = _bind_and_produce_change(client, headers, repo_dir, content="def calc(x):\n    return x + 4\n")

    res_list = client.get(f"/api/workbench/changes/{task['id']}/peer-reviews", headers=headers)
    assert res_list.status_code == 200
    assert res_list.json()["enabled"] is False

    res_prev = client.post(f"/api/workbench/changes/{task['id']}/peer-reviews/preview", headers=headers, json={
        "reviewer_tool": "offline",
    })
    assert res_prev.status_code == 403
