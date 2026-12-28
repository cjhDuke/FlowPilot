import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import check_runner
import conflict_agent as ca
import main_agents
from test_conflict_resolution import (
    _advance_base, _client, _remote_batch_fixture, _repo, _requirement, requirement_lock_remote,
)


API = "/api/workbench/conflict-agents"


@pytest.fixture(scope="session", autouse=True)
def _leave_pytest_temps_removable(tmp_path_factory):
    yield
    if os.name == "nt":
        check_runner._make_tree_writable(tmp_path_factory.getbasetemp())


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
        "parallel_prepare": True,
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

    return SimpleNamespace(
        jobs=jobs, merged=merged, detail=detail, action=action, pulls=pulls,
        client=client, sid=sid,
    )


def _ordered_batch_env(tmp_path_factory, monkeypatch, numbers, label="order"):
    path = tmp_path_factory.mktemp(label)
    client = _client(path)
    monkeypatch.setattr(ca, "_ACTIVE_RUNS", {})
    root, _, pulls, _ = _remote_batch_fixture(client, path, monkeypatch, numbers=numbers)
    jobs = []
    client.app.state.workbench_scheduler.enqueue = (
        lambda **kw: jobs.append(kw) or {"id": "queued"}
    )
    return SimpleNamespace(client=client, root=root, pulls=pulls, jobs=jobs)


def _prioritize(env, batch_id, pr_number, expected_current_session_id):
    return env.client.post(
        API + f"/batches/{batch_id}/pulls/{pr_number}/priority",
        json={"expected_current_session_id": expected_current_session_id},
    )


