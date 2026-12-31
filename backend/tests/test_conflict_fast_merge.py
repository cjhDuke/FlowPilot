from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

import conflict_agent as ca
import conflict_batch_integration as bi
import conflict_fast_merge as fm
import github_pr
from test_conflict_batch_agent import API, _batch_remote, _git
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


def _items(heads, numbers):
    return [
        {"id": f"pr-{number}", "pr_number": number, "pr_head_sha": heads[number]}
        for number in numbers
    ]


def _refs(numbers):
    return {
        number: {"ref": f"refs/heads/pr/{number}", "sha": ""}
        for number in numbers
    }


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


def _advance_remote(root, remote, name="remote-advance.txt"):
    _git(root, "checkout", "-q", "main")
    (Path(root) / name).write_text("advanced\n", encoding="utf-8")
    _git(root, "add", name)
    _git(root, "commit", "-m", "advance remote main")
    _git(root, "push", "upstream", "main")
    return _git(remote, "rev-parse", "refs/heads/main")


def test_merge_pulls_clean_sequence_keeps_independent_merge_commits(tmp_path):
    root, base, heads = _merge_repo(tmp_path)
    _git(root, "checkout", "-q", "-b", "integration", "main")
    result = fm.merge_pulls(root, base, _items(heads, [1, 2]), _refs([1, 2]))
    assert result["status"] == "merged"
    assert result["clean"] is True
    assert [entry["pr_number"] for entry in result["merged"]] == [1, 2]
    assert all(entry["status"] == "merged" for entry in result["merged"])
    assert result["merged"][0]["merge_commit"] != result["merged"][1]["merge_commit"]
    merges = _git(
        root, "log", "--first-parent", "--merges", "--format=%H %P", f"{base}..{result['head']}",
    ).splitlines()
    assert len(merges) == 2
    parents = {line.split()[0]: line.split()[1:] for line in merges}
    assert parents[result["merged"][1]["merge_commit"]][1] == heads[2]
    assert parents[result["merged"][0]["merge_commit"]][1] == heads[1]


def test_merge_pulls_conflict_keeps_evidence_and_recovers_previous_merges(tmp_path):
    root, base, heads = _merge_repo(tmp_path, conflict=True)
    _git(root, "checkout", "-q", "-b", "integration", "main")
    result = fm.merge_pulls(root, base, _items(heads, [1, 2, 3]), _refs([1, 2, 3]))
    assert result["status"] == "conflict"
    assert result["failed_pr"] == 3
    assert [entry["pr_number"] for entry in result["merged"]] == [1, 2]
    evidence = result["evidence"]
    assert evidence["pr_number"] == 3
    assert evidence["ref"] == "refs/heads/pr/3"
    assert evidence["pr_head"] == heads[3]
    assert evidence["merge_head"] == heads[3]
    assert evidence["conflict_files"] == ["sample.py"]
    assert evidence["output"]
    assert evidence["exit_code"] != 0
    assert evidence["abort_exit_code"] == 0
    assert evidence["clean"] is True
    assert evidence["operation"] == ""
    assert evidence["recovered"] is True
    assert evidence["kept_previous_merges"] is True
    assert evidence["head"] == evidence["before_head"]
    assert evidence["tree"] == evidence["before_tree"]
    assert evidence["remaining"] == [3]
    assert evidence["head"] == result["merged"][1]["merge_commit"]
    assert _git(root, "rev-parse", "HEAD") == evidence["before_head"]
    assert _git(root, "status", "--porcelain") == ""
    assert not (root / ".git" / "MERGE_HEAD").exists()
    for entry in result["merged"]:
        assert ca.git_tree._is_ancestor(root, entry["merge_commit"], "HEAD")


