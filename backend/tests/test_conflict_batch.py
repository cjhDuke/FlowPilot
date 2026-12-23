from types import SimpleNamespace

import pytest

import conflict_agent as ca
from test_conflict_resolution import (
    _advance_base, _client, _remote_batch_fixture, _repo, _requirement, requirement_lock_remote,
)


API = "/api/workbench/conflict-agents"


@pytest.fixture
def batch(tmp_path_factory, monkeypatch):
    path = tmp_path_factory.mktemp("batch")
    client = _client(path)
    root, _, pulls, sha = _remote_batch_fixture(client, path, monkeypatch, numbers=(7, 8))
    jobs, merged = [], []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw["runner"])
    for pull in pulls:
        pull.update(mergeable=True, mergeable_state="clean")
    monkeypatch.setattr(ca.github_pr, "get_pull", lambda db, n, **kw: {"pull": pulls[n - 7]})
    monkeypatch.setattr(ca, "run_cli_harness", lambda **kw: pytest.fail("无冲突不应调用 Agent"))

    def merge(db, n, body, *, conflict_guard, conflict_repo):
        conflict_guard()
        assert body.expected_sha == sha
        merged.append(n)
        return {"merged": True, "worktree_cleanup": {"deleted": False}}

    monkeypatch.setattr(ca.github_pr, "merge_pull", merge)
    result = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [7, 8], "merge_mode": "auto",
    })
    assert result.status_code == 202, result.text
    data = result.json()
    sid = data["session_id"]
    url = API + "/batches/" + data["batch"]["id"]

    def action(name):
        res = client.post(url + "/" + name)
        assert res.status_code == 200, res.text
        return res.json()["batch"]["status"]

    def detail():
        return client.get(API + "/sessions/" + sid).json()

    return SimpleNamespace(jobs=jobs, merged=merged, detail=detail, action=action, pulls=pulls)


def passed(session, report, **kw):
    tree = ca.triage._git(session["worktree_path"], "write-tree").strip()
    report.update(status="passed", tree=tree, summary="通过", tests=[
        {"file": "test.py", "status": "passed", "failures": []},
    ])
    kw["event"]("验证完成", report["summary"])
    return tree


@pytest.mark.parametrize("test", [
    {"status": "deferred", "failures": [{"kind": "related"}]},
    {"status": "passed", "timed_out": True},
    {"status": "blocked"}, {"status": "skipped"}, {"status": "deferred", "failures": []},
    {"status": "deferred", "failures": [{"kind": "unknown"}]},
])
def test_invalid_results_never_auto_merge(test):
    report = {"status": "passed", "tree": "abc",
              "tests": [{"status": "passed"}, dict(test, file="unverified.py")]}
    with pytest.raises(RuntimeError, match="unverified"):
        ca._require_auto_tests(report)


def test_manual_feedback_runs_agent_even_without_new_conflicts(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, _, _, _ = _remote_batch_fixture(client, tmp_path, monkeypatch)
    jobs, prompts = [], []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw["runner"])
    monkeypatch.setattr(ca.triage, "verify", passed)
    monkeypatch.setattr(ca, "_build_env_overrides", lambda *a: {})

    def agent(**kw):
        prompts.append(kw["prompt"])
        return SimpleNamespace(ok=True, text="已复核", status="completed", error="")

    monkeypatch.setattr(ca, "run_cli_harness", agent)
    created = client.post(API + "/batches", json={"repo": str(root), "pr_numbers": [7]})
    url = API + "/sessions/" + created.json()["session_id"]
    jobs.pop()()
    assert client.get(url).json()["session"]["status"] == "awaiting_acceptance"
    assert not prompts
    client.post(url + "/run", json={"instruction": "保留搜索入口"}).raise_for_status()
    jobs.pop()()
    assert len(prompts) == 1 and "保留搜索入口" in prompts[0]
    assert client.get(url).json()["session"]["status"] == "awaiting_acceptance"


def test_verified_baseline_failure_does_not_block():
    ca._require_auto_tests({"status": "passed", "tree": "abc", "tests": [
        {"file": "old.py", "status": "deferred", "baseline": "failed",
         "failures": [{"kind": "related"}]},
    ]})


def test_merge_retry_keeps_verified_candidate(batch, monkeypatch):
    monkeypatch.setattr(ca.triage, "verify", passed)
    batch.pulls[0]["mergeable_state"] = "blocked"
    batch.jobs.pop()()
    assert "blocked" in batch.detail()["session"]["last_error"]
    batch.pulls[0]["mergeable_state"] = "clean"
    monkeypatch.setattr(ca.triage, "verify", lambda *a, **kw: pytest.fail("不应重复验证相同提交"))
    assert batch.action("retry") == "processing"
    batch.jobs.pop()()
    assert batch.merged == [7], batch.detail()