def passed(session, report, **kw):
    tree = ca.triage._git(session["worktree_path"], "write-tree").strip()
    report.update(status="passed", tree=tree, planned=1, summary="通过", tests=[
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


def test_only_rule_skip_without_frozen_items_can_pass_batch_gate():
    report = {"tree": "t", "head": "h", "status": "skipped", "conflicts": []}
    with pytest.raises(RuntimeError):
        ca._require_auto_tests(report)
    report["selection_source"] = "rule_skip"
    ca._require_auto_tests(report)
    with pytest.raises(RuntimeError):
        ca._require_auto_tests(dict(report, required_case_ids=["test.py::test_kept"]))


def test_pending_ci_rechecks_head_and_guard_without_waiting_for_approval(monkeypatch):
    seen = []
    session = {"id": "s", "repo_root": "."}
    pull = {"state": "open", "head": {"sha": "sha"}, "mergeable_state": "blocked"}
    pending = {"pull": pull, "checks": {"state": "pending", "runs": [{"state": "pending"}]}}
    ready = {"pull": dict(pull, mergeable_state="clean")}
    monkeypatch.setattr(ca.time, "sleep", lambda *_: None)
    monkeypatch.setattr(ca, "_check_batch_active", lambda *args, **kw: None)
    monkeypatch.setattr(ca, "_add_event", lambda *args: seen.append(args[3]))
    monkeypatch.setattr(ca.github_pr, "get_pull_checks", lambda *a, **kw: {"pull": pull})
    monkeypatch.setattr(ca.github_pr, "get_pull", lambda *a, **kw: ready)
    def wait(data):
        return ca._wait_pending_checks(None, session, 7, "sha", data, lambda: seen.append("guard"))
    assert wait({"pull": pull}) == {"pull": pull}
    assert not seen
    assert wait(pending) is ready
    assert seen == ["等待 GitHub CI", "guard"]
    monkeypatch.setattr(ca.github_pr, "get_pull_checks", lambda *a, **kw: {"pull": dict(pull, head={"sha": "new"})})
    with pytest.raises(ca._VersionChanged):
        wait(pending)


def test_every_required_case_must_finish_before_auto_merge():
    report = {
        "status": "passed",
        "tree": "abc",
        "planned_cases": 2,
        "tests": [{
            "file": "test_sample.py",
            "status": "passed",
            "cases": [
                {"id": "test_sample.py::one", "name": "one",
                 "status": "passed", "required": True},
                {"id": "test_sample.py::two", "name": "two",
                 "status": "pending", "required": True},
            ],
        }],
    }
    with pytest.raises(RuntimeError, match="尚未完成必跑验证"):
        ca._require_auto_tests(report)


def test_required_case_cannot_disappear_from_verification_result():
    report = {
        "status": "passed",
        "tree": "abc",
        "planned_cases": 2,
        "required_case_ids": [
            "test_sample.py::one", "test_sample.py::two",
        ],
        "tests": [{
            "file": "test_sample.py",
            "status": "passed",
            "cases": [{
                "id": "test_sample.py::one", "name": "one",
                "status": "passed", "required": True,
            }],
        }],
    }
    with pytest.raises(RuntimeError, match="删除或改名"):
        ca._require_auto_tests(report)


def test_explicit_full_run_reuses_validated_plan_on_clean_and_conflicting_merges():
    report = {"status": "passed", "conflicts": [], "validated_selection": {"summary": "接口验证"}}
    pending = [{"content": "请再跑一遍全量测试"}]
    assert ca._only_full_test_requests(report, pending)
    assert not ca._only_full_test_requests(report, pending + [{"content": "还需要修改接口"}])
    assert not ca._only_full_test_requests(report, [{"content": "改好以后跑全量测试"}])
    assert ca._only_full_test_requests(dict(report, conflicts=["core.py"]), pending)
    assert ca._only_full_test_requests(dict(report, status="failed"), pending)
    assert not ca._only_full_test_requests({}, pending)


def test_live_commands_count_completed_without_publishing_command(monkeypatch):
    state = {}
    monkeypatch.setitem(ca._ACTIVE_RUNS, "test-live", state)
    events = []
    with ca._live_turn("test-live", events, "只读选测") as capture:
        for phase in ("started", "completed", "started"):
            capture({"kind": "command", "detail": "private command", "data": {"phase": phase}})
        assert state["live"]["completed_commands"] == 1
        assert "private command" not in str(state["live"])
        assert all(item["_captured_at"] for item in events)
    assert "live" not in state


def test_manual_feedback_runs_agent_even_without_new_conflicts(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, _, _, _ = _remote_batch_fixture(client, tmp_path, monkeypatch)
    jobs, calls = [], []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw["runner"])
    monkeypatch.setattr(ca.triage, "verify", passed)
    monkeypatch.setattr(ca, "_build_env_overrides", lambda *a: {})

    def agent(**kw):
        calls.append(kw)
        assert kw["timeout"] is None
        kw["on_event"]({"kind": "text", "title": "模型消息", "detail": "检查搜索入口"})
        kw["on_event"]({"kind": "command", "title": "命令开始", "detail": "git status"})
        live = client.get(url).json()["session"]["live"]
        assert live["text"] == "检查搜索入口" and live["activity"] == "执行命令"
        assert "git status" not in str(live)
        return SimpleNamespace(ok=True, text="已复核", status="completed", error="")

    monkeypatch.setattr(ca, "run_cli_harness", agent)
    created = client.post(API + "/batches", json={"repo": str(root), "pr_numbers": [7]})
    url = API + "/sessions/" + created.json()["session_id"]
    jobs.pop()()
    assert client.get(url).json()["session"]["status"] == "awaiting_acceptance"
    assert not calls
    session = client.get(url).json()["session"]
    with client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_conflict_session SET external_session_id=?,external_session_cli=? WHERE id=?",
            (
                "thread-manual",
                f"codex|old-model|high|{session['worktree_path']}|third_party|custom",
                session["id"],
            ),
        )
        conn.commit()
    client.post(url + "/run", json={"instruction": "保留搜索入口"}).raise_for_status()
    jobs.pop()()
    assert len(calls) == 1
    assert calls[0]["resume_session_id"] == "thread-manual"
    prompt = calls[0]["prompt"]
    assert "保留搜索入口" in prompt and "最新工作区快照" in prompt
    assert "PR 完整功能描述" not in prompt and "滚动工作记忆" not in prompt
    detail = client.get(url).json()
    assert detail["session"]["status"] == "awaiting_acceptance"
    assert "live" not in detail["session"]
    assert [message["content"] for message in detail["messages"] if message["role"] == "assistant"] == ["已复核"]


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

    def missing_tests(session, report, **kw):
        report.update(
            status="manual",
            summary="无关联自动化测试，需人工确认",
            tests=[{
                "file": "test_missing.py", "status": "skipped",
                "reason": "无关联测试",
            }],
        )
        raise RuntimeError(report["summary"])

    monkeypatch.setattr(ca.triage, "verify", missing_tests)
    batch.jobs.pop()()
    assert batch.detail()["session"]["batch"]["status"] == "failed"
    assert batch.action("skip") == "completed"
    assert [r["status"] for r in batch.detail()["batch_summary"]] == ["merged", "skipped"]
    assert batch.merged == [7]


def test_pause_resume_retry_and_terminate(batch, monkeypatch):
    # The fixture changes only documentation, which normally passes by rule.
    # Inject a real blocking state for the retry transition under test.
    def blocked(session, report, **kw):
        report.update(status="blocked", summary="验证环境受阻", tests=[])
        raise RuntimeError(report["summary"])

    monkeypatch.setattr(ca.triage, "verify", blocked)
    assert batch.action("pause") == "paused"
    batch.jobs.pop()()
    assert batch.action("resume") == "processing"
    batch.jobs.pop()()
    assert "验证环境受阻" in batch.detail()["session"]["last_error"]
    monkeypatch.setattr(ca.triage, "verify", passed)
    batch.pulls[0]["mergeable_state"] = "blocked"
    assert batch.action("retry") == "processing"
    batch.jobs.pop()()
    assert "blocked" in batch.detail()["session"]["last_error"]
    assert batch.action("terminate") == "terminated"
    assert not batch.jobs and not batch.merged


def test_test_failures_and_blockers_are_repairable_but_environment_stops_are_not():
    assert ca._repairable({
        "status": "failed",
        "tests": [{"file": "case.py", "status": "failed", "failures": []}],
    })
    assert ca._repairable({
        "status": "manual",
        "tests": [{
            "file": "case.py", "status": "blocked", "timed_out": True,
            "reason": "重试后仍超时",
        }],
    })
    assert not ca._repairable({
        "status": "blocked",
        "tests": [],
        "summary": "项目测试配置无效",
    })
    assert not ca._repairable({
        "status": "manual",
        "tests": [{"file": "case.py", "status": "skipped", "reason": "无关联测试"}],
    })


def test_unchanged_repair_does_not_blindly_retry_and_records_followup(batch, monkeypatch):
    calls = []

    def fail(session, report, **kw):
        report.update(status="failed", tests=[{"file": "case.py", "status": "failed",
                      "failures": [{"kind": "new", "case": "test_x", "detail": "oops", "id": "1"}]}])
        raise RuntimeError("新增失败")

    def repair(**kw):
        calls.append(kw)
        with batch.client.app.state.connect() as conn:
            conn.execute(
                "INSERT INTO wb_conflict_event(id,session_id,kind,title,detail,data,created) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    main_agents.conflict_delivery_event_id(kw["turn_message_id"]),
                    batch.sid, "delivery_request", "请求交付验收", "修复完成",
                    "{}", "2026-01-01T00:00:00Z",
                ),
            )
            conn.commit()
        return SimpleNamespace(ok=True, status="completed", text="修复", error="")

    with batch.client.app.state.connect() as conn:
        worktree = conn.execute(
            "SELECT worktree_path FROM wb_conflict_session WHERE id=?", (batch.sid,),
        ).fetchone()[0]
        conn.execute(
            "UPDATE wb_conflict_session SET external_session_id=?,external_session_cli=? WHERE id=?",
            ("thread-before-auto-repair", f"codex|{worktree}", batch.sid),
        )
        conn.commit()
    monkeypatch.setattr(ca.triage, "verify", fail)
    monkeypatch.setattr(ca, "run_cli_harness", repair)
    monkeypatch.setattr(ca, "_build_env_overrides", lambda *a: {})
    batch.jobs.pop()()
    assert len(calls) == 1, batch.detail()
    state = batch.detail()["triage"]["recovery"]
    assert not state.get("stalled")
    assert all(call["timeout"] is None for call in calls)
    messages = [msg["content"] for msg in batch.detail()["messages"]]
    assert any("第 1/8 次修复" in content and "test_x" in content
               for content in messages), messages
    assert "test_x" in calls[-1]["prompt"] and "禁止暂存" in calls[-1]["prompt"]
    assert "未修改工作树" in batch.detail()["session"]["last_error"]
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


