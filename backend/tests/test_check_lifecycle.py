"""Tests for the verification lifecycle without launching a real command."""
import json
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from fastapi import HTTPException

import changes
import verification
from test_changes_api import API, client


@pytest.fixture
def ready(tmp_path, monkeypatch):
    database = tmp_path / "checks.sqlite3"
    task = dict(id=str(uuid4()), repository_id="repo", error="", head="base", candidate="candidate",
                root="fixture", target="target")
    snapshot = {"snapshot": "v1", "revision": 1, "content": "tree"}
    monkeypatch.setattr(verification.check_snapshot, "snapshot", lambda *_: snapshot.copy())
    monkeypatch.setattr(verification.check_runner, "describe", lambda _: dict(
        program="fixture", permissions="offline", environment="test"))
    with client(database) as c:
        with c.app.state.connect() as conn:
            conn.execute("INSERT INTO wb_repo VALUES('repo','fixture')")
            changes.save(conn, task, "produced")
        check = dict(id="test", name="回归", kind="test", requirement="验收", argv=["fixture"])
        assert c.put(API + "/repositories/repo/checks", json=dict(revision=0, items=[check])).is_success
        yield c, task, API + f"/changes/{task['id']}/checks", snapshot, database


def test_recheck_supersedes_success_and_prevents_concurrent_accept(ready, monkeypatch):
    c, task, url, version, db = ready
    entered, release = Event(), Event()
    calls = []

    def run(root, commit, item, description):
        calls.append(commit)
        if len(calls) == 3:
            entered.set()
            assert release.wait(15)
        return dict(status="passed" if len(calls) <= 3 else "failed", reason="fixture")

    monkeypatch.setattr(verification.check_runner, "run", run)
    consent = c.post(url + "/preview", json={"check_id": "test"}).json()
    request = dict(check_id="test", confirmation=consent["confirmation"], confirmed=True,
                   request_id=str(uuid4()))
    version["snapshot"] = "v2"
    assert c.post(url + "/runs", json=request).status_code == 409
    version["snapshot"] = "v1"
    assert c.post(url + "/runs", json={**request, "confirmed": False}).status_code == 409
    assert not calls

    def wait_result():
        until = monotonic() + 15
        while monotonic() < until:
            state = c.get(url).json()
            if not state["running"]:
                return state
            sleep(.05)
        pytest.fail("worker did not finish")

    assert c.post(url + "/runs", json=request).is_success
    before = wait_result()
    assert before["eligible"] and before["approval"]
    try:
        retry = {**request, "request_id": str(uuid4())}
        assert c.post(url + "/runs", json=retry).is_success
        assert entered.wait(10)
        assert c.post(url + "/runs", json=retry).is_success
        assert not c.get(url).json()["eligible"]
        assert c.post(url + "/runs", json={**retry, "request_id": str(uuid4())}).status_code == 409
        assert c.post(url.removesuffix("checks") + "accept", json=dict(
            request_id=str(uuid4()), digest=task["digest"], confirmed=True,
            approval=before["approval"])).status_code == 409
        with client(db) as second:
            assert second.get(url).json()["running"]
    finally:
        release.set()
    after = wait_result()
    assert not after["eligible"] and not after["approval"]
    assert [run["status"] for run in after["history"]] == ["failed", "passed"]
    assert calls == ["base", "candidate"] * 2


def test_interrupted_check_cannot_be_used_for_delivery(ready):
    c, task, url, _, db = ready
    key = str(uuid4())
    record = dict(id=key, status="running", check_id="test", kind="test", snapshot="v1")
    with c.app.state.connect() as conn:
        conn.execute("INSERT INTO wb_check_run VALUES(?,?,?,?,?,?,?)",
                     (key, task["id"], "repo", key, "fp", "running", json.dumps(record)))
    with client(db) as other:
        result = other.get(url).json()
        assert not result["eligible"] and not result["running"]
        assert result["items"][0]["status"] == "blocked"
        assert "中断" in result["history"][0]["reason"]


def test_observed_drift_requires_new_proof_even_if_restored(ready, monkeypatch):
    c, task, url, _, _ = ready
    check = dict(id="review", name="复核", kind="manual", requirement="对照差异")
    c.put(API + "/repositories/repo/checks", json=dict(revision=1, items=[check])).raise_for_status()
    body = dict(check_id="review", status="passed", note="人工核对", snapshot="v1", request_id=str(uuid4()))
    c.post(url + "/manual", json=body).raise_for_status()
    assert c.get(url).json()["eligible"]
    with monkeypatch.context() as context:
        def changed(*_):
            raise HTTPException(409, "文件已变化")
        context.setattr(verification.check_snapshot, "snapshot", changed)
        assert not c.get(url).json()["eligible"]
    assert c.get(url).json()["items"][0]["status"] == "stale"
    c.post(url + "/manual", json={**body, "request_id": str(uuid4())}).raise_for_status()
    assert c.get(url).json()["eligible"]
