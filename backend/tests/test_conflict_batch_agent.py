import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

import conflict_agent as ca
import github_pr
from test_conflict_resolution import _client


API = "/api/workbench/conflict-agents"


def _git(path, *args):
    result = subprocess.run(
        ["git", "-C", str(path), *args],
        text=True, capture_output=True, encoding="utf-8", errors="replace",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip()


def _batch_remote(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    monkeypatch.setenv("HOME", str(tmp_path / "profile"))
    (tmp_path / "profile").mkdir()
    remote = tmp_path / "upstream.git"
    remote.mkdir()
    _git(remote, "init", "--bare")
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.test")
    (root / "AGENTS.md").write_text("```powershell\npython -m pytest -q\n```\n", encoding="utf-8")
    (root / "sample.py").write_text("VALUE = 'base'\n", encoding="utf-8")
    tests = root / "test_sample.py"
    tests.write_text(
        "from sample import VALUE\n\ndef test_value():\n    assert VALUE in ('pr-1', 'pr-2')\n",
        encoding="utf-8",
    )
    _git(root, "add", ".")
    _git(root, "commit", "-m", "base")
    base = _git(root, "rev-parse", "HEAD")
    _git(root, "remote", "add", "upstream", str(remote))
    _git(root, "push", "upstream", "main:main")
    _git(root, "push", "upstream", "main:refs/heads/origin-main")

    heads = {}
    for number in (1, 2):
        branch = f"pr/{number}"
        _git(root, "checkout", "-q", "-b", branch, "main")
        (root / "sample.py").write_text(f"VALUE = 'pr-{number}'\n", encoding="utf-8")
        _git(root, "commit", "-am", f"PR {number}")
        head = _git(root, "rev-parse", "HEAD")
        _git(root, "push", "upstream", f"{head}:refs/pull/{number}/head")
        heads[number] = head
        _git(root, "checkout", "-q", "main")

    pulls = [
        {
            "number": number,
            "title": f"PR {number}",
            "body": f"修改 sample.py 为 pr-{number}",
            "state": "open", "draft": False, "merged": False,
            "html_url": f"https://github.test/pull/{number}",
            "base": {"ref": "main", "repo": "upstream/repo", "sha": base},
            "head": {
                "ref": f"pr/{number}", "repo": "me/repo", "sha": heads[number],
            },
            "mergeable_state": "dirty",
        }
        for number in (1, 2)
    ]
    workspace = {
        "path": root,
        "origin_remote": "origin",
        "upstream_remote": "upstream",
        "origin": {"full_name": "me/repo", "remote": "origin", "default_branch": "main"},
        "upstream": {"full_name": "upstream/repo", "remote": "upstream", "default_branch": "main"},
        "base": {
            "full_name": "upstream/repo", "remote": "upstream",
            "default_branch": "main", "owner": "upstream", "name": "repo",
            "git_url": str(remote),
        },
        "is_fork": True,
    }
    monkeypatch.setattr(github_pr, "_workspace", lambda repo=None, require_upstream=False: workspace)
    monkeypatch.setattr(github_pr, "list_pulls", lambda *a, **k: {
        "repository": workspace["base"], "pulls": pulls,
    })
    return root, remote, pulls, heads, base


def test_remote_pull_metadata_identifies_single_agent_batch(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, _remote, _pulls, _heads, _base = _batch_remote(tmp_path, monkeypatch)
    jobs = []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw)
    response = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [1, 2], "merge_mode": "manual",
    })
    assert response.status_code == 202, response.text
    data = response.json()
    result = client.get(API + "/pulls", params={"repo": str(root)})
    assert result.status_code == 200, result.text
    pulls = result.json()["pulls"]
    assert len(pulls) == 2
    assert {pull["conflict_session"]["batch_agent_session_id"] for pull in pulls} == {data["agent_session_id"]}
    assert {pull["conflict_session"]["batch_id"] for pull in pulls} == {data["batch"]["id"]}
    assert len(jobs) == 1


