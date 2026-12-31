from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

import conflict_agent as agent
import conflict_refs
import github_pr
from test_conflict_resolution import _advance_base, _client, _git, _repo, _requirement


API = "/api/workbench/conflict-agents"


def head(path, ref="HEAD"):
    return subprocess.check_output(
        ["git", "-C", str(path), "rev-parse", ref], text=True,
    ).strip()


def _pull(
    number, head_sha, *, merged=False, head_repo="owner/repo",
    head_ref="feature/conflict", base_ref="main", state="open",
):
    return {
        "number": number,
        "title": "PR 冲突标题",
        "body": "PR 描述中的验收要求",
        "state": state,
        "merged": merged,
        "html_url": f"https://github.test/pr/{number}",
        "base": {"ref": base_ref, "repo": "owner/repo"},
        "head": {
            "ref": head_ref,
            "repo": head_repo,
            "sha": head_sha,
        },
    }


def _remote_flow(tmp_path, monkeypatch):
    root, worktree = _repo(tmp_path)
    _advance_base(root)
    (worktree / "README.md").write_text("feature\n", encoding="utf-8")
    _git(worktree, "commit", "-am", "feature")
    feature_sha = subprocess.check_output(
        ["git", "-C", str(worktree), "rev-parse", "HEAD"], text=True,
    ).strip()
    base_sha = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"], text=True,
    ).strip()
    remote = tmp_path / "remote.git"
    remote.mkdir()
    _git(remote, "init", "--bare")
    _git(root, "remote", "add", "origin", str(remote))
    _git(root, "push", "origin", "main", "feature/conflict")
    _git(root, "push", "origin", f"{feature_sha}:refs/pull/42/head")
    workspace = {
        "path": root,
        "origin_remote": "origin",
        "upstream_remote": "origin",
        "origin": {"full_name": "owner/repo", "remote": "origin", "default_branch": "main"},
        "upstream": {"full_name": "owner/repo", "remote": "origin", "default_branch": "main"},
        "base": {
            "full_name": "owner/repo", "remote": "origin", "default_branch": "main",
            "owner": "owner", "name": "repo", "git_url": str(remote),
        },
        "is_fork": False,
    }
    monkeypatch.setattr(github_pr, "_workspace", lambda repo=None, require_upstream=False: workspace)
    monkeypatch.setattr(github_pr, "get_pull", lambda *a, **k: {"pull": _pull(42, feature_sha)})
    client = _client(tmp_path)
    req_id = _requirement(client, root, worktree)
    return {
        "client": client, "root": root, "worktree": worktree, "remote": remote,
        "base": base_sha, "source": feature_sha, "req": req_id,
        "workspace": workspace,
    }


