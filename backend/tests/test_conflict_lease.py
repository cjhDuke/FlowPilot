"""Lease regressions use a bare local repository and an in-process CLI stub."""
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import conflict_agent
import conflict_lease
import conflict_repo_lock
import github_pr
from test_conflict_resolution import (
    _advance_base, _awaiting, _client, _git, _repo, _requirement, _verified, requirement_lock_remote,
)


@pytest.fixture
def flow(tmp_path, monkeypatch, requirement_lock_remote):
    client = _client(tmp_path)
    root, wt = _repo(tmp_path)
    req = _requirement(client, root, wt)
    prefix = "/api/workbench/conflict-agents"
    sid = client.post(f"{prefix}/from-requirement/{req}").json()["session"]["id"]
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: kwargs["runner"]()
    monkeypatch.setattr(conflict_agent, "_build_env_overrides", lambda *args: {})
    return SimpleNamespace(client=client, root=root, wt=wt, sid=sid, remote=requirement_lock_remote,
                           url=f"{prefix}/sessions/{sid}", workspace=github_pr._workspace(root))


def test_acceptance_rejects_missing_and_changed_main(flow, monkeypatch):
    f = flow
    _awaiting(f.client, f.sid)
    monkeypatch.setattr(github_pr, "merge_pull", lambda *a, **kw: pytest.fail("stale acceptance"))
    for missing in ("report", "base"):
        if missing == "base":
            with f.client.app.state.connect() as db:
                conflict_agent.triage.save(db, f.sid, {"status": "passed", "tests": []})
        rejected = f.client.post(f.url + "/accept", json={})
        assert rejected.status_code == 409 and "重新处理" in rejected.text
    _verified(f.client, f.sid, f.root, f.remote)
    _git(f.root, "commit", "--allow-empty", "-m", "main advanced")
    _git(f.root, "push", str(f.remote), "main")
    rejected = f.client.post(f.url + "/accept", json={})
    assert rejected.status_code == 409 and "main 已变化" in rejected.text
    assert not conflict_repo_lock.current(f.workspace)
    assert f.client.get(f.url).json()["session"]["status"] == "failed"


@pytest.mark.parametrize("operation", ["release", "cancel"])
def test_interrupted_cli_cannot_write_back_or_publish(flow, monkeypatch, operation):
    f = flow
    _advance_base(f.root)
    called = []
    monkeypatch.setattr(conflict_agent.triage, "commit", lambda *a, **kw: pytest.fail("old writer"))

    def cli(**kwargs):
        path = Path(kwargs["worktree_path"])
        assert path != f.wt and not conflict_agent.triage._git(path, "remote").strip()
        (path / "README.md").write_text("stale edit", encoding="utf-8")
        _git(path, "add", "README.md")
        if operation == "cancel":
            assert f.client.post(f.url + "/cancel").is_success
        else:
            info = f.client.get(f.url + "/lock").json()["lock"]
            token = {"oid": info["oid"], "version": info["version"]}
            renewed = f.client.post(f.url + "/lock/renew", json=token).json()["lock"]
            assert renewed["version"] == info["version"] and renewed["oid"] != info["oid"]
            assert f.client.post(f.url + "/lock/renew", json=token).status_code == 409
            action = dict(actor="管理员", reason="旧进程失联", oid=renewed["oid"])
            assert f.client.post(f.url + "/lock/release", json=action).status_code == 422
            result = f.client.post(f.url + "/lock/release", json=dict(action, confirm=True))
            assert result.json()["session"]["repo_lock_version"] > info["version"]
            assert f.client.post(f.url + "/lock/renew", json=token).status_code == 409
        called.append(True)
        return SimpleNamespace(ok=True, status="completed", text="保留诊断", error="")

    monkeypatch.setattr(conflict_agent, "run_cli_harness", cli)
    f.client.post(f.url + "/lock/acquire", json={}).raise_for_status()
    data = f.client.get(f.url).json()
    assert called, data["session"]["last_error"]
    assert data["session"]["status"] == ("cancelled" if operation == "cancel" else "failed")
    if operation == "cancel":
        assert data["session"]["last_output"] == "保留诊断"
    else:
        event = next(e for e in data["events"] if e["title"] == "手动释放仓库锁")
        assert json.loads(event["data"])["actor"] == "管理员" and event["created"]
    assert (f.wt / "README.md").read_text(encoding="utf-8") == "updated base\n"
    assert not conflict_repo_lock.current(f.workspace)
    assert f.client.post(f.url + "/accept", json={}).status_code == 409


def test_takeover_replaces_only_observed_expired_owner(flow, monkeypatch):
    f = flow
    _advance_base(f.root)
    old = conflict_repo_lock.new_owner(f.root, "old", 9, {
        "session_id": "old", "pr": 9, "version": 5, "phase": "冲突处理",
        "renewed": "2020-01-01T00:00:00+00:00",
    })
    conflict_repo_lock.acquire(f.workspace, old)
    info = f.client.get(f.url + "/lock").json()["lock"]
    assert info["lost"] and info["pr"] == 9
    seen = []

    def cli(**kwargs):
        seen.append(conflict_lease.inspect(f.workspace))
        conflict_repo_lock.release_after_merge(f.workspace, old)
        assert conflict_repo_lock.current(f.workspace) == seen[0]["oid"]
        return SimpleNamespace(ok=False, status="failed", text="代理诊断", error="运行失败")

    monkeypatch.setattr(conflict_agent, "run_cli_harness", cli)
    action = dict(actor="A", reason="失联", confirm=True, oid=old)
    assert f.client.post(f.url + "/lock/takeover", json=action).status_code == 202
    data = f.client.get(f.url).json()
    assert seen and seen[0]["version"] > 5 and seen[0]["session_id"] == f.sid
    assert data["session"]["last_output"] == "代理诊断"
    assert any(e["title"] == "手动接管仓库锁" for e in data["events"])
    assert not conflict_repo_lock.current(f.workspace)