def test_batch_runs_one_agent_and_publishes_only_after_accept(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, remote, _pulls, heads, base = _batch_remote(tmp_path, monkeypatch)
    jobs = []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw)
    calls = []

    def fake_cli(**kwargs):
        calls.append(kwargs)
        path = Path(kwargs["worktree_path"])
        refs = {}
        for line in _git(path, "for-each-ref", "--format=%(refname)", "refs/flowpilot/batch/").splitlines():
            if "/pr/" in line:
                refs[int(line.rsplit("/", 1)[-1])] = line
        for number in sorted(refs):
            if ca.git_tree._is_ancestor(
                path, _git(path, "rev-parse", refs[number]), "HEAD",
            ):
                continue
            merged = subprocess.run(
                ["git", "-C", str(path), "merge", "--no-ff", "--no-commit", refs[number]],
                text=True, capture_output=True,
            )
            if merged.returncode:
                (path / "sample.py").write_text(
                    "VALUE = 'pr-2'\n", encoding="utf-8",
                )
                _git(path, "add", "sample.py")
            _git(path, "commit", "-m", f"Merge PR #{number}")
        return SimpleNamespace(
            ok=True, status="completed", text="已完成批次合并并自行验证。", error="",
            metadata={},
        )

    monkeypatch.setattr(ca, "run_cli_harness", fake_cli)
    response = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [2, 1], "merge_mode": "manual",
    })
    assert response.status_code == 202, response.text
    data = response.json()
    batch_id = data["batch"]["id"]
    assert data["agent_session_id"]
    assert len(jobs) == 1
    assert jobs[0]["item_id"] == data["agent_session_id"]
    assert jobs[0]["summary"].endswith("等待人工验收")
    assert [item["pr_number"] for item in data["sessions"]] == [1, 2]
    assert _git(remote, "rev-parse", "refs/heads/main") == base

    initial_refs = _git(remote, "show-ref")
    jobs.pop(0)["runner"]()
    assert _git(remote, "show-ref") == initial_refs
    assert client.post(API + f"/batches/{batch_id}/retry").status_code == 409
    for sid in (data["agent_session_id"], data["sessions"][0]["id"]):
        assert client.post(API + f"/sessions/{sid}/accept", json={}).status_code == 409

    with client.app.state.connect() as conn:
        batch = ca._dict(conn.execute(
            "SELECT * FROM wb_conflict_batch WHERE id=?", (batch_id,),
        ).fetchone())
        items = ca._batch_pr_rows(conn, batch_id)
        events = [
            dict(row) for row in conn.execute(
                "SELECT title,detail FROM wb_conflict_event WHERE session_id=? ORDER BY rowid",
                (data["agent_session_id"],),
            ).fetchall()
        ]
        assert batch["status"] == "waiting_acceptance", (batch["last_error"], events)
        assert batch["verification_status"] == "passed"
        assert batch["verified_base"] == base
        assert batch["publish_state"] == "pending"
        assert all(item["integration_commit"] for item in items)
    assert _git(remote, "rev-parse", "refs/heads/main") == base
    assert len(calls) == 1
    merges = _git(root, "log", "--merges", "--format=%H %P", f"{base}..{batch['integration_head']}")
    assert len(merges.splitlines()) == 2
    assert set(heads.values()) <= {
        parent for line in merges.splitlines() for parent in line.split()[1:]
    }

    accepted = client.post(API + f"/batches/{batch_id}/accept", json={"method": "merge"})
    assert accepted.status_code == 200, accepted.text
    detail = accepted.json()
    assert detail["batch"]["status"] == "completed"
    assert detail["batch"]["publish_state"] == "published"
    assert _git(remote, "rev-parse", "refs/heads/main") == batch["integration_head"]
    assert all(item["pr_state"] == "merged" for item in detail["sessions"])
    assert all(item["published_head"] == batch["integration_head"] for item in detail["sessions"])
    assert len(calls) == 1


def _fast_gate(monkeypatch):
    monkeypatch.setattr(
        ca.conflict_fast_merge, "plan_quick_verification",
        lambda *args, **kwargs: {
            "tier": "full", "reason": "测试固定门禁", "commands": [],
            "changed_files": [],
        },
    )

    def verify(session, report, **kwargs):
        tree = ca.triage._git(session["worktree_path"], "write-tree").strip()
        report.update(
            status="passed", tree=tree, planned=1, planned_cases=1,
            required_case_ids=["suite::pytest"], summary="固定门禁通过",
            tests=[{
                "file": "pytest", "status": "passed", "reason": "通过",
                "failures": [], "timed_out": False, "exit_code": 0,
                "exit_kind": "success", "completed_cases": 1,
                "passed_cases": ["test_sample.py::test_value"],
                "cases": [{
                    "id": "suite::pytest", "name": "全量套件：pytest",
                    "status": "passed", "required": True,
                    "whole_file": True, "runnable": True,
                }],
            }],
        )
        return tree

    monkeypatch.setattr(ca.triage, "verify", verify)


