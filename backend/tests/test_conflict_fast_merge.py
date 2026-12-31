from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

import conflict_agent as ca
import conflict_batch_integration as bi
import conflict_report
import github_pr
from test_conflict_batch_agent import API, _git
from test_conflict_resolution import _client


def _commit(path, files, message):
    for name, content in files.items():
        file = Path(path) / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
    _git(path, "add", ".")
    _git(path, "commit", "-m", message)


def _merge_repo(tmp_path, *, conflict=False):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.test")
    _commit(root, {
        "AGENTS.md": "```powershell\npython -m pytest -q\n```\n",
        "sample.py": "VALUE = 0\n",
        "test_sample.py": "from sample import VALUE\n\ndef test_value():\n    assert VALUE == 0\n",
    }, "base")
    base = _git(root, "rev-parse", "HEAD")
    heads = {}
    for number in (1, 2, 3):
        _git(root, "checkout", "-q", "-b", f"pr/{number}", "main")
        if number == 1:
            _commit(root, {"one.txt": "one\n"}, "PR 1")
        elif number == 2:
            _commit(root, {"sample.py": "VALUE = 2\n" if conflict else "VALUE = 0\nTWO = 2\n"}, "PR 2")
        else:
            _commit(root, {"sample.py": "VALUE = 3\n"}, "PR 3")
        heads[number] = _git(root, "rev-parse", "HEAD")
        _git(root, "checkout", "-q", "main")
    return root, base, heads


def _clean_batch_remote(tmp_path, monkeypatch):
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
    _commit(root, {
        "AGENTS.md": "```powershell\npython -m pytest -q\n```\n",
        "sample.py": "VALUE = 'base'\n",
        "test_sample.py": (
            "from sample import VALUE\n\n"
            "def test_value():\n"
            "    assert VALUE in ('base', 'pr-1')\n"
        ),
    }, "base")
    base = _git(root, "rev-parse", "HEAD")
    _git(root, "remote", "add", "upstream", str(remote))
    _git(root, "push", "upstream", "main:main")
    _git(root, "push", "upstream", "main:refs/heads/origin-main")

    branches = {
        1: {
            "sample.py": "VALUE = 'pr-1'\n",
            "test_sample.py": (
                "from sample import VALUE\n\n"
                "def test_value():\n"
                "    assert VALUE == 'pr-1'\n"
            ),
        },
        2: {
            "other.py": "EXTRA = 2\n",
            "test_other.py": (
                "from other import EXTRA\n\n"
                "def test_extra():\n"
                "    assert EXTRA == 2\n"
            ),
        },
    }
    heads = {}
    for number, files in branches.items():
        _git(root, "checkout", "-q", "-b", f"pr/{number}", "main")
        _commit(root, files, f"PR {number}")
        heads[number] = _git(root, "rev-parse", "HEAD")
        _git(root, "push", "upstream", f"{heads[number]}:refs/pull/{number}/head")
        _git(root, "checkout", "-q", "main")

    pulls = [
        {
            "number": number,
            "title": f"PR {number}",
            "body": f"修改 PR {number}",
            "state": "open", "draft": False, "merged": False,
            "html_url": f"https://github.test/pull/{number}",
            "base": {"ref": "main", "repo": "upstream/repo", "sha": base},
            "head": {"ref": f"pr/{number}", "repo": "me/repo", "sha": heads[number]},
            "mergeable_state": "clean",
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


def test_batch_agent_controls_clean_merges_and_receives_review(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, remote, _pulls, heads, base = _clean_batch_remote(tmp_path, monkeypatch)
    jobs, calls = [], []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw["runner"])

    def fake_cli(**kwargs):
        calls.append(kwargs["prompt"])
        path = Path(kwargs["worktree_path"])
        assert not _git(path, "remote")
        assert _git(path, "rev-parse", "HEAD") == base
        for number in (2, 1):
            _git(path, "merge", "--no-ff", heads[number], "-m", f"Merge PR #{number}")
        return SimpleNamespace(ok=True, status="completed", text="已按顺序合入", error="", metadata={})

    assert not hasattr(conflict_report, "verify")
    monkeypatch.setattr(ca, "run_cli_harness", fake_cli)
    created = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [1, 2],
    })
    assert created.status_code == 202, created.text
    batch_id = created.json()["batch"]["id"]
    jobs.pop(0)()

    with client.app.state.connect() as conn:
        batch = ca._dict(conn.execute(
            "SELECT * FROM wb_conflict_batch WHERE id=?", (batch_id,),
        ).fetchone())
        items = ca._batch_pr_rows(conn, batch_id)
    assert len(calls) == 1 and "PR #2" in calls[0] and "PR #1" in calls[0]
    assert batch["status"] == "waiting_acceptance", batch["last_error"]
    assert batch["verification_status"] == "agent_review"
    assert batch["publish_state"] == "pending"
    assert _git(remote, "rev-parse", "refs/heads/main") == base
    assert all(item["integration_commit"] for item in items)
    worktree = Path(batch["integration_worktree_path"])
    assert _git(worktree, "status", "--porcelain") == ""
    detail = client.get(API + f"/batches/{batch_id}").json()
    assert detail["verification"]["status"] == "agent_review"
    assert set(detail["verification"]) == {
        "status", "has_data", "summary", "base", "head", "tree", "updated",
    }
    assert _git(worktree, "rev-parse", "HEAD^2") == heads[1]
    assert _git(worktree, "rev-parse", "HEAD^1^2") == heads[2]
    evidence = ca.batch_integration.inspect_merges(worktree, base, items)
    assert evidence["all_merged"] is True
    assert set(heads.values()) <= {
        parent for entry in evidence["merges"] for parent in entry["merge_parents"][1:]
    }

    def revise(**kwargs):
        calls.append(kwargs["prompt"])
        path = Path(kwargs["worktree_path"])
        _commit(path, {"other.py": "EXTRA = 2\n# reviewed\n"}, "review")
        return SimpleNamespace(ok=True, status="completed", text="已修改", error="", metadata={})

    monkeypatch.setattr(ca, "run_cli_harness", revise)
    returned = client.post(API + f"/batches/{batch_id}/return", json={"instruction": "补充审查注释"})
    assert returned.status_code == 200, returned.text
    jobs.pop(0)()
    updated = client.get(API + f"/batches/{batch_id}").json()
    assert len(calls) == 2 and "补充审查注释" in calls[1], updated["batch"]["last_error"]
    assert updated["verification"]["head"] != detail["verification"]["head"]
    assert updated["verification"]["status"] == "agent_review"