def test_restart_releases_abandoned_local_lock(flow, tmp_path):
    f = flow
    with f.client.app.state.connect() as db:
        lease = conflict_lease.Lease(f.client.app.state.connect, f.workspace, conflict_lease.row(db, f.sid))
        lease.acquire(db, "冲突处理")
    assert conflict_repo_lock.current(f.workspace)
    restarted = _client(tmp_path)
    assert not conflict_repo_lock.current(f.workspace)
    assert any("服务重启" in e["detail"] for e in restarted.get(f.url).json()["events"])


def test_heartbeat_and_timeout_fence_old_worker(flow, monkeypatch):
    f = flow
    renewed = threading.Event()
    original = conflict_lease.Lease.renew

    def observe(self, db, **kwargs):
        original(self, db, **kwargs)
        renewed.set()

    monkeypatch.setattr(conflict_lease, "INTERVAL", .1)
    monkeypatch.setattr(conflict_lease.Lease, "renew", observe)
    with f.client.app.state.connect() as db:
        lease = conflict_lease.Lease(f.client.app.state.connect, f.workspace, conflict_lease.row(db, f.sid))
        with lease.holding(db, "冲突处理"):
            assert renewed.wait(10)
            lease.stop.set()
            with conflict_lease.mutex(f.sid):
                current = lease.check(db)
                assert current["repo_lock_acquired"] < current["repo_lock_renewed"]
                db.execute("UPDATE wb_conflict_session SET repo_lock_renewed=? WHERE id=?",
                           ("2020-01-01T00:00:00+00:00", f.sid))
                db.commit()
                assert conflict_agent._session(db, f.sid)["lock"]["lost"]
                with pytest.raises(conflict_repo_lock.LockError):
                    lease.renew(db)
    assert not conflict_repo_lock.current(f.workspace)
    assert any(e["title"] == "仓库锁失效" for e in f.client.get(f.url).json()["events"])


def test_deepseek_checks_lease_before_file_tools(flow, monkeypatch):
    import deepseek_cli

    f = flow
    _advance_base(f.root)
    checked = []

    def model_stub(model, key, messages, sandbox, **kwargs):
        assert sandbox.edit_file("README.md", "updated base", "isolated")["ok"]
        f.client.post(f.url + "/cancel").raise_for_status()
        with pytest.raises(ValueError, match="仓库锁"):
            sandbox.write_file("README.md", "stale")
        checked.append(True)
        return SimpleNamespace(ok=True, text="done")

    def cli(**kwargs):
        with monkeypatch.context() as env:
            env.chdir(kwargs["worktree_path"])
            env.setenv("FP_CONFLICT_VERSION", kwargs["env_overrides"]["FP_CONFLICT_VERSION"])
            env.setattr(deepseek_cli, "connect", f.client.app.state.connect)
            env.setattr(deepseek_cli.harness, "run_api_harness", model_stub)
            with pytest.raises(ValueError, match="仓库锁"):
                deepseek_cli.run_conflict("", "", "", f.sid, "turn", "code")
        return SimpleNamespace(ok=False, status="cancelled", text="停止", error="取消")

    monkeypatch.setattr(conflict_agent, "run_cli_harness", cli)
    f.client.post(f.url + "/run", json={"cli_id": "flowpilot-deepseek"}).raise_for_status()
    assert checked, f.client.get(f.url).json()["session"]["last_error"]
    assert (f.wt / "README.md").read_text(encoding="utf-8") == "updated base\n"


def test_revocation_during_acceptance_blocks_final_merge(flow, monkeypatch):
    f = flow
    _verified(f.client, f.sid, f.root, f.remote)
    successor = conflict_repo_lock.new_owner(f.root, "successor", 10)

    def before_put(conn, number, body, *, conflict_guard, conflict_repo):
        owner = conflict_repo_lock.current(f.workspace)
        conflict_repo_lock.replace(f.workspace, owner, successor)
        conflict_guard()
        pytest.fail("revoked merge reached PUT")

    monkeypatch.setattr(github_pr, "merge_pull", before_put)
    response = f.client.post(f.url + "/accept", json={})
    assert response.status_code == 409 and "仓库锁已失效" in response.text
    assert conflict_repo_lock.current(f.workspace) == successor
    assert f.client.get(f.url).json()["session"]["status"] == "failed"


def test_release_failure_after_merge_keeps_merged_state(flow, monkeypatch):
    f = flow
    _verified(f.client, f.sid, f.root, f.remote)
    monkeypatch.setattr(github_pr, "merge_pull", lambda *a, **k: {"merged": True})

    def reject(*args):
        raise conflict_repo_lock.LockError("模拟远端拒绝删除", 502)

    with monkeypatch.context() as patch:
        patch.setattr(conflict_repo_lock, "release_after_merge", reject)
        response = f.client.post(f.url + "/accept", json={})
        assert response.status_code == 502 and "PR 已合并" in response.text
    monkeypatch.setattr(conflict_lease, "TIMEOUT", 0)
    lock = f.client.get(f.url + "/lock").json()["lock"]
    action = dict(actor="A", reason="重试释放", confirm=True, oid=lock["oid"])
    state = f.client.post(f.url + "/lock/release", json=action).json()["session"]
    assert state["pr_state"] == "merged" and state["status"] == "completed"
    assert not conflict_repo_lock.current(f.workspace)
