"""Exercise the conflict HTTP workflow with local Git and an isolated test database."""
from pathlib import Path
from types import SimpleNamespace

import pytest

import conflict_agent
import conflict_test_triage as triage
from test_conflict_resolution import _client, _git, _repo, _requirement, requirement_lock_remote


def _write(root, name, content):
    (root / name).write_text(content, encoding="utf-8")


@pytest.mark.parametrize("failure", ["new", "related", "unrelated"])
def test_conflict_tests_gate_commit_and_record_followup(tmp_path, monkeypatch, failure, requirement_lock_remote):
    client = _client(tmp_path)
    root, worktree = _repo(tmp_path)
    expected_core = 3 if failure != "related" else 4
    _write(root, "core.py", "value = 0\n")
    _write(root, "widget.py", "value = 0\n")
    _write(root, "test_core.py", f"""
from core import value

def test_core():
    assert value in (0, 1, {expected_core})
""")
    if failure == "related":
        _write(root, "test_core.py", """
import pytest
from core import value

def test_core():
    if value != 4:
        pytest.fail('existing core failure')
""")
    _write(root, "test_widget.py", f"""
def test_widget():
    assert {failure != 'unrelated'}, 'existing widget failure'
""")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "add test fixtures")
    _git(worktree, "merge", "--ff-only", "main")
    _write(worktree, "core.py", "value = 2\n")
    _write(worktree, "widget.py", "value = 2\n")
    _git(worktree, "commit", "-am", "feature")
    original_head = triage._git(worktree, "rev-parse", "HEAD").strip()
    _write(root, "core.py", "value = 1\n")
    _git(root, "commit", "-am", "main change")

    monkeypatch.setattr(conflict_agent.github_pr, "get_pull", lambda *a, **kw: {"pull": {
        "head": {"ref": "feature/conflict"}, "base": {"ref": "main"},
    }})
    monkeypatch.setattr(conflict_agent, "_build_env_overrides", lambda *a: {})
    monkeypatch.setattr(conflict_agent, "_requirement_pushed_tip",
                        lambda db, session: conflict_agent._check_workspace(session, allow_untracked=True))
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: kwargs["runner"]()
    req = _requirement(client, root, worktree)
    base = "/api/workbench/conflict-agents"
    session = client.post(f"{base}/from-requirement/{req}").json()["session"]
    url = f"{base}/sessions/{session['id']}"

    def resolve(**kwargs):
        checkout = Path(kwargs["worktree_path"])
        assert (checkout / ".git").exists()
        assert triage._paths(checkout, "diff", "--name-only", "--diff-filter=U", "-z") == {"core.py"}
        _write(checkout, "core.py", f"value = {3 if failure == 'unrelated' else 9}\n")
        _git(checkout, "add", "--", "core.py")
        return SimpleNamespace(ok=True, text="合并已解决", error="", status="completed")

    if failure == "unrelated":
        def edit_without_staging(**kwargs):
            _write(Path(kwargs["worktree_path"]), "core.py", "value = 3\n")
            return SimpleNamespace(ok=True, text="已编辑，尚未暂存", error="", status="completed")

        monkeypatch.setattr(conflict_agent, "run_cli_harness", edit_without_staging)
        assert client.post(f"{url}/run", json={}).status_code == 202
        pending = client.get(url).json()
        assert pending["session"]["status"] == "failed"
        assert "未标记为已解决" in pending["session"]["last_error"]
        assert pending["triage"]["tests"] == []
        assert triage._git(worktree, "rev-parse", "HEAD").strip() == original_head
        _write(worktree, "test_unrelated_draft.py", "raise AssertionError('无关未跟踪文件')\n")

    monkeypatch.setattr(conflict_agent, "run_cli_harness", resolve)
    assert client.post(f"{url}/run", json={}).status_code == 202
    result = client.get(url).json()
    report = result["triage"]
    assert report["conflicts"] == ["core.py"]
    assert report["planned"] == 2
    assert [(test["file"], test["required"]) for test in report["tests"]] == [
        ("test_core.py", True), ("test_widget.py", False),
    ]
    errors = [entry for test in report["tests"] for entry in test["failures"]]
    assert [entry["kind"] for entry in errors] == [failure], result
    followup = f"{url}/failures/{errors[0]['id']}/followup"
    if failure == "related":
        assert result["session"]["status"] == "awaiting_acceptance", result
        assert "1 项既有相关失败" in report["summary"]
        assert report["tests"][0]["status"] == "deferred"
        assert client.post(followup).status_code == 404
    elif failure == "unrelated":
        assert "1 项既有无关失败" in report["summary"]
        assert result["session"]["status"] == "awaiting_acceptance", result
        assert triage._git(worktree, "rev-parse", "HEAD").strip() != original_head
        assert (worktree / "test_unrelated_draft.py").is_file()
        assert "test_unrelated_draft.py" not in triage._paths(
            worktree, "ls-tree", "-r", "--name-only", "-z", "HEAD",
        )
        first = client.post(followup)
        assert first.status_code == 200, first.text
        assert client.post(followup).json() == first.json()
        cards = client.get("/api/kanban").json()
        backlog = [card for card in cards if card["status"] == "backlog"]
        assert [card["id"] for card in backlog] == [first.json()["requirement_id"]]
        assert "existing widget failure" in backlog[0]["detail"]
    else:
        assert result["session"]["status"] == "failed", result
        assert triage._git(worktree, "rev-parse", "HEAD").strip() == original_head
        assert client.post(followup).status_code == 404
        assert client.post(f"{url}/accept", json={}).status_code == 409

        def repair(**kwargs):
            assert "test_core.py" in kwargs["prompt"]
            checkout = Path(kwargs["worktree_path"])
            _write(checkout, "core.py", f"value = {expected_core}\n")
            _git(checkout, "add", "--", "core.py")
            return SimpleNamespace(ok=True, text="已修复 core", error="", status="completed")

        monkeypatch.setattr(conflict_agent, "run_cli_harness", repair)
        assert client.post(f"{url}/run", json={}).status_code == 202
        retried = client.get(url).json()
        assert retried["session"]["status"] == "awaiting_acceptance", retried
        assert retried["triage"]["status"] == "passed"
