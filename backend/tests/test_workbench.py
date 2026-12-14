import json
from concurrent.futures import ThreadPoolExecutor
from time import sleep
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import codex_adapter
import repositories
from main import create_app

BASE = "http://127.0.0.1:8111"
API = "/api/workbench"
REPORT = dict(summary="入口", references=[dict(path="test.py", line=1, reason="入口")],
              plan=["按项目保存"], checks=["重启"], unknowns=[])


def client(db):
    c = TestClient(create_app(db), base_url=BASE + API + "/", headers={"Origin": BASE})
    c.headers["X-Workbench-Token"] = c.get("session").json()["token"]
    return c


@pytest.fixture
def setup(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    c = client(db)
    repo = dict(head="a" * 40, files=["test.py"], branch="main", root=str(tmp_path), changes=[])
    monkeypatch.setattr(repositories, "inspect_repo", lambda path: repo)
    monkeypatch.setattr(repositories, "snapshot", lambda *args: {"test.py": "private_fixture_body"})
    caps = dict(ready=True, version="fixture", reason="未验证隔离")
    monkeypatch.setattr(codex_adapter, "probe", lambda: caps)
    calls = []

    def execute(prompt):
        calls.append(prompt)
        return json.dumps(REPORT)

    def execute_agent(root_arg, head_arg, goal_arg, acceptance_arg, focus_files=None, timeout=240):
        return codex_adapter.execute(goal_arg)

    monkeypatch.setattr(codex_adapter, "execute", execute)
    monkeypatch.setattr(codex_adapter, "execute_agent", execute_agent)
    key = c.post("repositories", json={"path": str(tmp_path)}).json()["id"]
    draft = dict(repository_id=key, goal="分析", files=["test.py"], acceptance="保留历史", tool="codex")
    return c, db, draft, repo, caps, calls


def prepare(c, draft):
    response = c.post("tasks/preview", json=draft)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert draft["goal"] in preview["prompt"]
    return "tasks/" + preview["id"], dict(request_id=str(uuid4()), confirmation=preview["confirmation"],
                                          confirmed=True, allow_external=True)


def test_binding_does_not_follow_changed_git_root(setup):
    c, _, draft, repo, _, calls = setup
    original = repo["root"]
    path, data = prepare(c, draft)
    repo["root"] = original + "-other"
    stale, = c.get("repositories").json()
    assert stale["root"] == original and stale["error"] and not stale["files"]
    assert c.post("tasks/preview", json=draft).status_code == 422
    assert c.post(path + "/attempts", json=data).status_code == 422
    assert calls == []


def wait_result(c, path):
    for _ in range(100):
        task = c.get(path).json()
        if task["status"] != "running":
            return task
        sleep(.02)
    pytest.fail("任务超时")


def test_origin_token_and_rollback(setup, monkeypatch):
    c, db, *_ = setup
    for headers in ({"Host": "example.org"}, {"Origin": "http://other"},
                    {"Sec-Fetch-Site": "cross-site"}, {"X-Workbench-Token": "bad"}):
        assert c.get("tasks", headers=headers).status_code == 403
    monkeypatch.setenv("FLOWPILOT_WORKBENCH", "0")
    assert TestClient(create_app(db)).get(API + "/session").status_code == 404


def test_approval_and_version_change(setup):
    c, db, draft, repo, caps, calls = setup
    draft_no_acc = {**draft}
    draft_no_acc.pop("acceptance", None)
    res_prev = c.post("tasks/preview", json=draft_no_acc)
    assert res_prev.status_code == 200
    assert "指出相关代码位置与依据，给出清晰的实施与验收步骤" in res_prev.json()["prompt"]

    path, data = prepare(c, draft)
    for flag in ("confirmed", "allow_external"):
        assert c.post(path + "/attempts", json={**data, flag: False}).status_code == 403
    caps["ready"] = False
    assert c.post(path + "/attempts", json=data).status_code == 409
    caps["ready"] = True
    repo["head"] = "b" * 40
    assert c.post(path + "/attempts", json=data).status_code == 409
    repo["head"] = "a" * 40
    caps["version"] = "changed"
    assert c.post(path + "/attempts", json=data).status_code == 409
    assert client(db).post(path + "/attempts", json=data).status_code == 409
    assert c.delete("repositories/" + draft["repository_id"]).is_success
    assert c.post(path + "/attempts", json=data).status_code == 409
    assert c.get(path).is_success
    assert not calls and b"private_fixture_body" not in db.read_bytes()


def test_concurrent_duplicate_restart_retry(setup):
    c, db, draft, repo, caps, calls = setup
    path, data = prepare(c, draft)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: c.post(path + "/attempts", json=data), range(2)))
    assert all(r.status_code == 202 for r in results)
    assert results[0].json() == results[1].json()
    assert wait_result(c, path)["attempts"][0]["report"] == REPORT
    assert len(calls) == 1 and repo["root"] not in calls[0]
    assert c.post(path + "/attempts", json={**data, "request_id": str(uuid4())}).status_code == 409
    reopened = client(db)
    assert reopened.get("tasks").json()[0]["status"] == "completed"
    draft["task_id"] = path.split("/")[-1]
    _, retry = prepare(reopened, draft)
    assert reopened.post(path + "/attempts", json=retry).status_code == 202
    task = wait_result(reopened, path)
    assert [a["number"] for a in task["attempts"]] == [1, 2]
    assert [e["status"] for e in task["events"]] == ["draft", "running", "completed"] * 2
    assert b"private_fixture_body" not in db.read_bytes()


