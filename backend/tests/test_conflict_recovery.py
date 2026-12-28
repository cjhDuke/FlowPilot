"""Offline recovery tests. No network, live agent or desktop database."""
from types import SimpleNamespace
from datetime import datetime, timezone, timedelta

import pytest

import check_runner
import conflict_agent as ca
import conflict_recovery as recovery
import conflict_repo_lock as lock
import conflict_test_policy as policy
import conflict_test_triage as triage
import scheduler
import sqlite_runtime
from test_conflict_checks import _execute
from test_conflict_serial_turns import _session, _batch
from test_conflict_resolution import _client


def test_config_limits_and_preservation(tmp_path):
    client = _client(tmp_path)
    url = "/api/workbench/conflict-agents/config"
    original = client.get(url).json()["config"]
    assert (original["repair_rounds"], original["repair_minutes"]) == (8, 90)
    client.put(url, json={"repair_rounds": 5, "repair_minutes": 45}).raise_for_status()
    saved = client.put(url, json={"review_lock_minutes": 15}).json()["config"]
    assert (saved["repair_rounds"], saved["repair_minutes"]) == (5, 45)
    for key, invalid in (("repair_rounds", 31), ("repair_rounds", True), ("repair_minutes", 0)):
        assert client.put(url, json={key: invalid}).status_code == 422


def test_environment_isolated_browser_paths_and_errors(monkeypatch):
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "HOMEDRIVE"):
        assert key in check_runner._ENV_KEYS
        before = check_runner._environment("", {})
        monkeypatch.setenv(key, "example")
        assert check_runner._environment("", {}) != before
    assert "API_KEY" not in check_runner._ENV_KEYS
    output = "browserType.launch: Chromium distribution 'msedge' is not found at undefined"
    assert "浏览器" in check_runner.environment_problem(output)
    assert not check_runner.environment_problem("Error: Cannot find module './feature.js'")
    test = {"file": "guide", "status": "blocked", "blocked_kind": "environment",
            "reason": "检查命令退出码非零", "exit_code": 1, "command": ["npm", "run", "smoke:guide"],
            "output": output + "\ntoken=not-for-agent", "runtime": {"node_modules": True}}
    issue, = ca._repair_issue_list({"tests": [test]})
    for item in ("msedge", "退出码 1", "node_modules 存在", "npm run smoke:guide"):
        assert item in issue
    assert "not-for-agent" not in issue


def test_environment_retries_fresh_copy_once(monkeypatch):
    calls = []

    def run(root, tree, item, desc, **kw):
        calls.append(item["timeout"])
        return dict(status="blocked", output="Error: listen EADDRINUSE", exit_code=1,
                    reason="端口被占用", runtime={"node_modules": True})

    (test,), events = _execute(monkeypatch, run)
    assert calls == [600, 600]
    assert test["status"] == "blocked" and test["exit_code"] == 1
    assert len(test["attempts"]) == 2 and any("重建隔离" in t for t, _ in events)


@pytest.mark.parametrize("ref", ["@1", "command::npm/run/smoke:guide", "command::npm run smoke:guide"])
def test_resolve_smoke_refs_from_exact_argv(ref):
    manifest = dict(scope="affected_modules", summary="guide", checks=[dict(
        kind="command", argv=["npm", "run", "smoke:guide"], purpose="smoke",
        reason="render", limitation="layout")],
        coverage=[dict(paths=["guide.js"], checks=[ref], reason="render")])
    normalized = policy._normalize_manifest(manifest)
    assert normalized["coverage"][0]["checks"] == ["command::npm run smoke:guide"]
    manifest["coverage"][0]["checks"] = ["@2"]
    with pytest.raises(ValueError, match="本轮已选"):
        policy._normalize_manifest(manifest)