def test_merge_pulls_stops_when_abort_recovery_check_fails(tmp_path, monkeypatch):
    root, base, heads = _merge_repo(tmp_path, conflict=True)
    _git(root, "checkout", "-q", "-b", "integration", "main")
    original = fm.git_tree._run

    def fake_run(path, args, **kwargs):
        if list(args)[:2] == ["merge", "--abort"]:
            return subprocess.CompletedProcess(args, 1, b"", b"abort refused")
        return original(path, args, **kwargs)

    monkeypatch.setattr(fm.git_tree, "_run", fake_run)
    result = fm.merge_pulls(root, base, _items(heads, [1, 2, 3]), _refs([1, 2, 3]))
    assert result["status"] == "recovery_failed"
    assert result["failed_pr"] == 3
    assert "恢复校验未通过" in result["error"]
    assert result["evidence"]["recovered"] is False
    assert result["evidence"]["conflict_files"] == ["sample.py"]
    assert [entry["pr_number"] for entry in result["merged"]] == [1, 2]


def test_quick_plan_selects_related_tests_without_polluting_worktree(tmp_path):
    root, base, heads = _merge_repo(tmp_path)
    _git(root, "checkout", "-q", "-b", "feature", "main")
    _commit(root, {
        "sample.py": "VALUE = 0\nEXTRA = 1\n",
        "test_sample.py": (
            "from sample import EXTRA, VALUE\n\n"
            "def test_value():\n"
            "    assert VALUE == 0\n"
            "    assert EXTRA == 1\n"
        ),
    }, "feature")
    head = _git(root, "rev-parse", "HEAD")
    plan = fm.plan_quick_verification(root, base, head)
    assert plan["tier"] == "quick"
    assert len(plan["commands"]) == 1
    command = plan["commands"][0]
    assert command["kind"] == "pytest"
    assert "-p" in command["argv"] and "no:cacheprovider" in command["argv"]
    assert "test_sample.py" in command["argv"]
    assert command["scope"] == ["sample.py", "test_sample.py"]

    results = fm.execute_commands(root, plan["commands"])
    assert results[0]["status"] == "passed"
    assert results[0]["exit_code"] == 0
    assert _git(root, "status", "--porcelain") == ""
    fields = fm.quick_report_fields(plan, results)
    assert fields["verification_tier"] == "quick"
    assert fields["verification_state"] == "quick_passed"
    assert fields["verification_commands"][0]["exit_code"] == 0
    assert fields["verification_commands"][0]["scope"] == ["sample.py", "test_sample.py"]


def test_quick_plan_falls_back_to_full_when_scope_is_uncertain(tmp_path):
    root, base, _heads = _merge_repo(tmp_path)
    _git(root, "checkout", "-q", "-b", "feature", "main")
    _commit(root, {"pyproject.toml": "[tool.pytest]\n"}, "config")
    config_head = _git(root, "rev-parse", "HEAD")
    plan = fm.plan_quick_verification(root, base, config_head)
    assert plan["tier"] == "full"
    assert plan["commands"] == []

    _git(root, "checkout", "-q", "-b", "unknown", "main")
    _commit(root, {"data.bin": "raw\n"}, "unknown")
    unknown_head = _git(root, "rev-parse", "HEAD")
    plan = fm.plan_quick_verification(root, base, unknown_head)
    assert plan["tier"] == "full"

    _git(root, "checkout", "-q", "-b", "no-test", "main")
    _commit(root, {"module.py": "READY = True\n"}, "no related test")
    no_test_head = _git(root, "rev-parse", "HEAD")
    plan = fm.plan_quick_verification(root, base, no_test_head)
    assert plan["tier"] == "full"
    assert "无法" in plan["reason"]


def test_same_effective_version_reuses_verification_only_when_commands_match():
    commands = [{"command": "python -m pytest -q test_sample.py"}]
    key = fm.verification_fingerprint("head", "tree", "quick", commands)
    dedup = {"key": key, "status": "passed"}
    assert fm.reusable_verification(dedup, "head", "tree", "quick", commands, [{"file": "x"}])
    assert not fm.reusable_verification(dedup, "head", "other", "quick", commands, [{"file": "x"}])
    assert not fm.reusable_verification(
        dedup, "head", "tree", "quick", [{"command": "other"}], [{"file": "x"}],
    )
    assert not fm.reusable_verification(dedup, "head", "tree", "quick", commands, [])
    assert not fm.reusable_verification(
        {**dedup, "status": "failed"}, "head", "tree", "quick", commands, [{"file": "x"}],
    )


