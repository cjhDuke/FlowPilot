import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import check_runner
import conflict_agent as ca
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
    assert len(calls) == 4, batch.detail()
    state = batch.detail()["triage"]["recovery"]
    assert state["stopped"] and state["stalled"] == 4
    assert "独立诊断" in calls[-1]["prompt"]
    assert all(call["timeout"] is None for call in calls)
    messages = [msg["content"] for msg in batch.detail()["messages"]]
    assert any("第 1/8 次修复" in content and "test_x" in content
               for content in messages), messages
    assert all(call["resume_session_id"] == "" for call in calls[-2:])
    assert all(
        "test_x" in call["prompt"] and "禁止暂存" in call["prompt"]
        and "PR 完整功能描述" in call["prompt"] and "滚动工作记忆" in call["prompt"]
        for call in calls[-2:]
    )
    assert batch.detail()["session"]["external_session_id"] == ""
    assert "新增失败" in batch.detail()["session"]["last_error"]
    assert not batch.merged and not batch.jobs
    with batch.client.app.state.connect() as conn:
        cards = conn.execute(
            "SELECT title FROM requirement WHERE title LIKE '修复测试失败%'",
        ).fetchall()
    assert len(cards) == 1 and "test_x" in cards[0][0]


def test_browser_failure_repaired_after_noop_requires_new_tree_and_green_check(batch, monkeypatch):
    trees, prompts, reviews = [], [], []
    command = {"id": "command::npm run smoke", "argv": ["npm", "run", "smoke"],
               "purpose": "smoke", "label": "页面", "reason": "验证页面交互"}

    def plan(path, tree, base, conflicts, select_optional, report):
        trees.append(tree)
        return dict(changed={"remote-feature.txt"}, original=set(), candidate=set(), required=set(),
                    files=[], suites={}, selected=set(), commands=[command], required_cases=[command["id"]],
                    package_scripts={"smoke": "node frontend/ui-smoke.cjs"}, scope="affected_modules",
                    summary="页面交互", limitations=[], coverage=[])

    def run(root, tree, item, description, **kwargs):
        assert item["argv"][-2:] == ["run", "smoke"]
        if tree == trees[-1] and ca.triage._git(root, "show", tree + ":remote-feature.txt").strip() == "updated route":
            return dict(status="passed", reason="验证完成", exit_code=0, output="")
        return dict(status="failed", reason="检查命令退出码非零", exit_code=1,
                    output="waiting for locator('.old-page') to be visible\n"
                           "at check (/tmp/flowpilot-check-12/source/frontend/ui-smoke.cjs:38:13)")

    def repair(**kw):
        if kw["mode"] == "readonly":
            reviews.append(kw["prompt"])
            assert "只读复核冒烟修复" in kw["prompt"]
            manifest = dict(scope="affected_modules", summary="原场景已迁移，断言保留",
                            checks=[dict(command, kind="command")],
                            coverage=[dict(paths=["remote-feature.txt"], checks=["@1"], reason="页面交互")])
            return SimpleNamespace(ok=True, status="completed", error="",
                                   text="<<<FLOWPILOT_TEST_PLAN>>>\n" + json.dumps(manifest)
                                   + "\n<<<END_FLOWPILOT_TEST_PLAN>>>")
        prompts.append(kw["prompt"])
        assert not batch.merged
        if len(prompts) == 2:
            assert "上一轮代码与必跑项均未改变" in prompts[-1]
            assert not kw["resume_session_id"]
            (Path(kw["worktree_path"]) / "remote-feature.txt").write_text("updated route\n")
        return SimpleNamespace(ok=True, status="completed", text="已排查", error="")

    def publish(conn, session, target, expected, tip, guard):
        guard()
        assert expected == batch.pulls[0]["head"]["sha"]
        assert len(trees) == 2
        assert ca.triage._git(session["worktree_path"], "rev-parse", tip + "^{tree}").strip() == trees[-1]
        ca.triage._git(session["repo_root"], "push", "upstream", tip + ":refs/pull/7/head")
        batch.pulls[0]["head"]["sha"] = tip

    def merge(db, number, body, *, conflict_guard, conflict_repo):
        conflict_guard()
        assert body.expected_sha == batch.pulls[0]["head"]["sha"]
        batch.merged.append(number)
        return {"merged": True, "worktree_cleanup": {"deleted": False}}

    monkeypatch.setattr(ca, "_push_verified", publish)
    monkeypatch.setattr(ca.github_pr, "merge_pull", merge)
    monkeypatch.setattr(ca.triage.selection, "build_plan", plan)
    monkeypatch.setattr(check_runner, "run", run)
    monkeypatch.setattr(ca, "run_cli_harness", repair)
    monkeypatch.setattr(ca, "_build_env_overrides", lambda *a: {})
    batch.jobs.pop()()
    assert len(prompts) == 2 and all("迁移到当前等价流程" in p for p in prompts), batch.detail()
    assert len(reviews) == 1
    assert len(trees) == 2 and trees[0] != trees[1]
    assert batch.merged == [7], batch.detail()


def test_baseline_failure_is_reviewed_then_carded_without_blocking_merge(batch, monkeypatch):
    repairs = []
    verifications = []

    def fail(session, report, **kw):
        verifications.append(kw)
        tree = ca.triage._git(session["worktree_path"], "write-tree").strip()
        head = ca.triage._git(session["worktree_path"], "rev-parse", "HEAD").strip()
        workspace = ca._lock_workspace(session)
        base = ca.conflict_repo_lock.current(workspace, "refs/heads/main")
        report.update(
            status="failed", tree=tree, base=base, head=head, summary="",
            tests=[{
                "file": "case.py", "status": "failed", "baseline": "failed",
                "timed_out": False,
                "failures": [{
                    "id": "known-failure", "kind": "related",
                    "case": "test_existing", "detail": "baseline failure",
                }],
            }],
        )
        raise RuntimeError("既有失败")

    def repair(**kw):
        repairs.append(kw)
        assert "test_existing" in kw["prompt"]
        return SimpleNamespace(ok=True, status="completed", text="无法安全修复", error="")

    monkeypatch.setattr(ca.triage, "verify", fail)
    monkeypatch.setattr(ca, "run_cli_harness", repair)
    monkeypatch.setattr(ca, "_build_env_overrides", lambda *a: {})
    batch.jobs.pop()()
    assert len(repairs) == 2
    assert "独立复核" in repairs[-1]["prompt"]
    assert len(verifications) == 1
    assert batch.merged == [7]
    detail = batch.detail()
    assert detail["session"]["batch"]["last_error"] == ""
    assert any("加入需求看板" in msg["content"] for msg in detail["messages"])
    test, = detail["triage"]["tests"]
    assert test["status"] == "deferred" and test["failures"][0]["requirement_id"]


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


def test_running_followup_is_queued_and_consumed_in_same_session(
    tmp_path, monkeypatch, requirement_lock_remote,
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
    first = client.post(url + "/run", json={"instruction": "先处理", "cli_id": "codex"})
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