def test_retry_after_main_change_preserves_dirty_worktree(batch, monkeypatch):
    verified_bases = []

    def failed_verification(session, report, **kw):
        worktree = Path(session["worktree_path"])
        (worktree / "partial-fix.txt").write_text("kept\n", encoding="utf-8")
        ca.triage._git(worktree, "add", "partial-fix.txt")
        report.update(
            status="failed",
            selection_error="模拟构建失败",
            tree=ca.triage._git(worktree, "write-tree").strip(),
            summary="构建失败",
            tests=[],
        )
        raise RuntimeError("构建失败")

    monkeypatch.setattr(ca.triage, "verify", failed_verification)
    batch.jobs.pop()()
    assert not batch.merged and "构建失败" in batch.detail()["session"]["last_error"]
    with batch.client.app.state.connect() as conn:
        repo_root, worktree_path = conn.execute(
            "SELECT repo_root,worktree_path FROM wb_conflict_session WHERE id=?",
            (batch.sid,),
        ).fetchone()
    root = Path(repo_root)
    (root / "main-update.txt").write_text("main moved\n", encoding="utf-8")
    ca.triage._git(root, "add", "main-update.txt")
    ca.triage._git(root, "commit", "-m", "advance main")
    ca.triage._git(root, "push", "upstream", "main")
    new_base = ca.triage._git(root, "rev-parse", "main").strip()

    def verify(session, report, **kw):
        verified_bases.append(report["base"])
        worktree = Path(session["worktree_path"])
        assert (worktree / "partial-fix.txt").read_text(encoding="utf-8") == "kept\n"
        assert ca.triage._git(worktree, "show", "HEAD:partial-fix.txt") == "kept\n"
        tree = ca.triage._git(worktree, "write-tree").strip()
        report.update(
            status="passed",
            tree=tree,
            summary="通过",
            tests=[{"file": "test.py", "status": "passed", "failures": []}],
        )
        kw["event"]("验证完成", report["summary"])
        return tree

    def publish(conn, session, guard):
        guard()
        tip = ca._check_workspace(session, allow_untracked=True)
        number = session["pr_number"]
        batch.pulls[number - 7]["head"]["sha"] = tip
        conn.execute(
            "UPDATE wb_conflict_session SET pr_head_sha=?,updated=? WHERE id=?",
            (tip, ca._now(), session["id"]),
        )
        conn.commit()
        return tip

    def merge(conn, number, body, *, conflict_guard, conflict_repo):
        conflict_guard()
        assert body.expected_sha == batch.pulls[number - 7]["head"]["sha"]
        batch.merged.append(number)
        return {"merged": True, "worktree_cleanup": {"deleted": False}}

    monkeypatch.setattr(ca.triage, "verify", verify)
    monkeypatch.setattr(ca, "_publish_remote_resolution", publish)
    monkeypatch.setattr(ca.github_pr, "merge_pull", merge)
    assert batch.action("retry") == "processing"
    batch.jobs.pop()()
    assert batch.jobs
    batch.jobs.pop()()
    assert verified_bases == [new_base], batch.detail()
    assert batch.merged == [7], batch.detail()
    assert Path(worktree_path).is_dir()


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
    assert "滚动工作记忆" not in calls[1]["prompt"]
    assert "PR 完整功能描述" not in calls[1]["prompt"]
    assert "最新工作区快照" in calls[1]["prompt"]
    assert "滚动工作记忆" in calls[-1]["prompt"]
    payload = client.get(url).json()
    session = payload["session"]
    assert session["last_error"] == "真实错误" and not session["external_session_id"]
    fallback_messages = [
        message for message in payload["messages"]
        if json.loads(message["metadata"] or "{}").get("event") == "session_resume_fallback"
    ]
    assert len(fallback_messages) == 1
    assert "无法恢复" in fallback_messages[0]["content"]
    assert any(event["title"] == "原会话无法恢复，回退完整上下文重试"
               for event in payload["events"])


