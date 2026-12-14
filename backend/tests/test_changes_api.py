"""S2 integration on disposable repositories, never the developer's checkout."""
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

import change_files
import changes
from main import create_app
from test_s1_acceptance import BASE, git, make_repo

API = "/api/workbench"


@contextmanager
def client(db):
    with TestClient(create_app(db), base_url=BASE) as c:
        token = c.get(API + "/session").json()["token"]
        c.headers.update({"Origin": BASE, "X-Workbench-Token": token})
        yield c


def post(c, path, payload, code=200):
    response = c.post(API + path, json=payload)
    assert response.status_code == code, response.text
    return response.json()


def manual_approval(c, task, headers=None):
    path = API + f"/repositories/{task['repository_id']}/checks"
    item = dict(id="review", name="人工复核", requirement=task["acceptance"], kind="manual")
    response = c.put(path, headers=headers, json=dict(revision=0, items=[item]))
    assert response.status_code == 200, response.text
    checks = API + f"/changes/{task['id']}/checks"
    state = c.get(checks, headers=headers).json()
    assert not state["eligible"]
    evidence = c.post(checks + "/manual", headers=headers, json=dict(
        snapshot=state["snapshot"], request_id=str(uuid4()), check_id="review",
        status="passed", note="已核对临时仓库预期差异"))
    assert evidence.status_code == 200, evidence.text
    return c.get(checks, headers=headers).json()["approval"]


def decide(c, t, action, code=200, request_id=None, confirmed=True, approval=""):
    return post(c, f"/changes/{t['id']}/{action}", dict(
        request_id=request_id or str(uuid4()), digest=t["digest"], confirmed=confirmed, approval=approval), code)


def wait(c, t, status):
    deadline = monotonic() + 40
    while monotonic() < deadline:
        t = c.get(API + "/changes/" + t["id"]).json()
        if t["status"] not in changes.ACTIVE:
            break
        sleep(.15)
    assert t["status"] == status, t
    return t


def fingerprint(root):
    return (git(root, "rev-parse", "HEAD"), git(root, "ls-files", "--stage"),
            git(root, "status", "--porcelain"), (root / "src/app.py").read_bytes(),
            (root / "notes.txt").read_bytes())


@pytest.fixture
def sample(tmp_path, monkeypatch):
    root = tmp_path / "sample"
    db = tmp_path / "db.sqlite"
    make_repo(root)
    (root / "src/app.py").write_text("staged")
    git(root, "add", "src/app.py")
    (root / "src/app.py").write_text("unstaged")
    (root / "notes.txt").write_text("untouched")
    monkeypatch.setenv("FLOWPILOT_CHANGES", "1")
    with client(db) as c:
        repo = post(c, "/repositories", {"path": str(root)})
    plan = dict(repository_id=repo["id"], goal="修改入口", acceptance="打印 sample", target="sample-result",
                ops=[dict(kind="modify", path="src/app.py", content="print('sample')\n")])
    before = fingerprint(root)
    yield db, root, plan
    assert fingerprint(root) == before


@pytest.mark.parametrize("action,status", [("accept", "accepted"), ("keep", "kept"), ("discard", "discarded")])
def test_dirty_repo_delivery_and_reopen(sample, action, status):
    db, root, plan = sample
    with client(db) as c:
        before = git(root, "worktree", "list")
        t = post(c, "/changes/preview", plan)
        assert not t["workspace"] and git(root, "worktree", "list") == before
        assert t["changes"] and not t["verified"]
        decide(c, t, "attempts", 409, confirmed=False)
        rid = str(uuid4())
        running = decide(c, t, "attempts", request_id=rid)
        assert decide(c, t, "attempts", request_id=rid)["id"] == t["id"]
        decide(c, t, "attempts", 409)
        produced = wait(c, running, "produced")
    with client(db) as c:
        key = produced["id"]
        f, = c.get(API + f"/changes/{key}/diff").json()["files"]
        assert "sample" in f["patch"] and "unstaged" not in f["patch"]
        decide(c, t, action, 409)
        rid = str(uuid4())
        approval = manual_approval(c, produced) if action == "accept" else ""
        result = decide(c, produced, action, request_id=rid, approval=approval)
        assert result["status"] == status and result["verified"] == (action == "accept") and not result["workspace"], result
        assert decide(c, produced, action, request_id=rid, approval=approval) == result
        assert git(root, "worktree", "list") == before
        if action != "discard":
            dest = plan["target"] if action == "accept" else "codex/keep-" + key
            assert result["delivered"] == dest
            assert git(root, "show", dest + ":src/app.py") == b"print('sample')\n"
        else:
            assert not git(root, "branch", "--list", plan["target"])