@pytest.mark.parametrize("problem", ["missing", "dirty", "squashed"])
def test_batch_blocks_incomplete_agent_delivery(tmp_path, monkeypatch, problem):
    client = _client(tmp_path)
    root, remote, _, heads, base = _clean_batch_remote(tmp_path, monkeypatch)
    jobs, calls = [], []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw["runner"])

    def cli(**kw):
        path = Path(kw["worktree_path"])
        calls.append(path)
        if problem == "squashed":
            _git(path, "merge", "--squash", heads[1])
            _git(path, "commit", "-m", "missing merge parents")
        elif problem == "dirty":
            _git(path, "merge", "--no-ff", heads[1], "-m", "merge")
            (path / "draft.txt").write_text("keep", encoding="utf8")
        return SimpleNamespace(ok=True, status="completed", text="完成", error="", metadata={})

    monkeypatch.setattr(ca, "run_cli_harness", cli)
    created = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [1], "auto_publish": True,
    })
    assert created.status_code == 202, created.text
    url = API + "/batches/" + created.json()["batch"]["id"]
    jobs.pop()()
    assert len(calls) == 1 and not jobs
    assert client.get(url).json()["batch"]["status"] == "failed"
    assert client.post(url + "/accept", json={}).status_code == 409
    assert _git(remote, "rev-parse", "main") == base


def test_publish_target_rejects_race_between_check_and_push(tmp_path, monkeypatch):
    remote = tmp_path / "remote.git"
    remote.mkdir()
    _git(remote, "init", "--bare")
    root, base, heads = _merge_repo(tmp_path)
    _git(root, "remote", "add", "origin", str(remote))
    _git(root, "push", "origin", "main:main")
    _git(root, "checkout", "-q", "-b", "integration", "main")
    _git(root, "merge", "--no-ff", heads[1], "-m", "Merge PR #1")
    integration_head = _git(root, "rev-parse", "HEAD")

    other = tmp_path / "other"
    subprocess.run(
        ["git", "clone", str(remote), str(other)],
        check=True, capture_output=True, text=True,
    )
    _git(other, "config", "user.name", "Other")
    _git(other, "config", "user.email", "other@example.test")
    _git(other, "checkout", "-q", "-B", "main", "origin/main")
    _commit(other, {"other.txt": "remote advanced\n"}, "advance remote")
    advanced = _git(other, "rev-parse", "HEAD")

    original = bi.git_tree._run
    seen = []

    def racing_run(path, args, **kwargs):
        tokens = list(args)
        if tokens and tokens[0] == "push" and any("--force-with-lease" in str(t) for t in tokens):
            seen.extend(tokens)
            subprocess.run(
                ["git", "-C", str(other), "push", "origin", "main"],
                check=True, capture_output=True, text=True,
            )
        return original(path, args, **kwargs)

    monkeypatch.setattr(bi.git_tree, "_run", racing_run)
    with pytest.raises(bi.BatchIntegrationError, match="检查后发生变化"):
        bi.publish_target(root, "origin", "main", base, integration_head)
    assert f"--force-with-lease=refs/heads/main:{base}" in seen
    assert _git(remote, "rev-parse", "refs/heads/main") == advanced
    assert advanced != integration_head