def test_external_session_matches_cli_and_worktree_only():
    worktree = r"D:\repo\worktree"
    assert ca._external_session_matches("codex|" + worktree, "codex", worktree)
    assert ca._external_session_matches(
        f"codex|old-model|high|{worktree}|third_party|custom", "codex", worktree,
    )
    assert not ca._external_session_matches("claude|" + worktree, "codex", worktree)
    assert not ca._external_session_matches("codex|other", "codex", worktree)


@pytest.mark.parametrize("executor", ["codex", "claude", "opencode"])
def test_running_followup_is_queued_and_consumed_in_same_session(
    tmp_path, monkeypatch, requirement_lock_remote, executor,
):
    client = _client(tmp_path)
    root, worktree = _repo(tmp_path)
    _advance_base(root)
    requirement = _requirement(client, root, worktree)
    sid = client.post(f"{API}/from-requirement/{requirement}").json()["session"]["id"]
    url = f"{API}/sessions/{sid}"
    jobs, calls = [], []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw["runner"])
    monkeypatch.setattr(ca, "_build_env_overrides", lambda *a: {})

    def stop_after_agent(*args, **kwargs):
        raise RuntimeError("停止测试")

    def cli(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(
            ok=True, status="completed", text=f"完成-{len(calls)}", error="",
            metadata={"external_session_id": "thread-1"},
        )

    monkeypatch.setattr(ca.triage, "verify", stop_after_agent)
    monkeypatch.setattr(ca, "run_cli_harness", cli)
    first = client.post(url + "/run", json={"instruction": "先处理", "cli_id": executor})
    assert first.status_code == 202, first.text
    assert first.json()["status"] == "queued"
    with ca._ACTIVE_LOCK:
        ca._ACTIVE_RUNS[sid]["accepting_followups"] = False
    progress = client.post(url + "/run", json={"instruction": "还在进行吗？"})
    assert "排队中" in progress.json()["progress_reply"]
    assert progress.json()["pending_messages"] == []
    assert len(jobs) == 1 and not calls
    assert not ca._progress_query("进度如何？顺便补跑全量测试")
    keep = client.post(url + "/run", json={"instruction": "继续"})
    assert keep.status_code == 202 and keep.json()["progress_reply"]
    assert keep.json()["pending_messages"] == [] and len(jobs) == 1
    closing = client.post(url + "/run", json={"instruction": "收尾时消息"})
    assert closing.status_code == 409
    assert client.get(url).json()["session"]["pending_messages"] == []
    with ca._ACTIVE_LOCK:
        ca._ACTIVE_RUNS[sid]["accepting_followups"] = True
    follow = client.post(url + "/run", json={"instruction": "运行中补充"})
    assert follow.status_code == 202, follow.text
    assert follow.json()["followup"] is True
    assert [item["content"] for item in follow.json()["pending_messages"]] == ["运行中补充"]
    assert client.get(url).json()["session"]["pending_messages"][0]["content"] == "运行中补充"
    jobs.pop()()
    assert len(calls) == 2
    assert all(call["executor_id"] == executor and call["mode"] == "code" for call in calls)
    assert calls[0]["resume_session_id"] == ""
    assert "先处理" in calls[0]["prompt"] and "PR 完整功能描述" in calls[0]["prompt"]
    assert calls[1]["resume_session_id"] == "thread-1"
    assert "运行中补充" in calls[1]["prompt"] and "最新工作区快照" in calls[1]["prompt"]
    assert "PR 完整功能描述" not in calls[1]["prompt"]
    assert "滚动工作记忆" not in calls[1]["prompt"]
    detail = client.get(url).json()
    assert detail["session"]["pending_messages"] == []
    follow_messages = [
        message for message in detail["messages"] if "运行中补充" in message["content"]
    ]
    assert len(follow_messages) == 1
    assert json.loads(follow_messages[0]["metadata"])["event"] == "followup"
    assert any(event["title"] == "应用运行中补充消息" for event in detail["events"])


def test_terminate_during_verification_releases_before_worker_returns(batch, monkeypatch):
    checked = []
    calls = 0

    def lock_held():
        with batch.client.app.state.connect() as conn:
            row = conn.execute(
                "SELECT repo_lock_held FROM wb_conflict_session WHERE id=?",
                (batch.sid,),
            ).fetchone()
            return bool(row and row[0])

    def verify(session, report, **kw):
        nonlocal calls
        calls += 1
        assert lock_held()
        if calls == 1:
            assert batch.action("terminate") == "terminated"
            checked.append(lock_held())
        return passed(session, report, **kw)

    monkeypatch.setattr(ca.triage, "verify", verify)
    batch.jobs.pop(0)()
    assert checked == [0]
    assert not batch.merged
    detail = batch.detail()
    assert detail["session"]["status"] == "cancelled"
    assert detail["session"]["turn_claimed"] == 0
    assert batch.action("resume") == "processing"
    assert len(batch.jobs) == 1
    batch.jobs.pop(0)()
    assert batch.merged == [7]


def test_service_shutdown_during_verification_persists_checkpoint(batch, monkeypatch):
    reason = "验证因服务关闭中断，已保存断点，重启后可继续。"

    def verify(session, report, **kw):
        tree = ca.triage._git(Path(session["worktree_path"]), "write-tree").strip()
        report.update(
            status="manual", summary=reason, tree=tree, resolved=True,
            tests=[{
                "file": "pytest", "status": "blocked", "interrupted": True,
                "blocked_kind": "interrupted", "baseline": "not_run",
                "failures": [],
                "passed_cases": ["backend/tests/test_a.py::test_a"],
                "checkpoint_tree": tree, "reason": reason,
            }],
        )
        ca.shutdown()
        raise ca.conflict_checks.VerificationInterrupted(reason)

    monkeypatch.setattr(ca.triage, "verify", verify)
    batch.jobs.pop(0)()
    with batch.client.app.state.connect() as conn:
        repo = conn.execute(
            "SELECT repo_root FROM wb_conflict_session WHERE id=?", (batch.sid,),
        ).fetchone()[0]
        saved = ca.triage.load(conn, batch.sid, repo)
        session = ca._session(conn, batch.sid)
        events = [
            dict(row) for row in conn.execute(
                "SELECT title FROM wb_conflict_event WHERE session_id=? ORDER BY rowid",
                (batch.sid,),
            )
        ]

    assert saved is not None, session.get("last_error") or session.get("status")
    assert saved["status"] == "manual"
    entry = saved["tests"][0]
    assert entry["status"] == "blocked" and entry["interrupted"] is True
    assert entry["baseline"] == "not_run"
    assert entry["passed_cases"] == ["backend/tests/test_a.py::test_a"]
    assert any(event["title"] == "验证中断，已保存断点" for event in events)


def test_new_batch_orders_unsorted_pr_numbers_by_number(tmp_path_factory, monkeypatch):
    env = _ordered_batch_env(tmp_path_factory, monkeypatch, (9, 7, 8), "order-new")

    response = env.client.post(API + "/batches", json={
        "repo": str(env.root), "pr_numbers": [9, 7, 8],
    })
    assert response.status_code == 202, response.text
    data = response.json()
    sessions = data["sessions"]

    assert [item["pr_number"] for item in sessions] == [7, 8, 9]
    assert [item["batch_order"] for item in sessions] == [1, 2, 3]
    assert [item["batch_position"] for item in sessions] == [1, 2, 3]
    assert [item["batch_total"] for item in sessions] == [3, 3, 3]
    assert data["session_id"] == sessions[0]["id"]

    listed = env.client.get(API + "/sessions").json()["sessions"]
    assert [item["pr_number"] for item in listed] == [7, 8, 9]
    assert [item["batch_position"] for item in listed] == [1, 2, 3]


def test_append_smaller_pr_keeps_current_and_sorts_pending(tmp_path_factory, monkeypatch):
    env = _ordered_batch_env(tmp_path_factory, monkeypatch, (5, 7, 8), "order-append")
    created = env.client.post(API + "/batches", json={
        "repo": str(env.root), "pr_numbers": [7, 8],
    }).json()
    batch_id = created["batch"]["id"]
    current_id = created["session_id"]
    with env.client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_conflict_session SET status='running',turn_claimed=1 WHERE id=?",
            (current_id,),
        )
        conn.commit()

    response = env.client.post(
        API + f"/batches/{batch_id}/pulls", json={"pr_numbers": [5]},
    )
    assert response.status_code == 202, response.text
    data = response.json()
    sessions = data["sessions"]

    assert data["session_id"] == current_id
    assert data["batch"]["current_session_id"] == current_id
    assert [item["pr_number"] for item in sessions] == [7, 5, 8]
    assert [item["batch_order"] for item in sessions] == [1, 2, 3]
    assert [item["batch_position"] for item in sessions] == [1, 2, 3]

    listed = env.client.get(API + "/sessions").json()["sessions"]
    assert [item["pr_number"] for item in listed] == [5, 7, 8]
    assert {item["pr_number"]: item["batch_position"] for item in listed} == {
        5: 2, 7: 1, 8: 3,
    }