def test_batch_accept_rejects_changed_target_and_keeps_remote_untouched(
    tmp_path, monkeypatch,
):
    client = _client(tmp_path)
    root, remote, _pulls, _heads, base = _batch_remote(tmp_path, monkeypatch)
    jobs = []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw)
    _fast_gate(monkeypatch)

    def fake_cli(**kwargs):
        path = Path(kwargs["worktree_path"])
        refs = {}
        for line in _git(
            path, "for-each-ref", "--format=%(refname)", "refs/flowpilot/batch/",
        ).splitlines():
            if "/pr/" in line:
                refs[int(line.rsplit("/", 1)[-1])] = line
        for number in sorted(refs):
            if ca.git_tree._is_ancestor(
                path, _git(path, "rev-parse", refs[number]), "HEAD",
            ):
                continue
            merged = subprocess.run(
                ["git", "-C", str(path), "merge", "--no-ff", "--no-commit", refs[number]],
                text=True, capture_output=True,
            )
            if merged.returncode:
                (path / "sample.py").write_text("VALUE = 'pr-2'\n", encoding="utf-8")
                _git(path, "add", "sample.py")
            _git(path, "commit", "-m", f"Merge PR #{number}")
        return SimpleNamespace(
            ok=True, status="completed", text="已完成批次处理。", error="", metadata={},
        )

    monkeypatch.setattr(ca, "run_cli_harness", fake_cli)
    created = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [1, 2], "merge_mode": "manual",
    })
    assert created.status_code == 202, created.text
    data = created.json()
    batch_id = data["batch"]["id"]
    agent_id = data["agent_session_id"]
    jobs.pop(0)["runner"]()

    _git(root, "checkout", "-q", "main")
    (root / "remote-advance.txt").write_text("advanced\n", encoding="utf-8")
    _git(root, "add", "remote-advance.txt")
    _git(root, "commit", "-m", "advance remote main")
    _git(root, "push", "upstream", "main")
    advanced = _git(remote, "rev-parse", "refs/heads/main")
    assert advanced != base
    integration_head = _git(
        root, "rev-parse", "refs/heads/" + data["batch"]["integration_branch"],
    ) if data["batch"].get("integration_branch") else ""

    rejected = client.post(API + f"/batches/{batch_id}/accept", json={})
    assert rejected.status_code == 409, rejected.text
    assert _git(remote, "rev-parse", "refs/heads/main") == advanced
    with client.app.state.connect() as conn:
        batch = ca._dict(conn.execute(
            "SELECT * FROM wb_conflict_batch WHERE id=?", (batch_id,),
        ).fetchone())
        agent_count = conn.execute(
            "SELECT COUNT(*) FROM wb_conflict_batch "
            "WHERE id=? AND agent_session_id!=''",
            (batch_id,),
        ).fetchone()[0]
    assert batch["status"] == "failed"
    assert batch["publish_state"] == "failed"
    assert batch["verification_status"] == "invalidated"
    assert "基线" in batch["last_error"] or "目标分支" in batch["last_error"]
    assert agent_count == 1
    assert not integration_head or integration_head != advanced

    retried = client.post(API + f"/batches/{batch_id}/retry")
    assert retried.status_code == 200, retried.text
    assert len(jobs) == 1 and jobs[0]["item_id"] == agent_id


