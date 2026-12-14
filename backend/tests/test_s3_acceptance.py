"""S3.4 backend integration and failure drills on disposable Git repositories."""
import os
from pathlib import Path
import shutil
import subprocess
from time import monotonic, sleep
from uuid import uuid4

import pytest

from test_changes_api import API, client, decide, post, wait
from test_s1_acceptance import git, make_repo


def _node_project(root: Path, name: str, expected: str):
    make_repo(root)
    (root / "package.json").write_text('{"name":"%s","private":true}\n' % name, encoding="utf-8")
    (root / "src").mkdir(exist_ok=True)
    (root / "test").mkdir()
    (root / "src" / "filter.js").write_text(
        "exports.filter = (items, category) => items.filter(item => item.category === category);\n",
        encoding="utf-8")
    (root / "test" / "filter.test.js").write_text(
        "const {test} = require('node:test');\nconst assert = require('node:assert/strict');\n"
        "const {filter} = require('../src/filter');\n"
        "test('filters only this project category', () => {\n"
        "  const rows = [{category:'%s', id:1}, {category:'other', id:2}];\n"
        "  assert.deepEqual(filter(rows, '%s').map(x => x.id), [1]);\n});\n" % (expected, expected),
        encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-qm", "seed node filter project")


@pytest.fixture
def isolated_worktrees(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    roots = []
    yield roots
    for root in roots:
        if not root.exists():
            continue
        listing = git(root, "worktree", "list", "--porcelain").decode("utf-8", "replace")
        paths = [line.removeprefix("worktree ") for line in listing.splitlines()
                 if line.startswith("worktree ")]
        for path in paths:
            if Path(path).resolve() != root.resolve():
                git(root, "worktree", "remove", "--force", path)
        git(root, "worktree", "prune")


def _make_change(c, repo, root, label, code):
    draft = post(c, "/changes/preview", {
        "repository_id": repo["id"], "goal": "修复 %s 项目筛选" % label,
        "acceptance": "node --test 全部通过", "target": "s3/" + label,
        "ops": [{"kind": "modify", "path": "src/filter.js", "content": code}],
    })
    produced = wait(c, decide(c, draft, "attempts"), "produced")
    return produced


def _checks(c, task):
    return API + "/changes/" + task["id"] + "/checks"


def _configure(c, repo, checks):
    url = API + "/repositories/" + repo["id"] + "/checks"
    current = c.get(url)
    assert current.status_code == 200, current.text
    result = c.put(url, json={"revision": current.json()["revision"], "items": checks})
    assert result.status_code == 200, result.text
    return result.json()


def _run(c, task, check_id):
    base = _checks(c, task)
    route = base.removeprefix(API)
    preview = post(c, route + "/preview", {"check_id": check_id})
    assert preview["argv"] and preview["cwd"] and preview["timeout"]
    response = c.post(base + "/runs", json={
        "check_id": check_id, "confirmation": preview["confirmation"], "confirmed": True,
        "request_id": str(uuid4()),
    })
    assert response.status_code in (200, 202), response.text
    run = response.json()
    assert run["status"] == "running", run
    deadline = monotonic() + 60
    while monotonic() < deadline:
        state = c.get(base)
        assert state.status_code == 200, state.text
        item = next(x for x in state.json()["items"] if x["id"] == check_id)
        if item["status"] not in ("running", "not_run"):
            assert item["latest"] and item["latest"]["id"] == run["id"]
            return state.json(), item, item["latest"]
        sleep(.1)
    pytest.fail("检查运行超时")


def _item(name="Node 回归", check_id="node_test", required=True):
    return {"id": check_id, "name": name, "requirement": "独立项目筛选条件正确",
            "kind": "test", "required": required, "argv": ["node", "--test"],
            "cwd": ".", "timeout": 30}


def _accept(c, task, checks, code=200):
    response = c.post(API + "/changes/" + task["id"] + "/accept", json={
        "request_id": str(uuid4()), "digest": task["digest"], "confirmed": True,
        "approval": checks["approval"],
    })
    assert response.status_code == code, response.text
    return response


def test_s3_acceptance_offline_revise_stale_evidence_and_delivery(tmp_path, monkeypatch, isolated_worktrees):
    """Two real repos prove independent checks, approval gates and byte-level staleness."""
    monkeypatch.setenv("FLOWPILOT_CHANGES", "1")
    monkeypatch.setenv("PATH", str(Path(shutil.which("node")).parent) + os.pathsep + os.environ["PATH"])
    roots = [tmp_path / "alpha", tmp_path / "beta"]
    _node_project(roots[0], "alpha", "alpha")
    _node_project(roots[1], "beta", "beta")
    isolated_worktrees.extend(roots)
    db = tmp_path / "s3.sqlite3"
    # The clean baseline respects each project's argument; the alpha candidate
    # accidentally borrows beta's criterion and must fail its own project test.
    code_broken = "exports.filter = (items, category) => items.filter(item => item.category === 'beta');\n"
    # Equivalent repaired implementation, intentionally distinct from baseline
    # so the offline change operation always represents an actual candidate.
    code_fixed = "exports.filter = (items, category) => items.filter(({category: value}) => value === category);\n"

    with client(db) as c:
        repos = [post(c, "/repositories", {"path": str(root)}) for root in roots]
        # Per repository checklist revision and item configuration must remain isolated.
        alpha_checks = [_item("Alpha Node", "alpha_node")]
        beta_checks = [_item("Beta Node", "beta_node")]
        _configure(c, repos[0], alpha_checks)
        _configure(c, repos[1], beta_checks)
        assert c.get(API + "/repositories/" + repos[0]["id"] + "/checks").json()["items"][0]["id"] == "alpha_node"
        assert c.get(API + "/repositories/" + repos[1]["id"] + "/checks").json()["items"][0]["id"] == "beta_node"

        task = _make_change(c, repos[0], roots[0], "alpha", code_broken)
        beta_task = _make_change(c, repos[1], roots[1], "beta", code_fixed)
        assert c.get(_checks(c, task)).json()["snapshot"]
        beta_state, beta_item, beta_run = _run(c, beta_task, "beta_node")
        assert beta_run["baseline"]["status"] == "passed", beta_run
        assert beta_item["status"] == "passed", beta_item
        assert beta_state["revision"] == 1
        state, failed_item, failed = _run(c, task, "alpha_node")
        assert failed["baseline"]["status"] == "passed", failed
        assert failed_item["status"] == "failed", failed_item
        assert any(r["status"] == "failed" for r in state["history"])
        assert _accept(c, task, state, code=409).status_code == 409

        # Return the failed candidate; offline revision supplies an ops replacement.
        returned = c.post(API + "/changes/" + task["id"] + "/revise", json={
            "digest": task["digest"], "request_id": str(uuid4()), "confirmed": True,
            "feedback": "按各项目自己的 category 参数筛选", "ops": [
                {"kind": "modify", "path": "src/filter.js", "content": code_fixed}],
        })
        assert returned.status_code == 200, returned.text
        revised = returned.json()
        assert revised["id"] == task["id"] and revised["status"] == "draft"
        assert c.get(_checks(c, revised)).json()["history"]
        decided = wait(c, decide(c, revised, "attempts"), "produced")
        state, passed_item, passed = _run(c, decided, "alpha_node")
        assert passed["baseline"]["status"] == "passed", passed
        assert passed_item["status"] == "passed", passed_item
        assert any(r["status"] == "failed" for r in state["history"])
        assert any(r["status"] == "passed" for r in state["history"])

        # A same-size edit in the accepted worktree invalidates the current evidence.
        workspace = Path(decided["workspace"])
        source = workspace / "src" / "filter.js"
        original = source.read_bytes()
        stamp = source.stat()
        try:
            source.write_bytes(original.replace(b"category", b"categ0ry"))
            os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            stale = c.get(_checks(c, decided)).json()
            assert stale["snapshot"] != state["snapshot"]
            assert stale["items"][0]["status"] in ("stale", "not_run", "blocked")
            _accept(c, decided, state, code=409)
        finally:
            source.write_bytes(original)
            os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

        restored = c.get(_checks(c, decided)).json()
        assert restored["snapshot"] == state["snapshot"]
        _, final_item, _ = _run(c, decided, "alpha_node")
        assert final_item["status"] == "passed"
        latest_checks = c.get(_checks(c, decided)).json()
        accepted_response = _accept(c, decided, latest_checks)
        assert accepted_response.status_code == 200, accepted_response.text
        accepted = c.get(API + "/changes/" + decided["id"]).json()
        assert accepted["verified"] is True
        assert accepted["review"]["approval"] == latest_checks["approval"]
        assert git(roots[0], "show", "s3/alpha:src/filter.js").decode() == code_fixed
        assert c.get(_checks(c, decided)).json()["history"]
        decide(c, beta_task, "discard")


def test_manual_skip_checklist_change_and_empty_list_gates(tmp_path, monkeypatch, isolated_worktrees):
    monkeypatch.setenv("FLOWPILOT_CHANGES", "1")
    root = tmp_path / "manual"
    _node_project(root, "manual", "manual")
    isolated_worktrees.append(root)
    with client(tmp_path / "manual.sqlite3") as c:
        repo = post(c, "/repositories", {"path": str(root)})
        manual = _item("人工验收", "manual_check")
        manual.update(kind="manual", required=True)
        manual.pop("argv")
        manual.pop("cwd")
        manual.pop("timeout")
        _configure(c, repo, [manual])
        produced = _make_change(c, repo, root, "manual", "exports.filter = (items, category) => items.filter(({category: value}) => value === category);\n")
        checks_url = _checks(c, produced)
        snap = c.get(checks_url).json()["snapshot"]
        for status in ("passed", "failed"):
            response = c.post(checks_url + "/manual", json={"check_id": "manual_check", "snapshot": snap,
                "request_id": str(uuid4()), "status": status, "note": "已核对需求与输出"})
            assert response.status_code == 200, response.text
        assert c.get(checks_url).json()["items"][0]["status"] == "failed"
        response = c.post(checks_url + "/manual", json={"check_id": "manual_check", "snapshot": snap,
            "request_id": str(uuid4()), "status": "skipped", "note": "跳过以演练"})
        assert response.status_code == 200, response.text

        # Checklist revision invalidates all prior evidence; an empty checklist cannot authorize.
        _configure(c, repo, [manual, _item("补充项", "extra_check")])
        changed = c.get(checks_url).json()
        assert changed["snapshot"] != snap
        assert all(item["status"] in ("not_run", "stale", "blocked") for item in changed["items"])
        _configure(c, repo, [])
        empty = c.get(checks_url).json()
        assert empty["items"] == []
        _accept(c, produced, empty, code=409)
        assert c.get(checks_url).json()["snapshot"] in ("", empty["snapshot"])