def test_auto_discovery_sorts_pending_after_history(tmp_path_factory, monkeypatch):
    env = _ordered_batch_env(tmp_path_factory, monkeypatch, (8,), "order-discover")
    created = env.client.post(API + "/batches", json={
        "repo": str(env.root), "pr_numbers": [8], "watch_new_prs": True,
    })
    assert created.status_code == 202, created.text
    batch_id = created.json()["batch"]["id"]
    with env.client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_conflict_session SET status='merged',pr_state='merged' "
            "WHERE batch_id=? AND pr_number=8",
            (batch_id,),
        )
        conn.execute(
            "UPDATE wb_conflict_batch SET status='watching',current_session_id='' WHERE id=?",
            (batch_id,),
        )
        conn.commit()

    for number in (6, 5):
        pull = dict(env.pulls[0])
        pull.update(
            number=number,
            title=f"Remote PR {number}",
            html_url=f"https://github.test/pull/{number}",
            base=dict(pull["base"]),
            head={**pull["head"], "ref": f"feature/remote-{number}"},
        )
        env.pulls.append(pull)

    scanned = env.client.post(API + "/dispatch/scan", json={"repo": str(env.root)})
    assert scanned.status_code == 200, scanned.text
    with env.client.app.state.connect() as conn:
        rows = conn.execute(
            "SELECT pr_number,batch_order FROM wb_conflict_session "
            "WHERE batch_id=? ORDER BY batch_order",
            (batch_id,),
        ).fetchall()
    assert [(row[0], row[1]) for row in rows] == [(8, 1), (5, 2), (6, 3)]

    listed = env.client.get(API + "/sessions").json()["sessions"]
    assert [item["pr_number"] for item in listed] == [5, 6, 8]
    assert {item["pr_number"]: item["batch_position"] for item in listed} == {
        8: 1, 5: 2, 6: 3,
    }


