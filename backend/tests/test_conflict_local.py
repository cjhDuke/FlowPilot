from pathlib import Path
import threading
import time
from types import SimpleNamespace

import pytest

import conflict_agent as agent
import conflict_report
from test_conflict_resolution import _advance_base, _client, _git, _repo


API = "/api/workbench/conflict-agents"


def head(path):
    return agent.git_tree.output(path, "rev-parse", "HEAD").strip()


def outcome(text="已合并本机分支并完成自测"):
    return SimpleNamespace(
        ok=True, text=text, error="", status="completed", metadata={},
    )


def use_merge_agent(monkeypatch, *, calls=None, between=None):
    seen = calls if calls is not None else []

    def run_agent(**kwargs):
        seen.append(kwargs)
        path = Path(kwargs["worktree_path"])
        assert path.name.startswith("edit-")
        prompt = kwargs["prompt"]
        source_sha = prompt.split("固定提交 ")[1].split(" ")[0]
        assert agent.git_tree.output(
            path, "rev-parse", "refs/flowpilot/local-source",
        ).strip() == source_sha
        assert not agent.git_tree.output(path, "remote").strip()
        result = agent.git_tree._run(
            path, ["merge", "--no-ff", "refs/flowpilot/local-source"], check=False,
        )
        if result.returncode:
            assert (path / "README.md").read_text(encoding="utf-8").find("<<<<<<<") >= 0
            (path / "README.md").write_text("updated base\nfeature\n", encoding="utf-8")
            _git(path, "add", "README.md")
            _git(path, "commit", "-m", "Resolve local merge conflict")
        if between:
            between(path, len(seen))
        return outcome()

    monkeypatch.setattr(agent, "run_cli_harness", run_agent)
    return seen


@pytest.fixture
def local(tmp_path, monkeypatch):
    root, source = _repo(tmp_path)
    client = _client(tmp_path)
    jobs = []
    monkeypatch.setattr(
        client.app.state.workbench_scheduler, "enqueue",
        lambda **job: jobs.append(job["runner"]),
    )
    monkeypatch.setattr(agent.github_pr, "_workspace", lambda *args, **kwargs: pytest.fail("GitHub"))
    original = agent.git_tree._run

    def offline(directory, args, *positional, **options):
        if args[0] == "fetch":
            assert args[1:4] == ["--no-tags", "--no-write-fetch-head", "--"]
            assert Path(args[4]).is_dir() and Path(args[4]).name.startswith("edit-")
        assert args[0] not in ("push", "ls-remote", "pull")
        return original(directory, args, *positional, **options)

    monkeypatch.setattr(agent.git_tree, "_run", offline)
    (source / "README.md").write_text("feature\n", encoding="utf-8")
    _git(source, "commit", "-am", "feature")
    body = dict(
        repo=str(root), source="feature/conflict", source_sha=head(source),
        target="main", confirm=True,
    )
    yield client, root, source, jobs, body
    while jobs:
        jobs.pop(0)()


def start(client, jobs, body):
    response = client.post(API + "/local", json=body)
    assert response.status_code == 202, response.text
    url = API + "/sessions/" + response.json()["session_id"]
    jobs.pop(0)()
    detail = client.get(url).json()
    assert detail["session"]["status"] == "awaiting_acceptance", detail["session"]["last_error"]
    return url, detail