def test_features_and_authorization(sample, monkeypatch):
    db, root, plan = sample
    with client(db) as c:
        post(c, "/changes/preview", dict(plan, ops=[dict(kind="add", path="../escape", content="x")]), 409)
        t = post(c, "/changes/preview", plan)
        git(root, "branch", plan["target"])
        decide(c, t, "attempts", 409)
        assert c.delete(API + "/repositories/" + plan["repository_id"]).status_code == 409
    monkeypatch.setenv("FLOWPILOT_CHANGES", "0")
    with client(db) as c:
        assert not c.get(API + "/changes").json()["enabled"]
        decide(c, t, "attempts", 403)
        c.headers.pop("X-Workbench-Token")
        assert c.get(API + "/changes").status_code == 403

    monkeypatch.delenv("FLOWPILOT_CHANGES", raising=False)
    with client(db) as c:
        assert c.get(API + "/changes").json()["enabled"]
        # Test optional acceptance and target default generation
        min_plan = {
            "repository_id": plan["repository_id"],
            "goal": "Minimal goal",
            "ops": plan["ops"],
        }
        resp = c.post(API + "/changes/preview", json=min_plan, headers=c.headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["target"].startswith("flowpilot/change-")
        assert data["acceptance"] == "确认差异符合目标，且不破坏现有功能"
        data = resp.json()
        assert data["acceptance"] == "确认差异符合目标，且不破坏现有功能"
        assert data["target"].startswith("flowpilot/change-")


@pytest.mark.parametrize("cancel", [True, False])
def test_error_and_cancel(sample, monkeypatch, cancel):
    db, root, plan = sample
    entered, release = Event(), Event()

    def pause(*args):
        entered.set()
        release.wait(12)
        raise ValueError("模拟失败")

    monkeypatch.setattr(change_files, "apply", pause)
    with client(db) as c:
        other = post(c, "/changes/preview", plan)
        running = decide(c, post(c, "/changes/preview", plan), "attempts")
        try:
            assert entered.wait(25)
            decide(c, other, "attempts", 409)
            if cancel:
                decide(c, running, "cancel")
        finally:
            release.set()
        failed = wait(c, running, "cancelled" if cancel else "failed")
        assert decide(c, failed, "discard")["status"] == "discarded"


def test_target_changed_and_untracked_file_protects_cleanup(sample):
    db, root, plan = sample
    with client(db) as c:
        t = wait(c, decide(c, post(c, "/changes/preview", plan), "attempts"), "produced")
        git(root, "branch", plan["target"])
        decide(c, t, "accept", 409)
        key = API + "/changes/" + t["id"]
        extra = Path(t["workspace"]) / "personal.txt"
        extra.write_text("personal")
        decide(c, c.get(key).json(), "discard", 409)
        assert extra.read_text() == "personal"
        assert "personal.txt" in c.get(key).json()["extras"]
        extra.unlink()
        assert decide(c, c.get(key).json(), "discard")["status"] == "discarded"
        assert git(root, "rev-parse", plan["target"]) == git(root, "rev-parse", "HEAD")


def test_recovery_after_ref_update_does_not_redeliver(sample):
    db, root, plan = sample
    with client(db) as c:
        git(root, "branch", plan["target"])
        t = wait(c, decide(c, post(c, "/changes/preview", plan), "attempts"), "produced")
        t.update(destination=t["target"], action="accept")
        with c.app.state.connect() as conn:
            changes.save(conn, t, "delivering")
        changes.change_git.deliver(t["root"], t["head"], t["branch"], t["target"], t["target_old"], t["candidate"])
    with client(db) as c:
        item = c.get(API + "/changes/" + t["id"]).json()
        assert item["status"] == "accepted" and item["delivered"] == plan["target"]
        assert Path(item["workspace"]).is_dir()
        decide(c, item, "accept", 409)
        changes.cleanup(item)
        git(root, "update-ref", "-d", "refs/flowpilot/" + item["id"], item["candidate"])


def test_agent_approval_scope_and_single_request(sample, monkeypatch):
    db, root, plan = sample
    info = dict(ready=True, model="test", destination="https://example.invalid", fingerprint="first")
    sent = []

    def reply(conn, fingerprint, body):
        sent.append(body)
        return '{"replacement":"print(42)"}', {"total_tokens": 11}

    monkeypatch.setattr(changes.aliyun_adapter, "probe", lambda conn: info.copy())
    monkeypatch.setattr(changes.aliyun_adapter, "execute", reply)
    plan.update(executor="aliyun", selection=dict(path="src/app.py", start=1, end=1))
    with client(db) as c:
        post(c, "/changes/preview", plan, 409)
        del plan["ops"]
        draft = post(c, "/changes/preview", plan)
        decide(c, draft, "attempts", 409)
        route = "/changes/" + draft["id"] + "/attempts"
        body = dict(confirmed=True, allow_external=True, request_id=str(uuid4()), digest=draft["digest"])
        info["fingerprint"] = "changed"
        post(c, route, body, 409)
        assert not sent
        info["fingerprint"] = "first"
        running = post(c, route, body)
        assert post(c, route, body)["id"] == running["id"]
        produced = wait(c, running, "produced")
        assert len(sent) == 1 and sent[0]["messages"] == draft["agent"]["messages"]
        assert produced["usage"] == {"total_tokens": 11}
        assert (Path(produced["workspace"]) / "src/app.py").read_text() == "print(42)\n"
        assert decide(c, produced, "discard")["status"] == "discarded"