def test_batch_clean_merge_skips_agent_and_runs_quick_verification(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, remote, _pulls, heads, base = _clean_batch_remote(tmp_path, monkeypatch)
    jobs, calls = [], []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw["runner"])

    def fake_cli(**kwargs):
        calls.append(kwargs)
        raise AssertionError("无冲突合并不应启动 Agent")

    monkeypatch.setattr(ca, "run_cli_harness", fake_cli)
    created = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [1, 2], "merge_mode": "manual",
    })
    assert created.status_code == 202, created.text
    batch_id = created.json()["batch"]["id"]
    jobs.pop(0)()

    with client.app.state.connect() as conn:
        batch = ca._dict(conn.execute(
            "SELECT * FROM wb_conflict_batch WHERE id=?", (batch_id,),
        ).fetchone())
        items = ca._batch_pr_rows(conn, batch_id)
    assert calls == []
    assert batch["status"] == "waiting_acceptance", batch["last_error"]
    assert batch["verification_status"] == "passed"
    assert batch["verification_tier"] == "quick"
    assert batch["verification_state"] == "quick_passed"
    assert batch["publish_state"] == "pending"
    assert _git(remote, "rev-parse", "refs/heads/main") == base
    assert all(item["integration_commit"] for item in items)
    worktree = Path(batch["integration_worktree_path"])
    assert _git(worktree, "status", "--porcelain") == ""
    detail = client.get(API + f"/batches/{batch_id}").json()
    assert detail["verification"]["tier"] == "quick"
    assert detail["verification"]["state"] == "quick_passed"
    assert detail["verification"]["status"] == "passed"
    commands = detail["verification"]["commands"]
    assert commands and all(item["exit_code"] == 0 for item in commands)
    assert any("test_sample.py" in item["command"] for item in commands)
    assert set(detail["verification"]["scope"]) >= {"sample.py", "test_sample.py"}
    evidence = ca.batch_integration.inspect_merges(worktree, base, items)
    assert evidence["all_merged"] is True
    assert set(heads.values()) <= {
        parent for entry in evidence["merges"] for parent in entry["merge_parents"][1:]
    }