def test_local_merge_isolated_and_approved(local, monkeypatch):
    client, root, source, jobs, body = local
    calls = use_merge_agent(monkeypatch)
    assert not hasattr(conflict_report, "verify")
    assert not hasattr(agent, "_require_auto_tests")
    _git(root, "remote", "add", "origin", str(root.parent / "unreachable"))
    options = client.get(API + "/local/worktrees", params={"repo": str(root)}).json()
    assert {item["branch"] for item in options["worktrees"]} == {"feature/conflict", "main"}
    base = head(root)
    url, detail = start(client, jobs, body)
    session = detail["session"]
    candidate = session["local_candidate"]
    assert head(Path(session["worktree_path"])) == candidate
    assert (root.parent / ("edit-" + session["id"][:16])).is_dir()
    assert detail["triage"]["status"] == "agent_review"
    assert "tests" not in detail["triage"]
    assert session["pr_number"] is None and not session["pr_url"]
    assert head(root) == base and head(source) == body["source_sha"]
    prompt = calls[0]["prompt"]
    assert "本机合并 feature/conflict 到 main" in prompt
    assert "git merge --no-ff refs/flowpilot/local-source" in prompt
    assert "只核对 Git 快照并等待人工验收" in prompt
    assert "FlowPilot 负责验证" not in prompt
    for tool in ("delegate_task", "list_tasks", "wait_tasks"):
        assert tool in prompt
    assert "request_delivery" not in prompt
    assert client.post(url + "/accept", json={}).status_code == 409
    assert client.post(url + "/accept", json={"expected_candidate": base}).status_code == 409
    result = client.post(url + "/accept", json={"expected_candidate": candidate})
    assert result.status_code == 200, result.text
    assert head(root) == candidate and head(source) == body["source_sha"]
    assert (root / "README.md").read_text() == "feature\n"
    assert client.post(url + "/accept", json={"expected_candidate": candidate}).status_code == 409
    cleanup = client.post(url + "/complete", json={})
    assert cleanup.status_code == 200, cleanup.text
    assert cleanup.json()["worktree_cleanup"]["deleted"]
    assert not Path(session["worktree_path"]).exists()
    assert head(source) == body["source_sha"] and head(root) == candidate


def test_unchecked_main_fast_forwards_without_platform_gate(local, monkeypatch):
    client, root, source, jobs, body = local
    use_merge_agent(monkeypatch)
    _git(root, "switch", "-c", "personal")
    current = head(root)
    (source / "test_feature.py").write_text("def test_ok():\n    assert True\n")
    _git(source, "add", "test_feature.py")
    _git(source, "commit", "-m", "cover feature")
    options = client.get(API + "/local/worktrees", params={"repo": str(source)}).json()
    assert options["worktrees"][0]["branch"] == "main" and options["worktrees"][0]["target_only"]
    url, detail = start(client, jobs, {**body, "source_sha": head(source)})
    candidate = detail["session"]["local_candidate"]
    response = client.post(url + "/accept", json={"expected_candidate": candidate})
    assert response.status_code == 200, response.text
    assert agent.git_tree._local_branch_tip(root, "main") == candidate
    assert head(root) == current and not (root / "test_feature.py").exists()


@pytest.mark.parametrize("changed", ["source", "target", "candidate"])
def test_reject_changed_worktree(local, changed, monkeypatch):
    client, root, source, jobs, body = local
    use_merge_agent(monkeypatch)
    url, detail = start(client, jobs, body)
    session = detail["session"]
    paths = {"source": source, "target": root, "candidate": Path(session["worktree_path"])}
    _advance_base(paths[changed])
    before = head(root)
    result = client.post(url + "/accept", json={"expected_candidate": session["local_candidate"]})
    assert result.status_code == 409
    assert head(root) == before


def test_local_preflight(local):
    client, root, source, jobs, body = local
    assert client.post(API + "/local", json={**body, "confirm": False}).status_code == 422
    assert client.post(API + "/local", json={**body, "target": body["source"]}).status_code == 422
    assert client.post(API + "/local", json={**body, "source_sha": head(root)}).status_code == 409
    (source / "draft").write_text("keep")
    assert client.post(API + "/local", json=body).status_code == 409
    assert not jobs


def test_prepare_candidate_recovers_git_worktree_added_before_database_commit(local, monkeypatch):
    client, root, source, jobs, body = local
    use_merge_agent(monkeypatch)
    response = client.post(API + "/local", json=body)
    assert response.status_code == 202, response.text
    session_id = response.json()["session_id"]
    with client.app.state.connect() as conn:
        session = agent._session(conn, session_id)
    base = head(root)
    assert session["local_base"] == ""
    _git(root, "worktree", "add", "-b", session["branch"], session["worktree_path"], "main")

    jobs.pop(0)()
    detail = client.get(API + "/sessions/" + session_id).json()
    assert detail["session"]["status"] == "awaiting_acceptance", detail["session"]["last_error"]
    assert detail["session"]["local_base"] == base
    assert detail["triage"]["status"] == "agent_review"