def test_repair_budget_is_only_a_coarse_round_or_time_limit():
    report = {"base": "base", "head": "head", "tests": [{
        "file": "guide", "status": "failed",
        "failures": [{"case": "smoke", "detail": "launch error"}],
    }]}
    state = recovery.begin(report, {"repair_rounds": 2, "repair_minutes": 30})
    assert recovery.next_round(report)
    assert state["round"] == 1
    assert "自主诊断" in state["strategy"]
    assert recovery.next_round(report, unchanged_rounds=1)
    assert state["unchanged_rounds"] == 1
    assert not recovery.next_round(report) and state["stopped"]
    state["started"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    state["round"] = 0
    assert not recovery.next_round(report) and state["stopped"]


def test_recovery_history_is_evidence_not_a_strategy_decision():
    report = {"base": "base", "head": "head", "tests": [{
        "status": "failed", "file": "core", "reason": "failed",
    }]}
    state = recovery.begin(report, {"repair_rounds": 2})
    assert recovery.next_round(report) and not state.get("reviewed")
    recovery.remember(report, "调查过 A", False)
    assert "reviewed" not in state
    recovery.remember(report, "已修改，等待验证", True, ("core.py",), tree="tree")
    assert state["history"][-1]["changed"] is True
    assert state["history"][-1]["files"] == ["core.py"]


def test_repair_budget_keeps_history_only_for_the_same_baseline():
    report = dict(base="base", head="head", tree="tree", tests=[])
    recovery.begin(report, {"repair_rounds": 3})
    assert recovery.next_round(report)
    recovery.remember(report, "已排查", False)
    resumed = recovery.begin(report, {"repair_rounds": 3})
    assert resumed["prior_rounds"] == 1
    assert resumed["history"]
    changed = dict(head="head", base="new-base", tree="changed", tests=[])
    assert not recovery.begin(changed, {}, previous=report)["history"]


def test_thread_version_and_compact_prompt_keep_safety_and_current_failures(tmp_path, monkeypatch):
    session = {"worktree_path": str(tmp_path)}
    report = dict(base="b" * 40, head="h", tree="t", conflicts=[], required_case_ids=["one", "two"],
                  validated_selection={"checks": []}, tests=[
                      dict(file="green.py", status="passed", cases=[dict(id="long passed selector")]),
                      dict(file="broken.py", status="blocked", reason="no connection")],
                  recovery={"history": [{"tree": "t", "files": ["changed.py"]}]})
    key = ca._session_binding("codex", str(tmp_path), report)
    assert ca._external_session_matches(key, "codex", str(tmp_path), report)
    for change in (dict(head="other"), dict(base="other")):
        assert not ca._external_session_matches(key, "codex", str(tmp_path), report | change)
    monkeypatch.setattr(ca.git_tree, "_run", lambda *a, **kw: pytest.fail("重复读取 Git"))
    prompt = ca._build_conflict_followup_prompt(session, "保留分页", report)
    for value in ("保留分页", "broken.py", "no connection", "changed.py", "禁止暂存", "删除文件"):
        assert value in prompt
    assert "long passed selector" not in prompt and "选测清单" not in prompt


def test_live_followup_uses_isolated_edits_and_bounds_conflict_context(tmp_path, monkeypatch):
    clone = tmp_path / "clone"
    seen = []

    def diff(root, args):
        seen.append((root, args))
        return SimpleNamespace(stdout=b"shared/adapter.py | 1 +")

    monkeypatch.setattr(ca.git_tree, "_run", diff)
    session = {"worktree_path": str(tmp_path / "real")}
    report = dict(head="head", base="base", tree="tree", tests=[],
                  conflicts=[f"src/feature{i}.py" for i in range(5000)],
                  recovery={"history": [{"tree": "tree", "files": ["old.py"]}]})
    for prompt in (
        ca._build_conflict_prompt(session, "", report, workspace=clone),
        ca._build_conflict_followup_prompt(session, "", report, workspace=clone, live_edits=True),
    ):
        assert "shared/adapter.py" in prompt and "old.py" not in prompt
        assert "跨目录" in prompt and "禁止暂存" in prompt
        assert prompt.count("src/feature0.py") == 1
        assert "5000 个" in prompt and "--diff-filter=U" in prompt and len(prompt) < 7000
    assert len(seen) == 2
    assert all(root == clone and "HEAD" in args and "--cached" not in args for root, args in seen)


def test_summary_preserves_requests_bounded_facts_and_no_generated_prompts(tmp_path):
    with sqlite_runtime.connect(tmp_path / "summary.db") as db:
        ca._init(db)
        _session(db, "sid", batch_id="", order=1, pr_number=1, repo_root=str(tmp_path))
        report = dict(head="abcdef", base="base", tests=[dict(file="core.py", status="blocked", reason="失败")])
        for request in ("原始要求", "过期补充", "后续要求", "最新要求", "最新要求"):
            ca._update_context_summary(db, "sid", request, "token=secret_value " + "x"*1200 + "下一步", report)
        report["handoff"]["files"] = ["updated.py"]
        result = ca._update_context_summary(db, "sid", "", "", report)
        assert report["handoff"]["requests"] == ["原始要求", "后续要求", "最新要求"]
        assert "secret_value" not in result and "下一步" in result
        assert "updated.py" in result and "core.py" in result and len(result) < 2500


def test_selection_cache_isolated_per_verification_and_version(monkeypatch):
    reads = []

    def git(path, *args):
        reads.append(args)
        return "source" if args[0] == "show" else ""

    monkeypatch.setattr(policy, "_git", git)
    with policy.selection_reads():
        first = policy.collect_facts(".", "tree", "base", [], True)
        count = len(reads)
        first["minimum_scope"] = "full"
        assert policy.collect_facts(".", "tree", "base", [], True)["minimum_scope"] == "docs_only"
        assert policy._tree_source(".", "base", "AGENTS.md") == "source"
        assert len(reads) == count
        policy.collect_facts(".", "tree2", "base", [], True)
        assert len(reads) > count
    count = len(reads)
    policy.collect_facts(".", "tree", "base", [], True)
    assert len(reads) > count


@pytest.mark.parametrize("field", ["selection_tree", "selection_base"])
def test_selection_evidence_cannot_follow_another_candidate(field):
    report = dict(status="passed", base="base", tree="tree", selection_tree="tree",
                  selection_base="base", tests=[dict(file="test.py", status="passed")])
    ca._require_auto_tests(report)
    report[field] = "previous"
    with pytest.raises(RuntimeError, match="选测依据"):
        ca._require_auto_tests(report)


def test_ci_distinguishes_empty_status_and_live_check():
    assert ca._ci_state({"checks": {"state": "pending", "runs": [], "statuses": []}}) == "none"
    for state in ("pending", "failure", "unknown"):
        assert ca._ci_state({"checks": {"state": state, "runs": [{"state": state}]}}) == state


def test_remote_lock_response_lost_and_foreign_owner(monkeypatch):
    calls = []
    monkeypatch.setattr(lock, "_push", lambda *args: calls.append(args) or SimpleNamespace(returncode=1))
    monkeypatch.setattr(lock, "_failure", lambda *args: "connection reset")
    monkeypatch.setattr(lock, "current", lambda _: "new")
    lock.replace({}, "old", "new")
    monkeypatch.setattr(lock, "current", lambda _: "foreign")
    with pytest.raises(lock.LockError):
        lock.replace({}, "old", "new")
    assert len(calls) == 2


def test_push_lost_reply_does_not_repeat_and_refuses_origin_drift(monkeypatch):
    session = {"repo_root": ".", "id": "test", "pr_head_repo": "me/project"}
    calls = []
    monkeypatch.setattr(ca, "_lock_workspace", lambda s: {"origin": {"full_name": "me/project"}})
    monkeypatch.setattr(ca, "_check_workspace", lambda *a, **kw: "tip")
    monkeypatch.setattr(ca, "_remote_head_matches", lambda *a: {"head": {"sha": "tip"}})
    monkeypatch.setattr(ca, "_add_event", lambda *a: None)
    monkeypatch.setattr(ca.sqlite_runtime, "release_write_transaction", lambda *a: None)
    monkeypatch.setattr(ca.git_tree, "_run", lambda *a, **kw: calls.append(a) or SimpleNamespace(returncode=1))
    monkeypatch.setattr(ca.git_tree, "_failure_text", lambda *a: "connection reset")
    ca._push_verified(None, session, "branch", "old", "tip", lambda: None)
    session["pr_head_repo"] = "other/fork"
    with pytest.raises(ca._VersionChanged):
        ca._push_verified(None, session, "branch", "old", "tip", lambda: None)
    assert len(calls) == 1


def test_restart_only_replays_current_interrupted_job(tmp_path):
    path = tmp_path / "queue.db"
    scheduler.init_scheduler_tables(path)
    with sqlite_runtime.connect(path) as conn:
        ca._init(conn)
        _batch(conn, "batch", str(tmp_path), "sid")
        _session(conn, "sid", batch_id="batch", order=1, pr_number=7, repo_root=str(tmp_path))
        conn.execute("UPDATE wb_conflict_session SET turn_claimed=1")
        conn.execute("""INSERT INTO wb_queue (id,kind,item_id,status,created,repository_id,exclusive_write)
                        VALUES ('q','conflict_agent','sid','interrupted','now',?,1)""", (str(tmp_path),))
        row = dict(conn.execute("SELECT * FROM wb_conflict_session").fetchone())
        assert ca._restart_checkpoint(conn, row) == ""
        for field in ({"repo_lock_phase": "推送"}, {"turn_claimed": 0}, {"archived": 1}, {"status": "running"}):
            assert ca._restart_checkpoint(conn, row | field) is None
        conn.execute("UPDATE wb_queue SET status='uncertain'")
        assert ca._uncertain_worker(conn, "sid") and ca._restart_checkpoint(conn, row) is None
        conn.execute("UPDATE wb_queue SET status='interrupted'")
        conn.execute("UPDATE wb_conflict_batch SET status='paused'")
        assert ca._restart_checkpoint(conn, row) is None


def test_restart_replays_failed_verification_checkpoint(tmp_path, monkeypatch):
    path = tmp_path / "queue.db"
    scheduler.init_scheduler_tables(path)
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    with sqlite_runtime.connect(path) as conn:
        ca._init(conn)
        _batch(conn, "batch", str(tmp_path), "sid")
        _session(
            conn, "sid", batch_id="batch", order=1, pr_number=7,
            repo_root=str(tmp_path), status="failed",
        )
        conn.execute(
            "UPDATE wb_conflict_session SET turn_claimed=1,worktree_path=?,pr_head_sha='head' "
            "WHERE id='sid'", (str(worktree),),
        )
        conn.execute(
            """INSERT INTO wb_queue (id,kind,item_id,status,created,repository_id,exclusive_write)
               VALUES ('q','conflict_agent','sid','interrupted','now',?,1)""",
            (str(tmp_path),),
        )
        triage.save(conn, "sid", {
            "resolved": True, "tree": "tree", "head": "head", "base": "base",
            "committed": False,
            "tests": [{
                "file": "pytest", "status": "blocked", "abnormal_exit": True,
                "passed_cases": ["test.py::a"], "failures": [],
            }],
        })
        row = dict(conn.execute("SELECT * FROM wb_conflict_session").fetchone())
        monkeypatch.setattr(ca, "_check_workspace", lambda *args, **kwargs: "head")
        monkeypatch.setattr(triage, "_paths", lambda *args, **kwargs: set())
        monkeypatch.setattr(triage, "_git", lambda *args, **kwargs: "tree")
        assert ca._restart_checkpoint(conn, row) == ""
        conn.execute("UPDATE wb_queue SET status='completed'")
        assert ca._restart_checkpoint(conn, row) == ""
        conn.execute("UPDATE wb_queue SET status='failed'")
        assert ca._restart_checkpoint(conn, row) == ""

        triage.save(conn, "sid", {
            **triage.load(conn, "sid", str(tmp_path)),
            "tests": [{
                "file": "pytest", "status": "blocked",
                "blocked_kind": "environment", "reason": "缺少依赖", "failures": [],
            }],
        })
        assert ca._restart_checkpoint(conn, row) is None


def test_shutdown_marks_active_validation_cancelled_and_terminates_processes(monkeypatch):
    fires = []
    proc = SimpleNamespace(
        poll=lambda: None,
        terminate=lambda: fires.append("terminate"),
    )
    state = {
        "proc": proc, "processes": [], "cancelled": False, "shutdown": False,
        "stop": SimpleNamespace(set=lambda: fires.append("stop")),
    }
    monkeypatch.setitem(ca._ACTIVE_RUNS, "shutdown-test", state)
    ca.shutdown()
    assert state["cancelled"] is True and state["shutdown"] is True
    assert "stop" in fires and "terminate" in fires


def test_network_retry_and_correctable_edit_keep_isolated_copy(monkeypatch, tmp_path):
    from contextlib import contextmanager

    attempts, writes = [], []

    def apply():
        writes.append(True)
        if len(writes) == 1:
            raise ca.conflict_cli_workspace.CorrectableEdit("冲突标记")

    @contextmanager
    def isolated(*args):
        yield tmp_path, apply

    def cli(**kw):
        attempts.append(kw["prompt"])
        ok = len(attempts) > 1
        return SimpleNamespace(ok=ok, error="" if ok else "HTTP 502", text="完成" if ok else "",
                               metadata={}, status="completed" if ok else "failed")

    monkeypatch.setattr(ca.conflict_cli_workspace, "isolated", isolated)
    monkeypatch.setattr(ca, "_build_conflict_prompt", lambda s, text, *a, **kw: text)
    monkeypatch.setattr(ca, "_build_env_overrides", lambda *a: {})
    monkeypatch.setattr(ca, "run_cli_harness", cli)
    monkeypatch.setitem(ca._ACTIVE_RUNS, "sid", {"stop": SimpleNamespace(wait=lambda _: False)})
    with sqlite_runtime.connect(tmp_path / "session.db") as db:
        ca._init(db)
        _session(db, "sid", batch_id="", order=1, pr_number=1, repo_root=str(tmp_path))
        db.execute("UPDATE wb_conflict_session SET turn_claimed=1")
        db.commit()
        session = dict(db.execute("SELECT * FROM wb_conflict_session").fetchone())
        outcome = ca._invoke_conflict_agent(
            db, SimpleNamespace(version=0, check=lambda _: None), session,
            {"base": "main", "tests": []}, None, "处理", repair=False,
            cfg={"provider_mode": "official", "provider_id": ""},
            cli="codex", model="", effort="", on_process=None, is_cancelled=lambda: False,
        )
        assert outcome == "完成" and len(writes) == 2
        assert len(attempts) == 3 and "连接中断" in attempts[1] and "冲突标记" in attempts[2]


def test_repair_requires_a_fresh_delivery_request_before_final_gate(monkeypatch, tmp_path):
    from contextlib import contextmanager

    attempts = []

    @contextmanager
    def isolated(*args):
        yield tmp_path, lambda: None

    def cli(**kwargs):
        attempts.append(kwargs["prompt"])
        text = (
            "修复完成\n" + ca.DELIVERY_REQUEST_MARKER
            if len(attempts) == 2 else "本轮修复完成"
        )
        return SimpleNamespace(
            ok=True, error="", text=text, metadata={}, status="completed",
        )

    monkeypatch.setattr(ca.conflict_cli_workspace, "isolated", isolated)
    monkeypatch.setattr(ca, "_build_env_overrides", lambda *a: {})
    monkeypatch.setattr(ca, "run_cli_harness", cli)
    monkeypatch.setitem(ca._ACTIVE_RUNS, "sid", {"stop": SimpleNamespace(wait=lambda _: False)})
    with sqlite_runtime.connect(tmp_path / "session.db") as db:
        ca._init(db)
        _session(db, "sid", batch_id="", order=1, pr_number=1, repo_root=str(tmp_path))
        session = dict(db.execute("SELECT * FROM wb_conflict_session").fetchone())
        outcome = ca._invoke_conflict_agent(
            db, SimpleNamespace(version=0, check=lambda _: None), session,
            {"base": "main", "conflicts": [], "tests": [
                {"status": "failed", "file": "pytest", "output": "failure-unique\ntoken=redact-this",
                 "failures": [{"case": "test_one", "detail": "token=redact-this"}]},
            ]}, None, "修复失败", repair=True,
            cfg={"provider_mode": "official", "provider_id": ""},
            cli="flowpilot-deepseek", model="", effort="", on_process=None,
            is_cancelled=lambda: False,
        )

    assert outcome == "修复完成"
    assert len(attempts) == 2
    assert attempts[0].count("failure-unique") == 1 and "redact-this" not in attempts[0]
    assert "尚未登记交付请求" in attempts[1]
    assert ca.DELIVERY_REQUEST_MARKER not in outcome


@pytest.mark.parametrize("phase", ["queued", "awaiting_acceptance"])
def test_app_restart_recovers_queue_but_never_replays_merge(monkeypatch, tmp_path, phase):
    client = _client(tmp_path)
    sid = str(ca.uuid4())
    jobs = []
    monkeypatch.setattr(scheduler.WorkbenchScheduler, "enqueue",
                        lambda self, **kw: jobs.append(kw))
    with client.app.state.connect() as db:
        _batch(db, "b", str(tmp_path), sid)
        _session(db, sid, batch_id="b", order=1, pr_number=7, repo_root=str(tmp_path), status=phase)
        db.execute("UPDATE wb_conflict_session SET turn_claimed=1")
        db.execute("UPDATE wb_conflict_batch SET merge_mode='auto'")
        db.execute("""INSERT INTO wb_queue (id,kind,item_id,status,created,repository_id,exclusive_write)
                      VALUES ('q','conflict_agent',?,'queued','now',?,1)""", (sid, str(tmp_path)))
        db.commit()
    try:
        restarted = _client(tmp_path)
        detail = restarted.get("/api/workbench/conflict-agents/sessions/" + sid).json()
        if phase == "queued":
            assert [job["item_id"] for job in jobs] == [sid], detail
            assert detail["session"]["status"] == "queued"
        else:
            assert not jobs
            assert detail["session"]["batch"]["status"] == "failed"
            assert "自动验收中断" in detail["session"]["last_error"]
    finally:
        ca._ACTIVE_RUNS.pop(sid, None)


def test_selection_reads_browser_entry_without_running_package_script(monkeypatch):
    facts = {"candidate": {"ui/check.cjs"}, "instructions": "冒烟 `npm run verify`",
             "package_scripts": {"verify": "node ui/check.cjs && node ui/next.cjs",
                                 "unlisted": "node ui/check.cjs"}}
    monkeypatch.setattr(policy, "_tree_source", lambda *args: "await page.waitForSelector('.old-home')")
    assert policy.browser_entries(".", "tree", facts) == {
        "npm run verify": {"script": "ui/check.cjs", "selector": ".old-home"}}


def test_browser_diagnosis_tracks_next_assertion_without_using_temp_directory():
    failure = recovery.browser_failure(
        "AssertionError [ERR_ASSERTION]: missing notice\n"
        "    at check (/tmp/flowpilot-check-aa/source/frontend/check.cjs:49:8)")
    assert failure == "frontend/check.cjs:49 · AssertionError [ERR_ASSERTION]: missing notice"
    assert not recovery.browser_failure("exit code 1")


@pytest.mark.parametrize("kind", ["environment", "regression", "unverified", "paired", "baseline_timeout"])
def test_smoke_failure_requires_real_baseline_for_new_defect(tmp_path, monkeypatch, kind):
    triage = ca.triage
    command = {"id": "command::npm run smoke:guide", "argv": ["npm", "run", "smoke:guide"],
               "purpose": "smoke", "label": "指南", "reason": "验证渲染"}
    plan = dict(changed={"guide.js"}, original=set(), candidate=set(), required=set(), files=[],
                suites={}, selected=set(), commands=[command], required_cases=[command["id"]],
                scope="affected_modules", summary="指南", limitations=[], coverage=[])
    monkeypatch.setattr(triage.selection, "build_plan", lambda *a: plan)
    monkeypatch.setattr(triage, "_git", lambda path, *args: "head" if args[0] == "rev-parse" else "tree")
    monkeypatch.setattr(triage, "_paths", lambda *a: set())
    monkeypatch.setattr(triage.git_tree, "_operation_blocker", lambda _: "")
    monkeypatch.setattr(triage.git_tree, "_is_ancestor", lambda *a: True)
    monkeypatch.setattr(triage.git_tree, "_run", lambda *a, **kw: SimpleNamespace(returncode=0))
    calls = []
    if kind == "paired":
        plan["commands"].append(dict(command, id="command::npm run smoke", label="全局",
                                     argv=["npm", "run", "smoke"]))
        plan["required_cases"].append("command::npm run smoke")
        plan["package_scripts"] = {"smoke": "node ui-smoke.cjs", "smoke:guide": "node guide.cjs"}

    def execute(root, tree, jobs, **kwargs):
        calls.append(tree)
        if kind == "paired":
            assert kwargs["concurrency"] == 4
            assert len(jobs) == (2 if len(calls) <= 2 else 1)
            results = {}
            for entry, _ in jobs:
                status = "passed" if len(calls) > 2 else "failed"
                entry.update(status=status, exit_code=int(status != "passed"),
                             output="waiting for locator('.old') to be visible\n"
                                    + rf"at check (C:\tmp\flowpilot-check-{tree}\source\ui-smoke.cjs:38:13)")
                results[entry["file"]] = dict(entry)
            return results
        entry = jobs[0][0]
        status = "blocked" if kind == "environment" else (
            "passed" if tree == "base" and kind == "regression" else "failed")
        result = dict(status=status, output="AssertionError: guide missing", reason="检查命令退出码非零",
                      exit_code=int(status != "passed"), timed_out=kind == "baseline_timeout" and tree == "base")
        entry.update(result)
        return {entry["file"]: result}

    monkeypatch.setattr(triage.conflict_checks, "execute", execute)
    report = {"base": "base", "head": "head", "tests": [], "conflicts": []}
    with pytest.raises(RuntimeError, match="未通过"):
        triage.verify({"worktree_path": str(tmp_path)}, report, select_optional=True,
                      event=lambda *args: None, on_process=None, cancelled=lambda: False)
    if kind == "paired":
        assert calls == ["tree", "base"]
        assert all("同一步受阻" in t["reason"] for t in report["tests"])
        assert not triage.accept_reviewed_baseline(report)
        state = recovery.begin(report, {})
        assert recovery.next_round(report)
        assert "ui-smoke.cjs:38" in state["cause"]
        assert recovery.next_round(report, unchanged_rounds=1)
        report["tests"][0]["reason"] = "另一处断点"
        assert recovery.next_round(report) and state["stopped"] is False
        plan["package_scripts"]["smoke"] = "node other.cjs"
        with pytest.raises(RuntimeError, match="未通过"):
            triage.verify({"worktree_path": str(tmp_path)}, report, select_optional=True,
                          event=lambda *args: None, on_process=None, cancelled=lambda: False)
        assert report["tests"][1]["blocked_kind"] == "command_changed"
        assert calls == ["tree", "base", "tree"]
        return
    entry, = report["tests"]
    if kind == "baseline_timeout":
        assert entry["timed_out"] and entry["blocked_kind"] == "timeout"
    if kind == "regression":
        assert entry["failures"][0]["kind"] == "new"
        assert "AssertionError" in entry["failures"][0]["detail"]
    else:
        assert not entry["failures"] and entry["status"] == "blocked"
    assert calls == (["tree"] if kind == "environment" else ["tree", "base"])