def test_batch_conflict_hands_remaining_prs_to_agent_with_evidence(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, _remote, _pulls, heads, base = _batch_remote(tmp_path, monkeypatch)
    jobs, calls = [], []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw["runner"])
    monkeypatch.setattr(
        ca.conflict_fast_merge, "plan_quick_verification",
        lambda *a, **k: {"tier": "full", "reason": "测试固定门禁", "commands": [], "changed_files": []},
    )

    def fast_gate(session, report, **kwargs):
        tree = ca.triage._git(session["worktree_path"], "write-tree").strip()
        report.update(
            status="passed", tree=tree, planned=1, planned_cases=1,
            required_case_ids=["suite::pytest"], summary="固定门禁通过",
            tests=[{
                "file": "pytest", "status": "passed", "reason": "通过", "failures": [],
                "timed_out": False, "exit_code": 0, "exit_kind": "success",
                "completed_cases": 1, "passed_cases": ["test_sample.py::test_value"],
                "cases": [{
                    "id": "suite::pytest", "name": "全量套件：pytest", "status": "passed",
                    "required": True, "whole_file": True, "runnable": True,
                }],
            }],
        )

    monkeypatch.setattr(ca.triage, "verify", fast_gate)

    def fake_cli(**kwargs):
        calls.append(kwargs)
        path = Path(kwargs["worktree_path"])
        refs = {}
        for line in _git(path, "for-each-ref", "--format=%(refname)", "refs/flowpilot/batch/").splitlines():
            if "/pr/" in line:
                refs[int(line.rsplit("/", 1)[-1])] = line
        for number in sorted(refs):
            if ca.git_tree._is_ancestor(path, _git(path, "rev-parse", refs[number]), "HEAD"):
                continue
            subprocess.run(
                ["git", "-C", str(path), "merge", "--no-ff", "--no-commit", refs[number]],
                text=True, capture_output=True,
            )
            (path / "sample.py").write_text("VALUE = 'pr-2'\n", encoding="utf-8")
            _git(path, "add", "sample.py")
            _git(path, "commit", "-m", f"Merge PR #{number}")
        return SimpleNamespace(
            ok=True, status="completed", text="已解决剩余冲突并验证。", error="", metadata={},
        )

    monkeypatch.setattr(ca, "run_cli_harness", fake_cli)
    created = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [1, 2], "merge_mode": "manual",
    })
    assert created.status_code == 202, created.text
    data = created.json()
    batch_id = data["batch"]["id"]
    jobs.pop(0)()

    with client.app.state.connect() as conn:
        batch = ca._dict(conn.execute(
            "SELECT * FROM wb_conflict_batch WHERE id=?", (batch_id,),
        ).fetchone())
        items = ca._batch_pr_rows(conn, batch_id)
    assert len(calls) == 1
    prompt = calls[0].get("prompt", "")
    assert "失败 PR" in prompt
    assert "sample.py" in prompt
    assert "冲突" in prompt
    assert batch["status"] == "waiting_acceptance", batch["last_error"]
    with client.app.state.connect() as conn:
        report = ca.triage.load(conn, data["agent_session_id"], str(root))
    evidence = report["fast_merge"]["evidence"]
    assert report["fast_merge"]["status"] == "conflict"
    assert evidence["conflict_files"] == ["sample.py"]
    assert evidence["output"]
    assert evidence["exit_code"] != 0
    assert evidence["abort_exit_code"] == 0
    assert evidence["recovered"] is True
    assert evidence["head"] == evidence["before_head"]
    assert _git(batch["integration_worktree_path"], "status", "--porcelain") == ""
    merged = ca.batch_integration.inspect_merges(batch["integration_worktree_path"], batch["integration_base"], items)
    assert merged["all_merged"] is True
    assert {entry["pr_number"] for entry in merged["merges"]} == {1, 2}


def test_batch_uncertain_scope_runs_full_gate_without_agent(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, _remote, _pulls, _heads, base = _clean_batch_remote(tmp_path, monkeypatch)
    # Add a clean PR whose Python source has no discoverable related test.
    _git(root, "checkout", "-q", "-b", "pr/3", base)
    _commit(root, {"module.py": "READY = True\n"}, "PR 3")
    head3 = _git(root, "rev-parse", "HEAD")
    _git(root, "push", "upstream", f"{head3}:refs/pull/3/head")
    _git(root, "checkout", "-q", "main")
    pulls = github_pr.list_pulls()["pulls"]
    pulls.append({
        "number": 3, "title": "PR 3", "body": "无相关测试", "state": "open",
        "draft": False, "merged": False, "html_url": "https://github.test/pull/3",
        "base": {"ref": "main", "repo": "upstream/repo", "sha": base},
        "head": {"ref": "pr/3", "repo": "me/repo", "sha": head3},
        "mergeable_state": "clean",
    })
    jobs, calls, gates = [], [], []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw["runner"])

    def fake_cli(**kwargs):
        calls.append(kwargs)
        raise AssertionError("验证范围不确定时不应启动 Agent")

    def fast_gate(session, report, **kwargs):
        gates.append(session["id"])
        tree = ca.triage._git(session["worktree_path"], "write-tree").strip()
        report.update(
            status="passed", tree=tree, planned=1, planned_cases=1,
            required_case_ids=["suite::pytest"], summary="固定门禁通过",
            tests=[{
                "file": "pytest", "status": "passed", "reason": "通过", "failures": [],
                "timed_out": False, "exit_code": 0, "exit_kind": "success",
                "completed_cases": 1, "passed_cases": ["test_sample.py::test_value"],
                "cases": [{
                    "id": "suite::pytest", "name": "全量套件：pytest", "status": "passed",
                    "required": True, "whole_file": True, "runnable": True,
                }],
            }],
        )

    monkeypatch.setattr(ca, "run_cli_harness", fake_cli)
    monkeypatch.setattr(ca.triage, "verify", fast_gate)
    created = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [3], "merge_mode": "manual",
    })
    assert created.status_code == 202, created.text
    batch_id = created.json()["batch"]["id"]
    jobs.pop(0)()
    with client.app.state.connect() as conn:
        batch = ca._dict(conn.execute(
            "SELECT * FROM wb_conflict_batch WHERE id=?", (batch_id,),
        ).fetchone())
    assert calls == []
    assert gates == [created.json()["agent_session_id"]]
    assert batch["status"] == "waiting_acceptance", batch["last_error"]
    assert batch["verification_tier"] == "full"
    assert batch["verification_state"] == "full_passed"


