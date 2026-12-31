from pathlib import Path
from types import SimpleNamespace

import pytest

import conflict_agent as agent
from test_conflict_resolution import _advance_base, _client, _git, _repo


API = "/api/workbench/conflict-agents"


def head(path):
    return agent.triage._git(path, "rev-parse", "HEAD").strip()


@pytest.fixture
def local(tmp_path, monkeypatch):
    root, source = _repo(tmp_path)
    client = _client(tmp_path)
    jobs = []
    monkeypatch.setattr(client.app.state.workbench_scheduler, "enqueue", lambda **job: jobs.append(job["runner"]))
    monkeypatch.setattr(agent.github_pr, "_workspace", lambda *args, **kwargs: pytest.fail("GitHub"))
    monkeypatch.setattr(agent, "run_cli_harness", lambda **kwargs: pytest.fail("unexpected CLI"))
    original = agent.git_tree._run

    def offline(directory, args, *positional, **options):
        if args[0] == "fetch":
            assert args[1:4] == ["--no-tags", "--no-write-fetch-head", "--"]
            assert Path(args[4]).is_dir() and Path(args[4]).name.startswith("fp-conflict-")
        assert args[0] not in ("push", "ls-remote", "pull")
        return original(directory, args, *positional, **options)

    monkeypatch.setattr(agent.git_tree, "_run", offline)
    (source / "README.md").write_text("feature\n", encoding="utf-8")
    _git(source, "commit", "-am", "feature")
    body = dict(repo=str(root), source="feature/conflict", source_sha=head(source), target="main", confirm=True)
    yield client, root, source, jobs, body
    for job in jobs:
        job()


def start(client, jobs, body):
    response = client.post(API + "/local", json=body)
    assert response.status_code == 202, response.text
    url = API + "/sessions/" + response.json()["session_id"]
    jobs.pop(0)()
    detail = client.get(url).json()
    assert detail["session"]["status"] == "awaiting_acceptance", detail["session"]["last_error"]
    return url, detail


def test_local_merge_isolated_and_approved(local):
    client, root, source, jobs, body = local
    _git(root, "remote", "add", "origin", str(root.parent / "unreachable"))
    options = client.get(API + "/local/worktrees", params={"repo": str(root)}).json()
    assert {item["branch"] for item in options["worktrees"]} == {"feature/conflict", "main"}
    base = head(root)
    url, detail = start(client, jobs, body)
    session = detail["session"]
    candidate = session["local_candidate"]
    assert head(Path(session["worktree_path"])) == candidate
    assert session["pr_number"] is None and not session["pr_url"]
    assert head(root) == base and head(source) == body["source_sha"]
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


def test_unchecked_main_runs_project_gate_before_fast_forward(local):
    client, root, source, jobs, body = local
    _git(root, "switch", "-c", "personal")
    current = head(root)
    (source / "test_feature.py").write_text("def test_ok():\n    assert True\n")
    _git(source, "add", "test_feature.py")
    _git(source, "commit", "-m", "cover feature")
    options = client.get(API + "/local/worktrees", params={"repo": str(source)}).json()
    assert options["worktrees"][0]["branch"] == "main" and options["worktrees"][0]["target_only"]
    url, detail = start(client, jobs, {**body, "source_sha": head(source)})
    assert detail["triage"]["tests"] and detail["triage"]["status"] == "passed"
    candidate = detail["session"]["local_candidate"]
    response = client.post(url + "/accept", json={"expected_candidate": candidate})
    assert response.status_code == 200, response.text
    assert agent.git_tree._local_branch_tip(root, "main") == candidate
    assert head(root) == current and not (root / "test_feature.py").exists()


@pytest.mark.parametrize("changed", ["source", "target", "candidate"])
def test_reject_changed_worktree(local, changed):
    client, root, source, jobs, body = local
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


def test_local_conflict_and_serial_queue(local, monkeypatch):
    client, root, source, jobs, body = local
    _advance_base(root)
    base = head(root)
    second = root.parent / "second"
    _git(root, "worktree", "add", "-b", "feature/second", str(second), "main")
    (second / "second.md").write_text("two")
    _git(second, "add", "second.md")
    _git(second, "commit", "-m", "second")

    def repair(**kwargs):
        assert "本机合并 feature/conflict 到 main" in kwargs["prompt"]
        path = Path(kwargs["worktree_path"])
        assert path not in (root, source) and "<<<<<<<" in (path / "README.md").read_text()
        (path / "README.md").write_text("updated base\nfeature\n")
        return SimpleNamespace(ok=True, text="已保留双方内容", error="", status="completed")

    monkeypatch.setattr(agent, "run_cli_harness", repair)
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