def test_auto_advance_then_skip_missing_tests(batch, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(ca.triage, "verify", passed)
        batch.jobs.pop()()
    assert batch.merged == [7], batch.detail()
    batch.jobs.pop()()
    assert batch.detail()["session"]["batch"]["status"] == "failed"
    assert batch.action("skip") == "completed"
    assert [r["status"] for r in batch.detail()["batch_summary"]] == ["merged", "skipped"]
    assert batch.merged == [7]


def test_pause_resume_retry_and_terminate(batch, monkeypatch):
    assert batch.action("pause") == "paused"
    batch.jobs.pop()()
    assert batch.action("resume") == "processing"
    batch.jobs.pop()()
    assert "人工确认" in batch.detail()["session"]["last_error"]
    monkeypatch.setattr(ca.triage, "verify", passed)
    batch.pulls[0]["mergeable_state"] = "blocked"
    assert batch.action("retry") == "processing"
    batch.jobs.pop()()
    assert "blocked" in batch.detail()["session"]["last_error"]
    assert batch.action("terminate") == "terminated"
    assert not batch.jobs and not batch.merged


def test_auto_failure_stops_after_two_repairs(batch, monkeypatch):
    calls = []

    def fail(session, report, **kw):
        report.update(status="failed", tests=[{"file": "case.py", "status": "failed",
                      "failures": [{"kind": "new", "case": "test_x", "detail": "oops", "id": "1"}]}])
        raise RuntimeError("新增失败")

    def repair(**kw):
        calls.append(kw["prompt"])
        return SimpleNamespace(ok=True, status="completed", text="修复", error="")

    monkeypatch.setattr(ca.triage, "verify", fail)
    monkeypatch.setattr(ca, "run_cli_harness", repair)
    monkeypatch.setattr(ca, "_build_env_overrides", lambda *a: {})
    batch.jobs.pop()()
    assert len(calls) == 2, batch.detail()
    assert all("test_x" in prompt and "禁止暂存" in prompt for prompt in calls)
    assert batch.detail()["session"]["last_error"] == "新增失败"
    assert not batch.merged and not batch.jobs


def test_main_change_requeues_fresh_verification(batch, monkeypatch):
    monkeypatch.setattr(ca.triage, "verify", passed)
    current = ca.conflict_repo_lock.current

    def drift(workspace, ref=ca.conflict_repo_lock.REF):
        return "a" * 40 if ref == "refs/heads/main" else current(workspace, ref)

    with monkeypatch.context() as patch:
        patch.setattr(ca.conflict_repo_lock, "current", drift)
        batch.jobs.pop()()
    assert not batch.merged and batch.jobs, batch.detail()
    assert batch.detail()["session"]["status"] == "queued"
    batch.jobs.pop()()
    assert batch.merged == [7], batch.detail()
    batch.action("terminate")
    batch.jobs.pop()()
    assert batch.detail()["session"]["batch"]["status"] == "terminated"


def test_expired_thread_restores_context_once(tmp_path, monkeypatch, requirement_lock_remote):
    client = _client(tmp_path)
    root, wt = _repo(tmp_path)
    _advance_base(root)
    req = _requirement(client, root, wt)
    sid = client.post(f"{API}/from-requirement/{req}").json()["session"]["id"]
    client.app.state.workbench_scheduler.enqueue = lambda **kw: kw["runner"]()
    monkeypatch.setattr(ca, "_build_env_overrides", lambda *a: {})
    calls = []

    def cli(**kw):
        calls.append(kw)
        message = ["服务中断", "thread not found", "真实错误"][len(calls) - 1]
        return SimpleNamespace(ok=False, status="failed", error=message, text="",
                               metadata={"external_session_id": "old" if len(calls) == 1 else ""})

    monkeypatch.setattr(ca, "run_cli_harness", cli)
    url = f"{API}/sessions/{sid}"
    for _ in range(2):
        client.post(url + "/run", json={"cli_id": "codex"}).raise_for_status()
    assert [call["resume_session_id"] for call in calls] == ["", "old", ""]
    assert "滚动工作记忆" in calls[-1]["prompt"]
    session = client.get(url).json()["session"]
    assert session["last_error"] == "真实错误" and not session["external_session_id"]