@pytest.mark.parametrize("bad", ["not json", json.dumps({**REPORT, "references": [
    dict(path="test.py", line=2, reason="无效")]}), json.dumps({**REPORT, "references": [
        dict(path="../other", line=1, reason="越界")]}), None])
def test_reject_bad_reports(setup, monkeypatch, bad):
    c, db, draft, *_ = setup
    path, data = prepare(c, draft)

    def run(prompt):
        if bad is None:
            raise TimeoutError("private_fixture_body")
        return bad

    monkeypatch.setattr(codex_adapter, "execute", run)
    assert c.post(path + "/attempts", json=data).status_code == 202
    result = wait_result(c, path)
    assert result["status"] == "failed" and result["attempts"][0]["error"]
    assert b"private_fixture_body" not in db.read_bytes()


def test_recovery(setup, monkeypatch):
    c, db, draft, *_ = setup
    path, data = prepare(c, draft)
    monkeypatch.setattr(c.app.state.run_workers, "submit", lambda *args: None)
    assert c.post(path + "/attempts", json=data).status_code == 202
    assert client(db).get(path).json()["status"] == "interrupted"


def test_cli_absent_and_unverified(monkeypatch):
    monkeypatch.setattr(codex_adapter, "executable", lambda: None)
    assert not codex_adapter.probe()["installed"]
    with pytest.raises(RuntimeError):
        codex_adapter.execute("blocked")



def test_block_secret_and_expired_confirmation(setup):
    c, db, draft, *_ = setup
    secret = "sk-" + "x" * 24
    assert c.post("tasks/preview", json={**draft, "goal": secret}).status_code == 422
    assert secret.encode() not in db.read_bytes()
    path, data = prepare(c, draft)
    with c.app.state.connect() as conn:
        conn.execute("UPDATE wb_confirmation SET expires=0")
    assert c.post(path + "/attempts", json=data).status_code == 409


def test_cli_logged_out(monkeypatch):
    from subprocess import CompletedProcess
    monkeypatch.setattr(codex_adapter, "executable", lambda: "fixture")
    monkeypatch.setattr(codex_adapter.subprocess, "run", lambda args, **kw:
                        CompletedProcess(args, 0, b"codex-cli test", b"") if "--version" in args
                        else CompletedProcess(args, 1, b"", b"Not logged in"))
    state = codex_adapter.probe()
    assert state["installed"] and state["auth"] == "未登录" and not state["ready"]


def test_isolation_check_is_explicit_and_never_approves(setup, monkeypatch):
    import wsl_fixture
    c, db, draft, repo, caps, calls = setup
    caps["ready"] = False
    modes = []

    def fixture(mode):
        modes.append(mode)
        if mode == "normal":
            return {"checks": {"input_readonly": True}, "cli": {"version": None}}

    monkeypatch.setattr(wsl_fixture, "run", fixture)
    assert c.get("tools/codex").json()["ready"] is False and not modes
    assert c.post("tools/isolation-test", headers={"Origin": "http://other"}).status_code == 403
    assert not modes
    assert c.post("tools/isolation-test").json()["approved"] is False
    assert modes == ["abort", "normal"]
    assert c.get("tools/codex").json()["ready"] is False and not calls

    def unavailable(mode):
        raise OSError("private details")

    monkeypatch.setattr(wsl_fixture, "run", unavailable)
    failed = c.post("tools/isolation-test")
    assert failed.status_code == 409 and "private details" not in failed.text


def test_transport_check_is_separate_from_user_tasks(setup, monkeypatch):
    c, db, draft, repo, caps, calls = setup
    caps["ready"] = False
    diagnostic = dict(ready=False, transport="app-server", report_valid=True)
    monkeypatch.setattr(codex_adapter, "check_transport", lambda: diagnostic)
    assert c.post("tools/codex/check", headers={"Origin": "http://other"}).status_code == 403
    assert c.post("tools/codex/check").json() == diagnostic
    assert not c.get("tasks").json() and not calls
    assert not c.get("tools/codex").json()["ready"]

    def fail():
        raise RuntimeError("private stdout")
    monkeypatch.setattr(codex_adapter, "check_transport", fail)
    failure = c.post("tools/codex/check")
    assert failure.status_code == 409 and "private stdout" not in failure.text