def test_batch_discovers_new_pr_wakes_same_agent_and_invalidates_verification(
    tmp_path, monkeypatch,
):
    client = _client(tmp_path)
    root, _remote, pulls, heads, base = _batch_remote(tmp_path, monkeypatch)
    jobs = []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw)
    _fast_gate(monkeypatch)

    def fake_cli(**kwargs):
        path = Path(kwargs["worktree_path"])
        refs = {}
        for line in _git(
            path, "for-each-ref", "--format=%(refname)", "refs/flowpilot/batch/",
        ).splitlines():
            if "/pr/" in line:
                refs[int(line.rsplit("/", 1)[-1])] = line
        for number in sorted(refs):
            if (git_tree := ca.git_tree)._is_ancestor(
                path, _git(path, "rev-parse", refs[number]), "HEAD",
            ):
                continue
            merged = subprocess.run(
                ["git", "-C", str(path), "merge", "--no-ff", "--no-commit", refs[number]],
                text=True, capture_output=True,
            )
            if merged.returncode:
                (path / "sample.py").write_text(
                    "VALUE = 'resolved'\n", encoding="utf-8",
                )
                _git(path, "add", "sample.py")
            _git(path, "commit", "-m", f"Merge PR #{number}")
        return SimpleNamespace(
            ok=True, status="completed", text="已纳入批次 PR。", error="", metadata={},
        )

    monkeypatch.setattr(ca, "run_cli_harness", fake_cli)
    created = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [1], "merge_mode": "manual",
        "watch_new_prs": True,
    })
    assert created.status_code == 202, created.text
    data = created.json()
    batch_id = data["batch"]["id"]
    agent_id = data["agent_session_id"]
    jobs.pop(0)["runner"]()

    _git(root, "checkout", "-q", "-b", "pr/3", base)
    (root / "extra.py").write_text("EXTRA = 3\n", encoding="utf-8")
    _git(root, "add", "extra.py")
    _git(root, "commit", "-m", "PR 3")
    head3 = _git(root, "rev-parse", "HEAD")
    _git(root, "push", "upstream", f"{head3}:refs/pull/3/head")
    _git(root, "checkout", "-q", "main")
    pulls.append({
        "number": 3, "title": "PR 3", "body": "新增 PR 3", "state": "open",
        "draft": False, "merged": False, "html_url": "https://github.test/pull/3",
        "base": {"ref": "main", "repo": "upstream/repo", "sha": base},
        "head": {"ref": "pr/3", "repo": "me/repo", "sha": head3},
        "mergeable_state": "dirty",
    })

    scanned = client.post(API + "/dispatch/scan", json={"repo": str(root)})
    assert scanned.status_code == 200, scanned.text
    assert len(jobs) == 1 and jobs[0]["item_id"] == agent_id
    with client.app.state.connect() as conn:
        batch = ca._dict(conn.execute(
            "SELECT * FROM wb_conflict_batch WHERE id=?", (batch_id,),
        ).fetchone())
        agent_count = conn.execute(
            "SELECT COUNT(*) FROM wb_conflict_batch "
            "WHERE id=? AND agent_session_id!=''",
            (batch_id,),
        ).fetchone()[0]
        prs = [
            row[0] for row in conn.execute(
                "SELECT pr_number FROM wb_conflict_session "
                "WHERE batch_id=? AND source_kind!='batch' ORDER BY pr_number",
                (batch_id,),
            ).fetchall()
        ]
    assert agent_count == 1
    assert prs == [1, 2, 3]
    assert batch["verification_status"] == "invalidated"
    assert batch["status"] == "processing"

def test_pause_resume_keeps_draft_context_checkpoint_and_partial_publication(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, remote, _, heads, base = _batch_remote(tmp_path, monkeypatch)
    jobs, turns, attempts = [], [], []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw["runner"])
    _fast_gate(monkeypatch)
    passing = ca.triage.verify
    _git(root, "checkout", "-q", "main")
    (root / "sample.py").write_text("VALUE = 'main-advance'\n", encoding="utf-8")
    _git(root, "commit", "-am", "advance main before batch")
    _git(root, "push", "upstream", "main")
    base = _git(remote, "rev-parse", "refs/heads/main")

    def cli(**kw):
        path = Path(kw["worktree_path"])
        turns.append(path)
        assert not _git(path, "remote")
        if len(turns) == 1:
            merged = subprocess.run(
                ["git", "-C", str(path), "merge", "--no-ff", "--no-commit", heads[1]],
                text=True, capture_output=True,
            )
            if merged.returncode:
                (path / "sample.py").write_text("VALUE = 'pr-1'\n", encoding="utf-8")
                _git(path, "add", "sample.py")
            _git(path, "commit", "-m", "Merge PR 1")
            (path / "draft.txt").write_text("keep", encoding="utf8")
            client.post(url + "/pause").raise_for_status()
        else:
            assert turns == [path, path]
            assert (path / "draft.txt").read_text(encoding="utf8") == "keep"
            _git(path, "add", "draft.txt")
            _git(path, "commit", "-m", "Finish draft")
        return SimpleNamespace(ok=True, text="done", status="completed", error="",
                               metadata={"external_session_id": "thread-batch"})

    def verify(session, report, **kw):
        attempts.append(session["id"])
        if len(attempts) == 1:
            report.update(status="testing", tests=[{
                "file": "pytest", "status": "running", "passed_cases": ["test_first"],
                "completed_cases": 1, "failures": [],
            }])
            kw["event"]("进度", "第一项通过")
            client.post(url + "/pause").raise_for_status()
            raise RuntimeError("interrupted")
        assert report["tests"][0]["passed_cases"] == ["test_first"]
        return passing(session, report, **kw)

    monkeypatch.setattr(ca, "run_cli_harness", cli)
    monkeypatch.setattr(ca.triage, "verify", verify)
    response = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [1], "merge_mode": "auto",
    })
    response.raise_for_status()
    result = response.json()
    url = API + "/batches/" + result["batch"]["id"]
    for _ in range(2):
        jobs.pop(0)()
        detail = client.get(url).json()
        assert detail["batch"]["status"] == "paused", detail["batch"]
        assert _git(remote, "rev-parse", "main") == base
        client.post(url + "/resume").raise_for_status()
    jobs.pop(0)()
    assert len(turns) == 2
    assert attempts == [result["agent_session_id"]] * 2
    assert client.get(url).json()["batch"]["status"] == "waiting_acceptance"
    assert _git(remote, "rev-parse", "main") == base

    with monkeypatch.context() as patch:
        patch.setattr(ca.batch_integration, "pull_is_in_commit", lambda *args: False)
        failed = client.post(url + "/accept", json={})
        assert failed.status_code == 502, failed.text
        assert "PR #1" in failed.text
    after = _git(remote, "rev-parse", "main")
    assert after != base
    monkeypatch.setattr(ca.batch_integration, "publish_target", lambda *args: pytest.fail("重复推送"))
    continued = client.post(url + "/retry")
    assert continued.status_code == 200, continued.text
    assert continued.json()["batch"]["publish_state"] == "published"
    assert _git(remote, "rev-parse", "main") == after
    assert len(turns) == 2 and not jobs