def test_batch_quick_failure_repairs_with_agent_and_reverifies(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, _remote, pulls, _heads, _base = _clean_batch_remote(tmp_path, monkeypatch)
    # PR 1 leaves the base test expectation untouched, so quick pytest fails.
    _git(root, "checkout", "-q", "-B", "pr/1", "main")
    _commit(root, {"sample.py": "VALUE = 'broken'\n"}, "PR 1 broken value")
    broken_head = _git(root, "rev-parse", "HEAD")
    _git(root, "push", "--force", "upstream", f"{broken_head}:refs/pull/1/head")
    pulls[0]["head"]["sha"] = broken_head
    _git(root, "checkout", "-q", "main")

    jobs, calls = [], []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw["runner"])

    def fake_cli(**kwargs):
        calls.append(kwargs)
        path = Path(kwargs["worktree_path"])
        (path / "sample.py").write_text("VALUE = 'pr-1'\n", encoding="utf-8")
        _git(path, "add", "sample.py")
        _git(path, "commit", "-m", "修复验证失败")
        with client.app.state.connect() as conn:
            conn.execute(
                "INSERT INTO wb_conflict_event(id,session_id,kind,title,detail,data,created) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    ca.main_agents.conflict_delivery_event_id(kwargs["turn_message_id"]),
                    kwargs["task_id"], "delivery_request", "请求交付验收",
                    "修复完成", "{}", "2026-01-01T00:00:00Z",
                ),
            )
            conn.commit()
        return SimpleNamespace(
            ok=True, status="completed",
            text="已修复。",
            error="", metadata={},
        )

    monkeypatch.setattr(ca, "run_cli_harness", fake_cli)
    created = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [1], "merge_mode": "manual",
    })
    assert created.status_code == 202, created.text
    batch_id = created.json()["batch"]["id"]
    jobs.pop(0)()
    with client.app.state.connect() as conn:
        batch = ca._dict(conn.execute(
            "SELECT * FROM wb_conflict_batch WHERE id=?", (batch_id,),
        ).fetchone())
    assert len(calls) == 1
    prompt = calls[0].get("prompt", "")
    assert "验证未通过" in prompt
    assert "待排查失败与阻断" in prompt
    assert "test_sample.py" in prompt or "test_value" in prompt
    assert batch["status"] == "waiting_acceptance", batch["last_error"]
    assert batch["verification_tier"] == "quick"
    assert batch["verification_state"] == "quick_passed"