@pytest.fixture
def aliyun_task(setup, monkeypatch):
    import aliyun_adapter
    c, db, draft, repo, caps, calls = setup
    draft.update(tool="aliyun", ranges={"test.py": "2"})
    caps.update(model="demo", fingerprint="opaque-ref", destination="https://mock.invalid")
    monkeypatch.setattr(aliyun_adapter, "probe", lambda conn: dict(caps))
    monkeypatch.setattr(repositories, "snapshot", lambda *args: {"test.py": "excluded\nprivate_fixture_body\n"})

    def execute(conn, fingerprint, body):
        calls.append((fingerprint, body))
        ref = dict(REPORT["references"][0], line=2)
        return json.dumps(dict(REPORT, references=[ref])), {"total_tokens": 7}
    monkeypatch.setattr(aliyun_adapter, "execute", execute)
    return c, db, draft, caps, calls


def test_api_preview_exact_body_and_reopen(aliyun_task):
    c, db, draft, caps, calls = aliyun_task
    assert "fingerprint" not in c.get("tools/aliyun").json()
    preview = c.post("tasks/preview", json=draft).json()
    assert preview["tool"] == "aliyun" and preview["ready"]
    assert "opaque-ref" not in str(preview)
    assert "excluded" not in preview["prompt"] and "2: private_fixture_body" in preview["prompt"]
    assert not calls
    path = "tasks/" + preview["id"]
    data = dict(request_id=str(uuid4()), confirmation=preview["confirmation"],
                confirmed=True, allow_external=True)
    for field in ["allow_external", "confirmed"]:
        assert c.post(path + "/attempts", json={**data, field: False}).status_code == 403
    assert not calls
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: c.post(path + "/attempts", json=data), range(2)))
    assert [r.status_code for r in results] == [202, 202]
    assert results[0].json() == results[1].json()
    assert wait_result(c, path)["status"] == "completed"
    assert calls == [("opaque-ref", json.loads(preview["prompt"]))]
    task = client(db).get(path).json()
    assert task["ranges"] == draft["ranges"] and task["tool"] == "aliyun"
    attempt, = task["attempts"]
    assert attempt["model"] == "demo" and attempt["tool"] == "aliyun"
    assert attempt["usage"] == {"total_tokens": 7}
    assert b"private_fixture_body" not in db.read_bytes()


@pytest.mark.parametrize("ranges", [{"other.py": "1"}, {"test.py": "3"}, {"test.py": "0"},
                                     {"test.py": "2-1"}, {"test.py": "1-2,2"}, {"test.py": "1,"}])
def test_unapproved_lines_blocked(aliyun_task, ranges):
    c, db, draft, caps, calls = aliyun_task
    assert c.post("tasks/preview", json={**draft, "ranges": ranges}).status_code == 422
    assert not calls


def test_two_clicks_with_distinct_ids_consume_one_confirmation(aliyun_task):
    c, _, draft, _, calls = aliyun_task
    path, data = prepare(c, draft)
    requests = [data, {**data, "request_id": str(uuid4())}]
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda body: c.post(path + "/attempts", json=body), requests))
    assert sorted(r.status_code for r in responses) == [202, 409]
    result = wait_result(c, path)
    assert result["status"] == "completed"
    assert len(result["attempts"]) == len(calls) == 1


def test_api_key_change_or_mode_switch_requires_reapproval(aliyun_task):
    c, db, draft, caps, calls = aliyun_task
    path, data = prepare(c, draft)
    caps["fingerprint"] = "rotated"
    assert c.post(path + "/attempts", json=data).status_code == 409
    changed = dict(draft, task_id=path.split("/")[-1], tool="codex", ranges={})
    assert c.post("tasks/preview", json=changed).status_code == 409
    assert not calls


def test_api_unselected_line_invalidates_report(aliyun_task, monkeypatch):
    import aliyun_adapter
    c, db, draft, caps, calls = aliyun_task
    monkeypatch.setattr(aliyun_adapter, "execute", lambda *args: (json.dumps(REPORT), {"total_tokens": 19}))
    path, data = prepare(c, draft)
    assert c.post(path + "/attempts", json=data).status_code == 202
    attempt, = wait_result(c, path)["attempts"]
    assert attempt["status"] == "failed" and not attempt["report"]
    assert attempt["usage"]["total_tokens"] == 19


def test_previous_workbench_drafts_remain_codex(tmp_path):
    import sqlite3
    import workbench
    db = tmp_path / "prior.db"
    with sqlite3.connect(db) as conn:
        conn.executescript(workbench.SCHEMA)
        conn.execute("INSERT INTO wb_task VALUES('old','r','root','goal','checks','[]','head','d','draft')")
    old = client(db).get("tasks/old").json()
    assert old["tool"] == "codex" and old["ranges"] == {}