def test_sessions_use_effective_order_for_legacy_batches_and_non_pr_rows(
    tmp_path_factory, monkeypatch,
):
    env = _ordered_batch_env(tmp_path_factory, monkeypatch, (7, 8, 9), "order-legacy")
    created = env.client.post(API + "/batches", json={
        "repo": str(env.root), "pr_numbers": [9, 8, 7],
    }).json()
    batch_id = created["batch"]["id"]
    by_pr = {item["pr_number"]: item["id"] for item in created["sessions"]}
    with env.client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_conflict_session SET status='ready',turn_claimed=0 WHERE batch_id=?",
            (batch_id,),
        )
        conn.execute(
            "UPDATE wb_conflict_session SET status='queued' WHERE id=?",
            (by_pr[8],),
        )
        conn.execute(
            "UPDATE wb_conflict_session SET batch_order=CASE pr_number "
            "WHEN 8 THEN 1 WHEN 9 THEN 2 ELSE 3 END WHERE batch_id=?",
            (batch_id,),
        )
        conn.execute(
            "UPDATE wb_conflict_batch SET status='processing',current_session_id=? WHERE id=?",
            (by_pr[8], batch_id),
        )
        conn.execute(
            """INSERT INTO wb_conflict_session(
                   id,requirement_id,source_kind,repo_root,status,created,updated
               ) VALUES(?,?,?,?,?,?,?)""",
            (
                "legacy-non-pr-old", "legacy-non-pr-old", "requirement", str(env.root),
                "ready", "2026-12-20T00:00:00+00:00", "2026-12-20T00:00:00+00:00",
            ),
        )
        conn.execute(
            """INSERT INTO wb_conflict_session(
                   id,requirement_id,source_kind,repo_root,status,created,updated
               ) VALUES(?,?,?,?,?,?,?)""",
            (
                "legacy-non-pr-new", "legacy-non-pr-new", "requirement", str(env.root),
                "ready", "2026-12-21T00:00:00+00:00", "2026-12-21T00:00:00+00:00",
            ),
        )
        conn.commit()

    listed = env.client.get(API + "/sessions").json()["sessions"]
    assert [item["pr_number"] for item in listed] == [7, 8, 9, None, None]
    assert [item["id"] for item in listed[-2:]] == [
        "legacy-non-pr-new", "legacy-non-pr-old",
    ]
    assert {item["pr_number"]: item["batch_position"] for item in listed[:3]} == {
        7: 2, 8: 1, 9: 3,
    }

    with env.client.app.state.connect() as conn:
        ordered = ca._normalize_batch_order(conn, batch_id)
        conn.commit()
        rows = conn.execute(
            "SELECT pr_number,batch_order FROM wb_conflict_session "
            "WHERE batch_id=? ORDER BY batch_order",
            (batch_id,),
        ).fetchall()
    assert ordered == [by_pr[8], by_pr[7], by_pr[9]]
    assert [(row[0], row[1]) for row in rows] == [(8, 1), (7, 2), (9, 3)]


def test_priority_moves_pending_pr_after_current_across_responses(
    tmp_path_factory, monkeypatch,
):
    env = _ordered_batch_env(
        tmp_path_factory, monkeypatch, (7, 8, 9, 10), "priority-order",
    )
    created = env.client.post(API + "/batches", json={
        "repo": str(env.root), "pr_numbers": [7, 8, 9, 10],
    })
    assert created.status_code == 202, created.text
    data = created.json()
    batch_id = data["batch"]["id"]
    current_id = data["session_id"]
    target_id = next(
        item["id"] for item in data["sessions"] if item["pr_number"] == 10
    )

    prioritized = _prioritize(env, batch_id, 10, current_id)
    assert prioritized.status_code == 200, prioritized.text
    result = prioritized.json()

    assert result["prioritized"] is True
    assert result["batch"]["current_session_id"] == current_id
    assert result["session_id"] == current_id
    assert [item["pr_number"] for item in result["sessions"]] == [7, 10, 8, 9]
    assert [item["batch_priority"] for item in result["sessions"]] == [0, 1, 0, 0]
    assert [item["batch_position"] for item in result["sessions"]] == [1, 2, 3, 4]

    summary = env.client.get(API + "/sessions/" + current_id).json()["batch_summary"]
    assert [item["pr_number"] for item in summary] == [7, 10, 8, 9]
    assert [item["batch_priority"] for item in summary] == [0, 1, 0, 0]
    assert [item["batch_position"] for item in summary] == [1, 2, 3, 4]
    assert [item["batch_total"] for item in summary] == [4, 4, 4, 4]
    listed = env.client.get(API + "/sessions").json()["sessions"]
    assert {item["pr_number"]: item["batch_position"] for item in listed} == {
        7: 1, 10: 2, 8: 3, 9: 4,
    }
    assert next(item for item in listed if item["id"] == target_id)["batch_priority"] == 1

    target_detail = env.client.get(API + "/sessions/" + target_id).json()
    priority_events = [
        event for event in target_detail["events"]
        if event["title"] == "已设为下一个处理"
        and event["detail"] == "当前 PR 完成后将优先处理此 PR。"
    ]
    assert len(priority_events) == 1

    repeated = _prioritize(env, batch_id, 10, current_id)
    assert repeated.status_code == 200, repeated.text
    repeated_detail = env.client.get(API + "/sessions/" + target_id).json()
    assert len([
        event for event in repeated_detail["events"]
        if event["title"] == "已设为下一个处理"
    ]) == 1
    assert [
        item["pr_number"] for item in repeated.json()["sessions"]
    ] == [7, 10, 8, 9]