def test_batch_skip_verification_marks_unverified_and_never_auto_publishes(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, remote, _pulls, _heads, base = _clean_batch_remote(tmp_path, monkeypatch)
    jobs, calls = [], []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw["runner"])

    def fake_cli(**kwargs):
        calls.append(kwargs)
        raise AssertionError("跳过验证且无冲突时不应启动 Agent")

    monkeypatch.setattr(ca, "run_cli_harness", fake_cli)
    unconfirmed = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [1], "skip_verification": True,
    })
    assert unconfirmed.status_code == 422
    created = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [1],
        "skip_verification": True, "confirm_skip_verification": True,
        "auto_publish": True,
    })
    assert created.status_code == 202, created.text
    data = created.json()
    batch_id = data["batch"]["id"]
    assert data["batch"]["skip_verification"] == 1
    assert data["batch"]["auto_publish"] == 0
    jobs.pop(0)()

    with client.app.state.connect() as conn:
        batch = ca._dict(conn.execute(
            "SELECT * FROM wb_conflict_batch WHERE id=?", (batch_id,),
        ).fetchone())
    assert calls == []
    assert batch["status"] == "waiting_acceptance", batch["last_error"]
    assert batch["verification_status"] == "unverified"
    assert batch["verification_tier"] == "skipped"
    assert batch["verification_state"] == "unverified"
    assert batch["publish_state"] == "pending"
    assert _git(remote, "rev-parse", "refs/heads/main") == base
    detail = client.get(API + f"/batches/{batch_id}").json()
    assert detail["verification"]["status"] == "unverified"
    assert detail["verification"]["state"] == "unverified"
    assert detail["verification"]["tier"] == "skipped"

    accepted = client.post(API + f"/batches/{batch_id}/accept", json={})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["batch"]["publish_state"] == "published"
    assert _git(remote, "rev-parse", "refs/heads/main") == batch["verified_head"]


def test_batch_auto_publish_after_quick_verification(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, remote, _pulls, _heads, base = _clean_batch_remote(tmp_path, monkeypatch)
    jobs, calls = [], []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw["runner"])

    def fake_cli(**kwargs):
        calls.append(kwargs)
        raise AssertionError("无冲突且验证通过时不应启动 Agent")

    monkeypatch.setattr(ca, "run_cli_harness", fake_cli)
    created = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [1, 2],
        "auto_publish": True,
    })
    assert created.status_code == 202, created.text
    batch_id = created.json()["batch"]["id"]
    jobs.pop(0)()
    with client.app.state.connect() as conn:
        batch = ca._dict(conn.execute(
            "SELECT * FROM wb_conflict_batch WHERE id=?", (batch_id,),
        ).fetchone())
    assert calls == []
    assert batch["verification_state"] == "quick_passed"
    assert batch["status"] == "completed", batch["last_error"]
    assert batch["publish_state"] == "published"
    assert _git(remote, "rev-parse", "refs/heads/main") == batch["verified_head"]
    assert batch["verified_head"] != base


def test_batch_auto_publish_stops_when_remote_baseline_changes(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, remote, _pulls, _heads, base = _clean_batch_remote(tmp_path, monkeypatch)
    jobs, calls, advanced = [], [], []
    client.app.state.workbench_scheduler.enqueue = lambda **kw: jobs.append(kw["runner"])

    def fake_cli(**kwargs):
        calls.append(kwargs)
        raise AssertionError("基线变化时不应启动 Agent")

    original = ca.conflict_fast_merge.execute_commands

    def racing_execute(path, commands, **kwargs):
        results = original(path, commands, **kwargs)
        if not advanced:
            advanced.append(_advance_remote(root, remote))
        return results

    monkeypatch.setattr(ca, "run_cli_harness", fake_cli)
    monkeypatch.setattr(ca.conflict_fast_merge, "execute_commands", racing_execute)
    created = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [1], "auto_publish": True,
    })
    assert created.status_code == 202, created.text
    batch_id = created.json()["batch"]["id"]
    jobs.pop(0)()
    with client.app.state.connect() as conn:
        batch = ca._dict(conn.execute(
            "SELECT * FROM wb_conflict_batch WHERE id=?", (batch_id,),
        ).fetchone())
    assert calls == []
    assert advanced and advanced[0] != base
    assert batch["status"] == "failed", batch
    assert batch["publish_state"] == "failed"
    assert batch["verification_status"] == "invalidated"
    assert "目标分支基线" in batch["last_error"]
    assert _git(remote, "rev-parse", "refs/heads/main") == advanced[0]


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