def test_local_conflict_and_serial_queue(local, monkeypatch):
    client, root, source, jobs, body = local
    use_merge_agent(monkeypatch)
    _advance_base(root)
    base = head(root)
    second = root.parent / "second"
    _git(root, "worktree", "add", "-b", "feature/second", str(second), "main")
    (second / "second.md").write_text("two")
    _git(second, "add", "second.md")
    _git(second, "commit", "-m", "second")
    url, detail = start(client, jobs, body)
    assert head(root) == base and head(source) == body["source_sha"]
    queued = client.post(API + "/local", json={**body, "source": "feature/second", "source_sha": head(second)})
    assert queued.status_code == 202 and not jobs
    candidate = detail["session"]["local_candidate"]
    response = client.post(url + "/accept", json={"expected_candidate": candidate})
    assert response.status_code == 200, response.text
    assert (root / "README.md").read_text() == "updated base\nfeature\n"
    jobs.pop(0)()
    second_url = API + "/sessions/" + queued.json()["session_id"]
    session = client.get(second_url).json()["session"]
    assert session["status"] == "awaiting_acceptance", session["last_error"]
    assert session["local_base"] == candidate
    assert client.post(second_url + "/cancel").status_code == 200
    assert head(root) == candidate


@pytest.mark.parametrize("delivery", ["dirty", "without-merge"])
def test_rejects_incomplete_agent_delivery(local, monkeypatch, delivery):
    client, root, source, jobs, body = local
    base = head(root)

    def broken_agent(**kwargs):
        path = Path(kwargs["worktree_path"])
        if delivery == "dirty":
            (path / "README.md").write_text("uncommitted\n", encoding="utf-8")
        else:
            _git(path, "commit", "--allow-empty", "-m", "not a merge")
        return outcome("我已完成")

    monkeypatch.setattr(agent, "run_cli_harness", broken_agent)
    response = client.post(API + "/local", json=body)
    assert response.status_code == 202, response.text
    url = API + "/sessions/" + response.json()["session_id"]
    jobs.pop(0)()
    detail = client.get(url).json()
    session = detail["session"]
    assert session["status"] == "failed"
    assert session["local_candidate"] == ""
    assert session["turn_claimed"] == 0
    assert head(root) == base
    assert ("未提交" in session["last_error"] or "merge commit" in session["last_error"])