def test_advance_consumes_priority_and_restores_default_pending_order(
    tmp_path_factory, monkeypatch,
):
    env = _ordered_batch_env(
        tmp_path_factory, monkeypatch, (7, 8, 9, 10), "priority-advance",
    )
    created = env.client.post(API + "/batches", json={
        "repo": str(env.root), "pr_numbers": [7, 8, 9, 10],
    }).json()
    batch_id = created["batch"]["id"]
    current_id = created["session_id"]
    by_pr = {item["pr_number"]: item["id"] for item in created["sessions"]}
    assert _prioritize(env, batch_id, 10, current_id).status_code == 200

    with ca._ACTIVE_LOCK:
        ca._ACTIVE_RUNS.pop(current_id, None)
    with env.client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_conflict_session SET status='ready',turn_claimed=0 WHERE id=?",
            (current_id,),
        )
        conn.commit()
    env.jobs.clear()
    skipped = env.client.post(API + f"/batches/{batch_id}/skip")
    assert skipped.status_code == 200, skipped.text
    advanced = skipped.json()
    assert advanced["session_id"] == by_pr[10]
    assert advanced["batch"]["current_session_id"] == by_pr[10]
    assert len(env.jobs) == 1

    with env.client.app.state.connect() as conn:
        rows = conn.execute(
            "SELECT pr_number,batch_priority FROM wb_conflict_session "
            "WHERE batch_id=? ORDER BY batch_order",
            (batch_id,),
        ).fetchall()
    assert [(row[0], row[1]) for row in rows] == [
        (7, 0), (10, 0), (8, 0), (9, 0),
    ]
    summary = env.client.get(API + "/sessions/" + by_pr[10]).json()["batch_summary"]
    assert [item["pr_number"] for item in summary] == [7, 10, 8, 9]

    with ca._ACTIVE_LOCK:
        ca._ACTIVE_RUNS.pop(by_pr[10], None)
    with env.client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_conflict_session SET status='ready',turn_claimed=0 WHERE id=?",
            (by_pr[10],),
        )
        conn.commit()
    next_skipped = env.client.post(API + f"/batches/{batch_id}/skip")
    assert next_skipped.status_code == 200, next_skipped.text
    assert next_skipped.json()["session_id"] == by_pr[8]


def test_append_smaller_pr_keeps_prioritized_target_next(
    tmp_path_factory, monkeypatch,
):
    env = _ordered_batch_env(
        tmp_path_factory, monkeypatch, (5, 7, 8, 9), "priority-append",
    )
    created = env.client.post(API + "/batches", json={
        "repo": str(env.root), "pr_numbers": [7, 8, 9],
    }).json()
    batch_id = created["batch"]["id"]
    current_id = created["session_id"]
    target_id = next(
        item["id"] for item in created["sessions"] if item["pr_number"] == 9
    )
    prioritized = _prioritize(env, batch_id, 9, current_id)
    assert prioritized.status_code == 200, prioritized.text

    appended = env.client.post(
        API + f"/batches/{batch_id}/pulls", json={"pr_numbers": [5]},
    )
    assert appended.status_code == 202, appended.text
    appended_data = appended.json()
    assert appended_data["session_id"] == current_id
    assert [item["pr_number"] for item in appended_data["sessions"]] == [7, 9, 5, 8]
    assert appended_data["sessions"][1]["id"] == target_id
    assert appended_data["sessions"][1]["batch_priority"] == 1
    assert appended_data["sessions"][1]["batch_position"] == 2

    detail = env.client.get(API + "/sessions/" + current_id).json()
    assert [item["pr_number"] for item in detail["batch_summary"]] == [7, 9, 5, 8]
    assert [item["batch_priority"] for item in detail["batch_summary"]] == [0, 1, 0, 0]