def _insert_github_pr_session(
    client, flow, *, head_repo="owner/repo", pub_ok=1,
):
    session_id = str(agent.uuid4())
    now = agent._now()
    with client.app.state.connect() as conn:
        conn.execute(
            """INSERT INTO wb_conflict_session(
                   id,requirement_id,source_kind,repo_root,worktree_path,
                   branch,base_branch,base_remote,pr_number,pr_head_ref,
                   pr_head_repo,pr_head_sha,pub_ok,pr_url,pr_title,pr_body,
                   pr_state,status,created,updated
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                session_id, "github:owner/repo#42", "github_pr",
                str(flow["root"].resolve()), str(flow["worktree"].resolve()),
                "feature/conflict", "main", "origin", 42, "feature/conflict",
                head_repo, flow["source"], pub_ok,
                "https://github.test/pull/42", "PR 冲突标题",
                "PR 描述中的验收要求", "open", "ready", now, now,
            ),
        )
        conn.commit()
    return session_id


def _candidate_agent(calls):
    def run_agent(**kwargs):
        calls.append(kwargs)
        path = Path(kwargs["worktree_path"])
        assert path.name.startswith("edit-")
        assert subprocess.check_output(
            ["git", "-C", str(path), "remote"], text=True,
        ).strip() == ""
        merged = subprocess.run(
            ["git", "-C", str(path), "merge", "--no-ff", "refs/flowpilot/remote-base"],
            text=True, capture_output=True,
        )
        assert merged.returncode != 0
        (path / "README.md").write_text("updated base\nfeature\n", encoding="utf-8")
        _git(path, "add", "README.md")
        _git(path, "commit", "-m", "Merge main and resolve conflict")
        return SimpleNamespace(
            ok=True, text="已解决冲突并自测通过", error="",
            status="completed", metadata={},
        )

    return run_agent


def test_requirement_agent_owned_merge_and_manual_acceptance(tmp_path, monkeypatch):
    flow = _remote_flow(tmp_path, monkeypatch)
    client = flow["client"]
    created = client.post(f"{API}/from-requirement/{flow['req']}")
    assert created.status_code == 200, created.text
    session = created.json()["session"]
    assert session["pub_ok"] == 1
    session_id = session["id"]
    calls = []

    def run_agent(**kwargs):
        calls.append(kwargs)
        path = Path(kwargs["worktree_path"])
        assert path.name.startswith("edit-")
        assert subprocess.check_output(
            ["git", "-C", str(path), "remote"], text=True,
        ).strip() == ""
        assert head(path, "refs/flowpilot/remote-base") == flow["base"]
        assert head(path, "refs/flowpilot/remote-source") == flow["source"]
        merged = subprocess.run(
            ["git", "-C", str(path), "merge", "--no-ff", "refs/flowpilot/remote-base"],
            text=True, capture_output=True,
        )
        assert merged.returncode != 0
        (path / "README.md").write_text("updated base\nfeature\n", encoding="utf-8")
        _git(path, "add", "README.md")
        _git(path, "commit", "-m", "Merge main into requirement branch")
        return SimpleNamespace(
            ok=True, text="已解决冲突并自测通过", error="",
            status="completed", metadata={},
        )

    monkeypatch.setattr(agent, "run_cli_harness", run_agent)
    monkeypatch.setattr(agent, "_build_env_overrides", lambda *args: {})
    client.app.state.workbench_scheduler.enqueue = lambda **job: job["runner"]()
    response = client.post(f"{API}/sessions/{session_id}/run", json={})
    assert response.status_code == 202, response.text
    detail = client.get(f"{API}/sessions/{session_id}").json()
    state = detail["session"]
    report = detail["triage"]
    assert state["status"] == "awaiting_acceptance", state["last_error"]
    assert report["status"] == "agent_review"
    assert report["agent_owned"] is True
    assert report["base"] == flow["base"] and report["source_head"] == flow["source"]
    candidate = report["committed"]
    assert candidate != flow["source"]
    assert head(flow["root"], "main") == flow["base"]
    assert head(flow["worktree"]) == candidate
    assert "refs/flowpilot/remote-base" in calls[0]["prompt"]
    assert calls[0]["env_overrides"]["GIT_ALLOW_PROTOCOL"] == "file"

    def current_pull(conn, number, repo=None):
        sha = head(flow["remote"], "refs/heads/feature/conflict")
        return {"pull": _pull(number, sha)}

    monkeypatch.setattr(github_pr, "get_pull", current_pull)
    merged = []

    def merge_pull(conn, number, body, **kwargs):
        merged.append((number, body.method, body.expected_sha))
        return {
            "merged": True,
            "worktree_cleanup": {"deleted": False},
            "pull": {"html_url": "https://github.test/pr/42"},
        }

    monkeypatch.setattr(github_pr, "merge_pull", merge_pull)
    for method in ("squash", "rebase"):
        rejected = client.post(
            f"{API}/sessions/{session_id}/accept", json={"method": method},
        )
        assert rejected.status_code == 409, rejected.text
        assert merged == []
        assert head(flow["remote"], "refs/heads/feature/conflict") == flow["source"]
    accepted = client.post(
        f"{API}/sessions/{session_id}/accept", json={"method": "merge"},
    )
    assert accepted.status_code == 200, accepted.text
    assert head(flow["remote"], "refs/heads/feature/conflict") == candidate
    assert merged == [(42, "merge", candidate)]
    assert accepted.json()["session"]["pr_state"] == "merged"


def test_from_requirement_upsert_ignores_legacy_lock_marker(
    tmp_path, monkeypatch,
):
    flow = _remote_flow(tmp_path, monkeypatch)
    client = flow["client"]
    first = client.post(f"{API}/from-requirement/{flow['req']}")
    assert first.status_code == 200, first.text
    session_id = first.json()["session"]["id"]
    with client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_conflict_session "
            "SET repo_lock_oid='legacy-tag',status='failed' WHERE id=?",
            (session_id,),
        )
        conn.execute(
            "UPDATE requirement SET title='更新后的需求标题' WHERE id=?",
            (flow["req"],),
        )
        conn.commit()
    refreshed = client.post(f"{API}/from-requirement/{flow['req']}")
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["session"]["id"] == session_id
    assert refreshed.json()["session"]["requirement_title"] == "更新后的需求标题"


def test_github_pr_agent_owned_merge_keeps_remote_unchanged_until_acceptance(
    tmp_path, monkeypatch,
):
    flow = _remote_flow(tmp_path, monkeypatch)
    client = flow["client"]
    session_id = _insert_github_pr_session(client, flow)
    calls = []
    monkeypatch.setattr(agent, "run_cli_harness", _candidate_agent(calls))
    monkeypatch.setattr(agent, "_build_env_overrides", lambda *args: {})
    client.app.state.workbench_scheduler.enqueue = lambda **job: job["runner"]()

    response = client.post(f"{API}/sessions/{session_id}/run", json={})
    assert response.status_code == 202, response.text
    detail = client.get(f"{API}/sessions/{session_id}").json()
    state = detail["session"]
    report = detail["triage"]
    assert state["status"] == "awaiting_acceptance", state["last_error"]
    assert report["status"] == "agent_review"
    assert report["agent_owned"] is True
    assert report["source_head"] == flow["source"]
    assert report["base"] == flow["base"]
    candidate = report["committed"]
    assert head(flow["root"], "main") == flow["base"]
    assert head(flow["remote"], "refs/heads/main") == flow["base"]
    assert head(flow["remote"], "refs/pull/42/head") == flow["source"]
    assert head(flow["remote"], "refs/heads/feature/conflict") == flow["source"]
    assert "refs/flowpilot/remote-source" in calls[0]["prompt"]

    def current_pull(conn, number, repo=None):
        sha = head(flow["remote"], "refs/pull/42/head")
        return {"pull": _pull(number, sha)}

    monkeypatch.setattr(github_pr, "get_pull", current_pull)
    merged = []

    def merge_pull(conn, number, body, **kwargs):
        merged.append((number, body.method, body.expected_sha))
        return {
            "merged": True,
            "worktree_cleanup": {"deleted": False},
            "pull": {"html_url": "https://github.test/pull/42"},
        }

    monkeypatch.setattr(github_pr, "merge_pull", merge_pull)
    accepted = client.post(
        f"{API}/sessions/{session_id}/accept", json={"method": "merge"},
    )
    assert accepted.status_code == 200, accepted.text
    assert head(flow["remote"], "refs/heads/feature/conflict") == candidate
    assert merged == [(42, "merge", candidate)]
    assert accepted.json()["session"]["pr_state"] == "merged"


def _snapshot_repo(tmp_path):
    root = tmp_path / "snapshot-repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.test")
    (root / "item.txt").write_text("common\n", encoding="utf-8")
    _git(root, "add", "item.txt")
    _git(root, "commit", "-m", "base")
    _git(root, "checkout", "-b", "feature/conflict")
    (root / "item.txt").write_text("feature\n", encoding="utf-8")
    _git(root, "commit", "-am", "feature")
    source = head(root)
    _git(root, "checkout", "main")
    (root / "target.txt").write_text("target\n", encoding="utf-8")
    _git(root, "add", "target.txt")
    _git(root, "commit", "-m", "target")
    base = head(root)
    _git(root, "checkout", "feature/conflict")
    session = {
        "id": "snapshot-test",
        "repo_root": str(root),
        "worktree_path": str(root),
        "branch": "feature/conflict",
        "source_kind": "github_pr",
        "delivery_pr_number": 42,
    }
    report = {
        "source_head": source,
        "base": base,
        "remote_base_tracked": True,
        "remote_source_head": source,
    }
    return root, session, report


def _merge_target(root, message="Merge target"):
    merged = subprocess.run(
        ["git", "-C", str(root), "merge", "--no-ff", "main", "-m", message],
        text=True, capture_output=True,
    )
    assert merged.returncode == 0, merged.stdout + merged.stderr
    return head(root)


def test_remote_snapshot_requires_clean_two_parent_merge(tmp_path):
    root, session, report = _snapshot_repo(tmp_path)
    candidate = _merge_target(root)
    assert agent._validate_remote_agent_snapshot(session, report) == (
        candidate,
        head(root, "HEAD^{tree}"),
    )

    (root / "draft.txt").write_text("uncommitted\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="候选工作树不干净"):
        agent._validate_remote_agent_snapshot(session, report)
    (root / "draft.txt").unlink()

    previous_candidate = candidate
    _git(root, "reset", "--hard", report["source_head"])
    with pytest.raises(RuntimeError, match="没有保留固定目标基线历史"):
        agent._validate_remote_agent_snapshot(session, report)
    alternate = _merge_target(root, "Alternative merge")
    assert alternate != previous_candidate
    with pytest.raises(RuntimeError, match="改写了已经交付的候选历史"):
        agent._validate_remote_agent_snapshot(
            session, {**report, "previous_candidate": previous_candidate},
        )


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("refs/heads/main", "目标分支"),
        ("refs/pull/42/head", "远端 PR"),
    ],
)
def test_remote_inputs_reject_target_or_source_movement(
    monkeypatch, ref, expected,
):
    session = {
        "id": "input-test",
        "source_kind": "github_pr",
        "repo_root": "repo",
        "worktree_path": "worktree",
        "base_branch": "main",
        "delivery_pr_number": 42,
    }
    report = {
        "base": "base",
        "remote_base_tracked": True,
        "remote_source_head": "source",
    }
    refs = {
        "refs/heads/main": "new-base" if ref == "refs/heads/main" else "base",
        "refs/pull/42/head": (
            "new-source" if ref == "refs/pull/42/head" else "source"
        ),
    }
    monkeypatch.setattr(agent, "_lock_workspace", lambda _: {})
    monkeypatch.setattr(
        conflict_refs, "remote_refs",
        lambda workspace, *names: {name: refs[name] for name in names},
    )
    with pytest.raises(agent._VersionChanged, match=expected):
        agent._verify_remote_agent_inputs(session, report)


def test_delivery_pr_retry_keeps_original_and_delivery_snapshots(monkeypatch):
    original = "a" * 40
    candidate = "b" * 40
    session = {
        "id": "delivery-retry", "source_kind": "github_pr",
        "repo_root": "repo", "worktree_path": "worktree",
        "base_branch": "main", "pr_number": 42,
        "delivery_pr_number": 99, "pr_head_sha": candidate,
    }
    report = {
        "base": "base", "remote_base_tracked": True,
        "remote_source_head": original,
        "delivery_source_head": candidate,
        "original_pr": {
            "number": 42, "repo": "fork/repo", "ref": "feature/conflict",
            "base": "main", "sha": original,
        },
    }
    refs = {
        "refs/heads/main": "base",
        "refs/pull/42/head": original,
        "refs/pull/99/head": candidate,
    }
    monkeypatch.setattr(agent, "_lock_workspace", lambda _: {})
    monkeypatch.setattr(
        conflict_refs, "remote_refs",
        lambda workspace, *names: {name: refs[name] for name in names},
    )
    assert agent._original_pr_expectation(session, report)["sha"] == original
    agent._verify_remote_agent_inputs(session, report)

    refs["refs/pull/99/head"] = "c" * 40
    with pytest.raises(agent._VersionChanged, match="后续交付 PR"):
        agent._verify_remote_agent_inputs(session, report)


@pytest.mark.parametrize(
    "field", ["repo", "ref", "base", "head", "state"],
)
def test_original_pr_snapshot_rejects_any_remote_movement(monkeypatch, field):
    source = "a" * 40
    current = _pull(42, source, head_repo="fork/repo")
    session = {
        "source_kind": "github_pr", "pr_number": 42,
        "repo_root": "repo", "pr_head_repo": "fork/repo",
        "pr_head_ref": "feature/conflict", "base_branch": "main",
        "pr_head_sha": source,
    }
    report = {
        "remote_source_head": source,
        "original_pr": {
            "number": 42, "repo": "fork/repo", "ref": "feature/conflict",
            "base": "main", "sha": source,
        },
    }
    if field == "repo":
        current["head"]["repo"] = "other/repo"
    elif field == "ref":
        current["head"]["ref"] = "feature/other"
    elif field == "base":
        current["base"]["ref"] = "release"
    elif field == "head":
        current["head"]["sha"] = "b" * 40
    else:
        current["state"] = "closed"
    monkeypatch.setattr(
        github_pr, "get_pull", lambda *args, **kwargs: {"pull": current},
    )
    with pytest.raises(agent.conflict_lease.LockError, match="原 PR"):
        agent._verify_original_pr_snapshot(None, session, report)


def test_fork_original_pr_change_rejects_acceptance_without_publishing(
    tmp_path, monkeypatch,
):
    flow = _remote_flow(tmp_path, monkeypatch)
    flow["workspace"].update(is_fork=True)
    flow["workspace"]["origin"]["full_name"] = "fork/repo"
    flow["workspace"]["base"]["full_name"] = "owner/repo"
    flow["workspace"]["upstream"]["full_name"] = "owner/repo"
    original = _pull(42, flow["source"], head_repo="fork/repo")
    monkeypatch.setattr(
        github_pr, "get_pull", lambda *args, **kwargs: {"pull": original},
    )
    client = flow["client"]
    session_id = _insert_github_pr_session(
        client, flow, head_repo="fork/repo", pub_ok=0,
    )
    calls = []
    monkeypatch.setattr(agent, "run_cli_harness", _candidate_agent(calls))
    monkeypatch.setattr(agent, "_build_env_overrides", lambda *args: {})
    client.app.state.workbench_scheduler.enqueue = lambda **job: job["runner"]()
    response = client.post(f"{API}/sessions/{session_id}/run", json={})
    assert response.status_code == 202, response.text
    detail = client.get(f"{API}/sessions/{session_id}").json()
    assert detail["session"]["status"] == "awaiting_acceptance"
    report = detail["triage"]
    assert report["original_pr"] == {
        "number": 42, "repo": "fork/repo", "ref": "feature/conflict",
        "base": "main", "sha": flow["source"],
    }

    original["head"]["sha"] = "f" * 40
    calls_after = []
    monkeypatch.setattr(
        github_pr, "create_pull",
        lambda *args, **kwargs: calls_after.append("create"),
    )
    monkeypatch.setattr(
        github_pr, "merge_pull",
        lambda *args, **kwargs: calls_after.append("merge"),
    )
    monkeypatch.setattr(
        github_pr, "update_pull",
        lambda *args, **kwargs: calls_after.append("close"),
    )
    accepted = client.post(
        f"{API}/sessions/{session_id}/accept", json={"method": "merge"},
    )
    assert accepted.status_code == 409, accepted.text
    assert calls_after == []
    fresh = client.get(f"{API}/sessions/{session_id}").json()["session"]
    assert fresh["status"] == "awaiting_acceptance"
    assert fresh["delivery_pr_number"] == 0
    assert head(flow["remote"], "refs/heads/feature/conflict") == flow["source"]


def test_fork_delivery_pr_retry_reuses_candidate_and_preserves_original(
    tmp_path, monkeypatch,
):
    flow = _remote_flow(tmp_path, monkeypatch)
    flow["workspace"].update(is_fork=True)
    flow["workspace"]["origin"]["full_name"] = "fork/repo"
    flow["workspace"]["base"]["full_name"] = "owner/repo"
    flow["workspace"]["upstream"]["full_name"] = "owner/repo"
    original = _pull(42, flow["source"], head_repo="fork/repo")
    monkeypatch.setattr(
        github_pr, "get_pull", lambda *args, **kwargs: {"pull": original},
    )
    client = flow["client"]
    session_id = _insert_github_pr_session(
        client, flow, head_repo="fork/repo", pub_ok=0,
    )
    calls = []
    monkeypatch.setattr(agent, "run_cli_harness", _candidate_agent(calls))
    monkeypatch.setattr(agent, "_build_env_overrides", lambda *args: {})
    client.app.state.workbench_scheduler.enqueue = lambda **job: job["runner"]()
    response = client.post(f"{API}/sessions/{session_id}/run", json={})
    assert response.status_code == 202, response.text
    report = client.get(f"{API}/sessions/{session_id}").json()["triage"]
    candidate = report["committed"]
    delivery = _pull(
        99, candidate, head_repo="fork/repo",
        head_ref="feature/conflict",
    )
    pull_lookups = []

    def get_pull(conn, number, repo=None):
        pull_lookups.append(number)
        return {"pull": original if number == 42 else delivery}

    monkeypatch.setattr(github_pr, "get_pull", get_pull)
    created = []
    merged = []
    closed = []

    def create_pull(conn, body, **kwargs):
        created.append((body.base, body.head, body.push))
        return delivery

    def merge_pull(conn, number, body, **kwargs):
        merged.append((number, body.expected_sha))
        if len(merged) == 1:
            raise github_pr.GitHubError("lost merge response", 502)
        return {
            "merged": True,
            "pull": {"html_url": "https://github.test/pr/99"},
        }

    monkeypatch.setattr(github_pr, "create_pull", create_pull)
    monkeypatch.setattr(github_pr, "merge_pull", merge_pull)
    monkeypatch.setattr(
        github_pr, "update_pull",
        lambda conn, number, body: closed.append(number),
    )
    first = client.post(
        f"{API}/sessions/{session_id}/accept", json={"method": "merge"},
    )
    assert first.status_code == 502, first.text
    partial = client.get(f"{API}/sessions/{session_id}").json()["session"]
    assert partial["status"] == "awaiting_acceptance"
    assert partial["delivery_pr_number"] == 99
    assert partial["pr_head_sha"] == candidate
    assert created == [("main", "feature/conflict", True)]
    assert closed == []

    retried = client.post(
        f"{API}/sessions/{session_id}/accept", json={"method": "merge"},
    )
    assert retried.status_code == 200, retried.text
    assert created == [("main", "feature/conflict", True)]
    assert merged == [(99, candidate), (99, candidate)]
    assert closed == [42]
    assert retried.json()["session"]["pr_state"] == "merged"
    assert 42 in pull_lookups