def test_shutdown_keeps_local_turn_for_restart(local, monkeypatch):
    client, root, source, jobs, body = local

    def interrupted_agent(**kwargs):
        agent.shutdown()
        return outcome()

    monkeypatch.setattr(agent, "run_cli_harness", interrupted_agent)
    response = client.post(API + "/local", json=body)
    assert response.status_code == 202, response.text
    session_id = response.json()["session_id"]
    jobs.pop(0)()
    with client.app.state.connect() as conn:
        session = agent._session(conn, session_id)
    assert session["status"] == "running"
    assert session["turn_claimed"] == 1
    assert session["repo_lock_held"] == 0
    assert session["resume_on_restart"] == 1
    with client.app.state.connect() as conn:
        conn.execute(
            """INSERT INTO wb_queue(
                   id,kind,item_id,repository_id,exclusive_write,status,
                   cancel_requested,created,ended
               ) VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                "shutdown-queue", "conflict_agent", session_id, str(root), 1,
                    "cancelled", "", "2026-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:01+00:00",
            ),
        )
        conn.commit()
        conn.execute(
            """INSERT INTO wb_queue(
                   id,kind,item_id,repository_id,exclusive_write,status,
                   created,started
               ) VALUES(?,?,?,?,?,?,?,?)""",
            (
                "other-writer", "other", "other-item", str(root), 1, "running",
                "2026-01-01T00:00:02+00:00", "2026-01-01T00:00:02+00:00",
            ),
        )
        conn.commit()
        row = agent._session(conn, session_id)
        assert "恢复本机合并" in agent._restart_checkpoint(conn, row)


def test_cancel_before_candidate_save_leaves_no_delivered_report(local, monkeypatch):
    client, root, source, jobs, body = local
    use_merge_agent(monkeypatch)
    original_save = agent.conflict_local.save_candidate

    def cancel_then_save(db, session, report, conclusion=""):
        db.execute(
            "UPDATE wb_conflict_session SET status='cancelled' WHERE id=?",
            (session["id"],),
        )
        db.commit()
        return original_save(db, session, report, conclusion)

    monkeypatch.setattr(agent.conflict_local, "save_candidate", cancel_then_save)
    response = client.post(API + "/local", json=body)
    assert response.status_code == 202, response.text
    session_id = response.json()["session_id"]
    jobs.pop(0)()
    with client.app.state.connect() as conn:
        session = agent._session(conn, session_id)
        report = conflict_report.load(conn, session_id, session["repo_root"])
    assert session["status"] == "cancelled"
    assert session["local_candidate"] == ""
    assert session["turn_claimed"] == 0
    assert not report or report.get("status") != "agent_review"


def test_shutdown_persists_resume_before_runner_checkpoint(local, tmp_path):
    client, _root, _source, jobs, body = local
    response = client.post(API + "/local", json=body)
    assert response.status_code == 202, response.text
    session_id = response.json()["session_id"]
    jobs.clear()
    with client.app.state.connect() as conn:
        conn.execute(
            """UPDATE wb_conflict_session
               SET status='running',turn_claimed=1,repo_lock_held=1,
                   repo_lock_phase='本机合并',resume_on_restart=0
               WHERE id=?""",
            (session_id,),
        )
        conn.commit()
    state = {
        "database": tmp_path / "conflict.sqlite3",
        "proc": None, "processes": [], "stop": threading.Event(),
        "cancelled": False, "cancel_origin": "", "shutdown": False,
    }
    with agent._ACTIVE_LOCK:
        agent._ACTIVE_RUNS[session_id] = state
    try:
        agent.shutdown(tmp_path / "conflict.sqlite3")
    finally:
        with agent._ACTIVE_LOCK:
            agent._ACTIVE_RUNS.pop(session_id, None)
    with client.app.state.connect() as conn:
        session = agent._session(conn, session_id)
    assert session["resume_on_restart"] == 1
    assert session["status"] == "running"
    assert session["turn_claimed"] == 1


def test_feedback_resumes_same_agent_and_advances_candidate(local, monkeypatch):
    client, root, source, jobs, body = local

    def add_fix(path, count):
        if count == 2:
            (path / "fix.txt").write_text("follow-up\n", encoding="utf-8")
            _git(path, "add", "fix.txt")
            _git(path, "commit", "-m", "Apply review feedback")

    calls = use_merge_agent(monkeypatch, between=add_fix)
    url, detail = start(client, jobs, body)
    first = detail["session"]["local_candidate"]
    response = client.post(
        url + "/run",
        json={"instruction": "按反馈补充回归修复，并说明实际测试"},
    )
    assert response.status_code == 202, response.text
    jobs.pop(0)()
    detail = client.get(url).json()
    second = detail["session"]["local_candidate"]
    assert detail["session"]["status"] == "awaiting_acceptance"
    assert second != first and agent.git_tree._is_ancestor(root, first, second)
    assert "按反馈补充回归修复" in calls[-1]["prompt"]
    assert "git merge --no-ff refs/flowpilot/local-source" in calls[-1]["prompt"]
    accepted = client.post(url + "/accept", json={"expected_candidate": second})
    assert accepted.status_code == 200, accepted.text
    assert head(root) == second and (root / "fix.txt").read_text() == "follow-up\n"


def test_feedback_can_confirm_candidate_without_new_commit(local, monkeypatch):
    client, root, source, jobs, body = local
    calls = use_merge_agent(monkeypatch)
    url, detail = start(client, jobs, body)
    candidate = detail["session"]["local_candidate"]

    response = client.post(
        url + "/run",
        json={"instruction": "请复核现有候选并补充说明测试结果，不需要改代码"},
    )
    assert response.status_code == 202, response.text
    jobs.pop(0)()
    detail = client.get(url).json()
    assert detail["session"]["status"] == "awaiting_acceptance"
    assert detail["session"]["local_candidate"] == candidate
    assert detail["triage"]["summary"] == "Agent 已复核当前候选，等待人工验收。"
    assert len(calls) == 2
    accepted = client.post(url + "/accept", json={"expected_candidate": candidate})
    assert accepted.status_code == 200, accepted.text


def test_delete_local_conversation_preserves_candidate_and_releases_turn(local, monkeypatch):
    client, root, source, jobs, body = local
    use_merge_agent(monkeypatch)
    base = head(root)
    url, detail = start(client, jobs, body)
    session = detail["session"]
    candidate = session["local_candidate"]
    candidate_path = Path(session["worktree_path"])

    removed = client.delete(url, params={"cleanup_worktree": "false"})
    assert removed.status_code == 200, removed.text
    payload = removed.json()
    assert payload["deleted"] is True
    cleanup = payload["worktree_cleanup"]
    assert cleanup["deleted"] is False
    assert cleanup["reason"] == "local_worktree_preserved"
    assert "候选工作树" in cleanup["message"]
    assert client.get(url).status_code == 404
    assert candidate_path.is_dir() and head(candidate_path) == candidate
    assert head(root) == base and head(source) == body["source_sha"]
    assert agent.git_tree._branch_tip(root, session["branch"])[1] == candidate


def test_accept_recovers_after_git_landed_before_database_commit(local, monkeypatch):
    client, root, source, jobs, body = local
    use_merge_agent(monkeypatch)
    url, detail = start(client, jobs, body)
    session_id = detail["session"]["id"]
    candidate = detail["session"]["local_candidate"]

    with client.app.state.connect() as conn:
        session = agent._session(conn, session_id)
        report = conflict_report.load(conn, session_id, session["repo_root"])
        first = agent.conflict_local.accept(session, report, candidate)
    assert first["already_applied"] is False
    assert head(root) == candidate
    with client.app.state.connect() as conn:
        assert agent._session(conn, session_id)["status"] == "awaiting_acceptance"

    retried = client.post(url + "/accept", json={"expected_candidate": candidate})
    assert retried.status_code == 200, retried.text
    assert retried.json()["merge"]["already_applied"] is True
    fresh = retried.json()["session"]
    assert fresh["status"] == "completed"
    assert fresh["pr_state"] == "merged"
    assert fresh["turn_claimed"] == 0


def test_generic_queue_cancel_cleans_queued_local_turn(tmp_path, monkeypatch):
    root, source = _repo(tmp_path)
    (source / "README.md").write_text("feature\n", encoding="utf-8")
    _git(source, "commit", "-am", "feature")
    client = _client(tmp_path)
    monkeypatch.setattr(
        agent, "run_cli_harness",
        lambda **kwargs: pytest.fail("queued task must not start"),
    )
    with client.app.state.connect() as conn:
        conn.execute(
            """INSERT INTO wb_queue(
                   id,kind,item_id,repository_id,exclusive_write,status,lease,
                   created,started
               ) VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                "blocker", "test_blocker", "blocker", str(root.resolve()), 1,
                "running", "other-lease",
                "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00",
            ),
        )
        conn.commit()
    response = client.post(
        API + "/local",
        json=dict(
            repo=str(root), source="feature/conflict", source_sha=head(source),
            target="main", confirm=True,
        ),
    )
    assert response.status_code == 202, response.text
    session_id = response.json()["session_id"]
    with client.app.state.connect() as conn:
        queue = conn.execute(
            "SELECT id,status FROM wb_queue WHERE kind='conflict_agent' AND item_id=?",
            (session_id,),
        ).fetchone()
    assert queue["status"] == "queued"

    cancelled = client.post(f"/api/workbench/queue/{queue['id']}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        with client.app.state.connect() as conn:
            session = conn.execute(
                "SELECT status,turn_claimed FROM wb_conflict_session WHERE id=?",
                (session_id,),
            ).fetchone()
        if session["status"] == "cancelled" and not session["turn_claimed"]:
            break
        time.sleep(0.05)
    assert session["status"] == "cancelled"
    assert session["turn_claimed"] == 0
    with agent._ACTIVE_LOCK:
        assert session_id not in agent._ACTIVE_RUNS


def test_internal_batch_branch_is_hidden_and_rejected(local):
    client, root, source, _jobs, body = local
    internal = root.parent / "internal-batch"
    _git(
        root, "worktree", "add", "-b", "flowpilot/conflict-batch-hidden",
        str(internal), "main",
    )
    options = client.get(
        API + "/local/worktrees", params={"repo": str(root)},
    )
    assert options.status_code == 200, options.text
    assert "flowpilot/conflict-batch-hidden" not in {
        item["branch"] for item in options.json()["worktrees"]
    }
    internal_head = head(internal)
    rejected_source = client.post(API + "/local", json={
        **body, "source": "flowpilot/conflict-batch-hidden",
        "source_sha": internal_head,
    })
    rejected_target = client.post(API + "/local", json={
        **body, "target": "flowpilot/conflict-batch-hidden",
    })
    assert rejected_source.status_code == 409, rejected_source.text
    assert rejected_target.status_code == 409, rejected_target.text


def test_local_accept_rejects_legacy_passed_report(local, monkeypatch):
    client, root, _source, jobs, body = local
    use_merge_agent(monkeypatch)
    url, detail = start(client, jobs, body)
    session_id = detail["session"]["id"]
    candidate = detail["session"]["local_candidate"]
    with client.app.state.connect() as conn:
        report = conflict_report.load(conn, session_id, str(root))
        report["status"] = "passed"
        conflict_report.save(conn, session_id, report)
    before = head(root)
    launched = client.post(url + "/launch")
    accepted = client.post(url + "/accept", json={"expected_candidate": candidate})
    assert launched.status_code == 409, launched.text
    assert accepted.status_code == 409, accepted.text
    assert head(root) == before
    fresh = client.get(url).json()["session"]
    assert fresh["status"] == "awaiting_acceptance"
    assert fresh["pr_state"] == ""


def test_local_accept_waits_for_repository_lock(local, monkeypatch):
    client, root, _source, jobs, body = local
    use_merge_agent(monkeypatch)
    _url, detail = start(client, jobs, body)
    session = detail["session"]
    with client.app.state.connect() as conn:
        report = conflict_report.load(conn, session["id"], str(root))
    candidate = session["local_candidate"]
    lock = agent.git_tree._repo_lock(agent.git_tree._repo_key(root))
    started = threading.Event()
    finished = threading.Event()
    result = {}

    def accept_in_thread():
        started.set()
        try:
            result["value"] = agent.conflict_local.accept(
                session, report, candidate,
            )
        except Exception as exc:
            result["error"] = exc
        finally:
            finished.set()

    worker = threading.Thread(target=accept_in_thread, daemon=True)
    try:
        with lock:
            worker.start()
            assert started.wait(2)
            assert not finished.wait(0.2)
            assert head(root) != candidate
        worker.join(10)
        assert finished.is_set()
        assert "error" not in result, result.get("error")
        assert result["value"]["commit"] == candidate
        assert head(root) == candidate
    finally:
        if worker.is_alive():
            worker.join(5)


def test_local_accept_rechecks_target_before_fast_forward(local, monkeypatch):
    client, root, _source, jobs, body = local
    use_merge_agent(monkeypatch)
    url, detail = start(client, jobs, body)
    session_id = detail["session"]["id"]
    candidate = detail["session"]["local_candidate"]
    original_validate = agent.conflict_local._validate_candidate
    calls = []

    def validate_then_advance(session, report, expected):
        result = original_validate(session, report, expected)
        calls.append(expected)
        if len(calls) == 2:
            _advance_base(root)
        return result

    monkeypatch.setattr(
        agent.conflict_local, "_validate_candidate", validate_then_advance,
    )
    rejected = client.post(
        url + "/accept", json={"expected_candidate": candidate},
    )
    assert rejected.status_code == 409, rejected.text
    assert len(calls) == 2
    assert head(root) != candidate
    fresh = client.get(url).json()["session"]
    assert fresh["status"] == "awaiting_acceptance"
    assert fresh["pr_state"] == ""