def test_priority_rejects_stale_current_and_ineligible_targets(
    tmp_path_factory, monkeypatch,
):
    env = _ordered_batch_env(
        tmp_path_factory, monkeypatch, (7, 8, 9), "priority-invalid",
    )
    created = env.client.post(API + "/batches", json={
        "repo": str(env.root), "pr_numbers": [7, 8, 9],
    }).json()
    batch_id = created["batch"]["id"]
    current_id = created["session_id"]
    by_pr = {item["pr_number"]: item["id"] for item in created["sessions"]}
    target_id = by_pr[8]

    stale = _prioritize(env, batch_id, 8, "stale-current")
    assert stale.status_code == 409, stale.text
    current_target = _prioritize(env, batch_id, 7, current_id)
    assert current_target.status_code == 409, current_target.text
    outside_batch = _prioritize(env, batch_id, 99, current_id)
    assert outside_batch.status_code == 409, outside_batch.text
    missing_batch = _prioritize(env, "missing-batch", 8, current_id)
    assert missing_batch.status_code == 404, missing_batch.text

    with env.client.app.state.connect() as conn:
        original = dict(conn.execute(
            "SELECT * FROM wb_conflict_session WHERE id=?", (target_id,),
        ).fetchone())

    invalid_changes = [
        ("status", "running"),
        ("status", "awaiting_acceptance"),
        ("turn_claimed", 1),
        ("repo_lock_oid", "lock-oid"),
        ("repo_lock_held", 1),
        ("pr_state", "merged"),
        ("archived", 1),
        ("source_kind", "requirement"),
    ]
    for field, value in invalid_changes:
        with env.client.app.state.connect() as conn:
            conn.execute(
                f"UPDATE wb_conflict_session SET {field}=? WHERE id=?",
                (value, target_id),
            )
            conn.commit()
        rejected = _prioritize(env, batch_id, 8, current_id)
        assert rejected.status_code == 409, (field, value, rejected.text)
        with env.client.app.state.connect() as conn:
            conn.execute(
                """UPDATE wb_conflict_session
                   SET source_kind=?,status=?,pr_state=?,archived=?,turn_claimed=?,
                       repo_lock_oid=?,repo_lock_held=?,batch_priority=?
                   WHERE id=?""",
                (
                    original["source_kind"], original["status"], original["pr_state"],
                    original["archived"], original["turn_claimed"],
                    original["repo_lock_oid"], original["repo_lock_held"],
                    original["batch_priority"], target_id,
                ),
            )
            conn.commit()

    for batch_status in ("terminated", "completed"):
        with env.client.app.state.connect() as conn:
            conn.execute(
                "UPDATE wb_conflict_batch SET status=? WHERE id=?",
                (batch_status, batch_id),
            )
            conn.commit()
        rejected = _prioritize(env, batch_id, 8, current_id)
        assert rejected.status_code == 409, rejected.text


def test_watching_batch_without_current_starts_prioritized_target(
    tmp_path_factory, monkeypatch,
):
    env = _ordered_batch_env(
        tmp_path_factory, monkeypatch, (7, 8), "priority-watch",
    )
    created = env.client.post(API + "/batches", json={
        "repo": str(env.root), "pr_numbers": [7, 8], "watch_new_prs": True,
    }).json()
    batch_id = created["batch"]["id"]
    target_id = next(
        item["id"] for item in created["sessions"] if item["pr_number"] == 8
    )
    with ca._ACTIVE_LOCK:
        ca._ACTIVE_RUNS.clear()
    with env.client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_conflict_session "
            "SET status='ready',turn_claimed=0 WHERE batch_id=?",
            (batch_id,),
        )
        conn.execute(
            "UPDATE wb_conflict_batch SET status='watching',current_session_id='' "
            "WHERE id=?",
            (batch_id,),
        )
        conn.commit()
    env.jobs.clear()

    started = _prioritize(env, batch_id, 8, "")
    assert started.status_code == 200, started.text
    result = started.json()
    assert result["prioritized"] is True
    assert result["batch"]["status"] == "processing"
    assert result["batch"]["current_session_id"] == target_id
    assert result["session_id"] == target_id
    assert [item["pr_number"] for item in result["sessions"]] == [8, 7]
    assert [item["batch_priority"] for item in result["sessions"]] == [0, 0]
    assert len(env.jobs) == 1


def test_paused_and_failed_batches_reorder_without_starting(
    tmp_path_factory, monkeypatch,
):
    env = _ordered_batch_env(
        tmp_path_factory, monkeypatch, (7, 8, 9), "priority-no-start",
    )
    created = env.client.post(API + "/batches", json={
        "repo": str(env.root), "pr_numbers": [7, 8, 9],
    }).json()
    batch_id = created["batch"]["id"]
    current_id = created["session_id"]
    target_id = next(
        item["id"] for item in created["sessions"] if item["pr_number"] == 9
    )
    env.jobs.clear()

    for batch_status in ("paused", "failed"):
        with env.client.app.state.connect() as conn:
            conn.execute(
                "UPDATE wb_conflict_batch SET status=? WHERE id=?",
                (batch_status, batch_id),
            )
            conn.commit()
        response = _prioritize(env, batch_id, 9, current_id)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["batch"]["status"] == batch_status
        assert result["batch"]["current_session_id"] == current_id
        assert result["session_id"] == current_id
        assert next(item for item in result["sessions"] if item["id"] == target_id)[
            "batch_priority"
        ] == 1
        assert not env.jobs


def test_batch_priority_column_is_migrated(tmp_path):
    client = _client(tmp_path)
    with client.app.state.connect() as conn:
        assert "batch_priority" in {
            row[1] for row in conn.execute("PRAGMA table_info(wb_conflict_session)")
        }
        conn.execute("ALTER TABLE wb_conflict_session DROP COLUMN batch_priority")
        conn.commit()
        assert "batch_priority" not in {
            row[1] for row in conn.execute("PRAGMA table_info(wb_conflict_session)")
        }
        ca._init(conn)
        conn.commit()
        columns = {
            row[1]: row for row in conn.execute("PRAGMA table_info(wb_conflict_session)")
        }
        assert columns["batch_priority"][3] == 1
        assert columns["batch_priority"][4] == "0"
        conn.execute(
            "INSERT INTO wb_conflict_session(id,requirement_id,created,updated) "
            "VALUES(?,?,?,?)",
            ("migration-check", "migration-check", "2026-12-28T00:00:00+00:00",
             "2026-12-28T00:00:00+00:00"),
        )
        assert conn.execute(
            "SELECT batch_priority FROM wb_conflict_session WHERE id=?",
            ("migration-check",),
        ).fetchone()[0] == 0
