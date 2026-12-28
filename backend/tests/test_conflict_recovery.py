"""Offline recovery tests. No network, live agent or desktop database."""
from types import SimpleNamespace
from datetime import datetime, timezone, timedelta

import pytest

import check_runner
import conflict_agent as ca
import conflict_recovery as recovery
import conflict_repo_lock as lock
import conflict_test_policy as policy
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


def test_stalled_diagnosis_and_new_root_cause():
    report = {"tests": [{"file": "guide", "status": "failed", "failures": [
        {"case": "smoke", "detail": "耗时 1.2 秒 flowpilot-check-aa11 launch error"}]}]}
    state = recovery.begin(report, {})
    assert recovery.next_round(report)
    report["tests"][0]["failures"][0]["detail"] = "耗时 4.8 秒 flowpilot-check-bb22 launch error"
    for stalled in (1, 2, 3):
        assert recovery.next_round(report)
        assert state["stalled"] == stalled and state["fresh"] == (stalled >= 2)
    report["tests"][0]["failures"][0]["detail"] = "assertion about layout"
    assert recovery.next_round(report) and not state["fresh"] and not state["stalled"]
    assert recovery.begin(report, {}, restart=True)["round"] == 5
    state["started"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    assert not recovery.next_round(report) and state["stopped"]


def test_only_successful_diagnoses_mark_individual_baseline_failures():
    report = {"tests": [{"status": "failed", "file": "core",
                         "failures": [{"id": "a", "kind": "related", "case": "old"}]}]}
    state = recovery.begin(report, {"repair_rounds": 1})
    assert recovery.next_round(report) and not state.get("reviewed")
    recovery.remember(report, "调查过 A", False)
    assert state["reviewed"] == ["a"]
    assert not recovery.next_round(report)
    report.update(status="passed", tree="abc", agent_selection={"logic_issue": "未解决"})
    with pytest.raises(RuntimeError, match="未解决"):
        ca._require_auto_tests(report)
    assert not ca.triage.accept_reviewed_baseline(report)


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

def test_agent_requested_recheck_is_bounded_to_environment_failures():
    report = {"tests": [{"file": "guide", "status": "blocked", "blocked_kind": "environment"}]}
    recovery.begin(report, {})
    recovery.next_round(report)
    assert not recovery.requested_recheck(report, "<<<FLOWPILOT_RECHECK>>> npm test")
    assert recovery.requested_recheck(report, "<<<FLOWPILOT_RECHECK>>>")
    assert not recovery.requested_recheck(report, "<<<FLOWPILOT_RECHECK>>>")
    report["tests"][0].pop("blocked_kind")
    recovery.begin(report, {})
    recovery.next_round(report)
    assert not recovery.requested_recheck(report, "<<<FLOWPILOT_RECHECK>>>")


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


@pytest.mark.parametrize("kind", ["environment", "regression", "unverified"])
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

    def execute(root, tree, jobs, **kwargs):
        calls.append(tree)
        entry = jobs[0][0]
        status = "blocked" if kind == "environment" else (
            "passed" if tree == "base" and kind == "regression" else "failed")
        result = dict(status=status, output="AssertionError: guide missing", reason="检查命令退出码非零",
                      exit_code=int(status != "passed"), timed_out=False)
        entry.update(result)
        return {entry["file"]: result}

    monkeypatch.setattr(triage.conflict_checks, "execute", execute)
    report = {"base": "base", "head": "head", "tests": [], "conflicts": []}
    with pytest.raises(RuntimeError, match="未通过"):
        triage.verify({"worktree_path": str(tmp_path)}, report, select_optional=True,
                      event=lambda *args: None, on_process=None, cancelled=lambda: False)
    entry, = report["tests"]
    if kind == "regression":
        assert entry["failures"][0]["kind"] == "new"
        assert "AssertionError" in entry["failures"][0]["detail"]
    else:
        assert not entry["failures"] and entry["status"] == "blocked"
    assert calls == (["tree"] if kind == "environment" else ["tree", "base"])