def test_batch_owner_is_not_pr_and_empty_watch_resume_does_not_schedule(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, remote, pulls, heads, base = _batch_remote(tmp_path, monkeypatch)
    jobs = []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw)
    original_pulls = list(pulls)
    pulls.clear()
    created = client.post(API + "/dispatch", json={
        "repo": str(root), "pr_numbers": [], "watch_new_prs": True,
    })
    assert created.status_code == 202, created.text
    watcher = created.json()["batch"]
    owner = watcher["agent_session_id"]
    assert owner and watcher["status"] == "watching" and not jobs
    assert not created.json()["sessions"]
    terminated = client.post(f"{API}/batches/{watcher['id']}/terminate")
    assert terminated.status_code == 200, terminated.text
    resumed = client.post(f"{API}/batches/{watcher['id']}/resume")
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["batch"]["status"] == "watching"
    assert resumed.json()["session_id"] == owner and not jobs
    stopped = client.delete(f"{API}/batches/{watcher['id']}/watch")
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["batch"]["status"] == "terminated"
    assert stopped.json()["batch"]["watch_new_prs"] == 0
    assert stopped.json()["session_id"] == owner and not jobs
    detail = client.get(f"{API}/sessions/{owner}").json()
    assert detail["session"]["status"] == "cancelled"
    assert any(event["title"] == "已取消持续发现" for event in detail["events"])

    pulls.extend(original_pulls)
    created = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [1], "merge_mode": "auto",
        "expected_heads": {"1": heads[1]},
    })
    assert created.status_code == 202, created.text
    batch = created.json()["batch"]
    owner = batch["agent_session_id"]
    assert batch["merge_mode"] == "manual"
    assert len(jobs) == 1 and jobs[0]["item_id"] == owner
    appended = client.post(f"{API}/batches/{batch['id']}/pulls", json={
        "pr_numbers": [2], "expected_heads": {"2": heads[2]},
    })
    assert appended.status_code == 202, appended.text
    assert appended.json()["batch"]["agent_session_id"] == owner
    assert [row["pr_number"] for row in appended.json()["sessions"]] == [1, 2]
    member = next(row for row in appended.json()["sessions"] if row["pr_number"] == 2)
    duplicate = client.post(f"{API}/batches/{batch['id']}/pulls", json={
        "pr_numbers": [2], "expected_heads": {"2": heads[2]},
    })
    assert duplicate.status_code == 202, duplicate.text
    assert duplicate.json()["added"] == [] and len(jobs) == 1
    assert client.post(f"{API}/sessions/{member['id']}/archive").status_code == 409
    assert client.delete(f"{API}/sessions/{member['id']}").status_code == 409
    assert client.delete(f"{API}/batches/{batch['id']}/pulls/2").status_code == 409
    snapshot = client.get(f"{API}/dispatch", params={"repo": str(root)}).json()
    assert {row["pr_number"] for row in snapshot["sessions"]} == {1, 2}
    assert [row["pr_number"] for row in snapshot["queue"]] == [1, 2]
    assert sum(snapshot["summary"].values()) == 2
    assert owner in {row["id"] for row in snapshot["agent_sessions"]}
    assert all(not row["worktree_path"] for row in snapshot["sessions"])
    assert _git(remote, "rev-parse", "refs/heads/main") == base
    with ca._ACTIVE_LOCK:
        ca._ACTIVE_RUNS.pop(owner, None)
