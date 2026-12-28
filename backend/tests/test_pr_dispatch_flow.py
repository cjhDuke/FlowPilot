import copy
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from test_conflict_resolution import _client, _git, _remote_batch_fixture

import check_runner
import conflict_agent


API = "/api/workbench/conflict-agents"


@pytest.fixture(scope="session", autouse=True)
def _leave_pytest_temps_removable(tmp_path_factory):
    yield
    if os.name == "nt":
        check_runner._make_tree_writable(tmp_path_factory.getbasetemp())


def _selection_reply(manifest):
    return (
        "已完成只读选测。\n"
        + conflict_agent.conflict_test_policy.SELECTION_START + "\n"
        + json.dumps(manifest, ensure_ascii=False) + "\n"
        + conflict_agent.conflict_test_policy.SELECTION_END
    )


def _sha(path, revision):
    return subprocess.check_output(
        ["git", "-C", str(path), "rev-parse", revision],
        text=True,
    ).strip()


@pytest.mark.parametrize("mode", ["auto", "manual"])
def test_repair_only_regression_then_merge_with_known_failure(tmp_path, monkeypatch, mode):
    client = _client(tmp_path)
    root, topic, pulls, _ = _remote_batch_fixture(client, tmp_path, monkeypatch)
    (topic / "test_core.py").write_text(
        "from core import value\n"
        "def test_existing(): assert value == 0, 'existing failure'\n"
        "def test_value(): assert value > 0\n", encoding="utf-8",
    )
    (topic / "core.py").write_text("value = 1\n", encoding="utf-8")
    _git(topic, "add", ".")
    _git(topic, "commit", "-m", "baseline with one known failure")
    _git(root, "merge", "--ff-only", _sha(topic, "HEAD"))
    _git(root, "push", "upstream", "main")
    base = _sha(root, "main")
    (topic / "core.py").write_text("value = -2\n", encoding="utf-8")
    _git(topic, "commit", "-am", "introduce a regression")
    _git(topic, "push", "upstream", "HEAD:refs/pull/7/head")
    pull = pulls[0]
    pull["head"]["sha"] = _sha(topic, "HEAD")
    pull.update(mergeable=True, mergeable_state="clean")
    jobs, merged, repairs, selections = [], [], [], []
    client.app.state.workbench_scheduler.enqueue = lambda **job: jobs.append(job["runner"])
    monkeypatch.setattr(conflict_agent, "_build_env_overrides", lambda *args: {})

    def repair(**kwargs):
        if kwargs.get("mode") == "readonly":
            selections.append(kwargs["prompt"])
            assert "core.py" in kwargs["prompt"] and "test_core.py" in kwargs["prompt"]
            assert "不修改工作区、不执行测试" in kwargs["prompt"]
            return SimpleNamespace(ok=True, status="completed", text=_selection_reply({
                "scope": "affected_modules",
                "summary": "core.py 改动由 test_core.py 的两个用例覆盖",
                "checks": [
                    {"kind": "pytest", "file": "test_core.py", "selector": "test_existing",
                     "reason": "core.py 改动影响既有失败用例"},
                    {"kind": "pytest", "file": "test_core.py", "selector": "test_value",
                     "reason": "core.py 改动影响主要用例"},
                ],
                "coverage": [{
                    "paths": ["core.py"],
                    "checks": [
                        "pytest::test_core.py::test_existing",
                        "pytest::test_core.py::test_value",
                    ],
                    "reason": "两个用例直接依赖 core.py",
                }],
                "limitations": [],
            }), error="")
        repairs.append(kwargs["prompt"])
        assert "test_value" in kwargs["prompt"] and "test_existing" in kwargs["prompt"]
        assert "全部失败、超时和阻断" in kwargs["prompt"]
        (Path(kwargs["worktree_path"]) / "core.py").write_text("value = 2\n", encoding="utf-8")
        return SimpleNamespace(ok=True, status="completed", text="已修复新增失败", error="")

    def publish(conn, session, guard):
        guard()
        tip = _sha(session["worktree_path"], "HEAD")
        pull["head"]["sha"] = tip
        _git(root, "push", "upstream", f"{tip}:refs/pull/7/head")
        conn.execute("UPDATE wb_conflict_session SET pr_head_sha=? WHERE id=?", (tip, session["id"]))
        conn.commit()
        return tip

    def merge(conn, number, body, *, conflict_guard, conflict_repo):
        conflict_guard()
        assert body.expected_sha == pull["head"]["sha"]
        merged.append(number)
        return {"merged": True}

    monkeypatch.setattr(conflict_agent, "run_cli_harness", repair)
    monkeypatch.setattr(conflict_agent, "_publish_remote_resolution", publish)
    monkeypatch.setattr(conflict_agent.github_pr, "get_pull", lambda *a, **kw: {"pull": pull})
    monkeypatch.setattr(conflict_agent.github_pr, "merge_pull", merge)
    response = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [7], "merge_mode": mode,
    })
    assert response.status_code == 202, response.text
    url = f"{API}/sessions/{response.json()['session_id']}"
    jobs.pop()()
    detail = client.get(url).json()
    assert not detail["session"]["last_error"], detail["session"]["last_error"]
    assert len(repairs) == 1
    assert len(selections) == 1
    messages = [msg["content"] for msg in detail["messages"]]
    assert sum("开始验证合并结果" in text for text in messages) == 2
    assert any("第 1/8 次修复" in text and "test_value" in text for text in messages)
    assert any("不阻止合并" in text and "test_existing" in text and base[:12] in text for text in messages)
    test, = detail["triage"]["tests"]
    assert test["status"] == "deferred" and test["baseline"] == "failed"
    assert len(test["failures"]) == 1 and "test_existing" in test["failures"][0]["case"]
    if mode == "manual":
        assert not merged and detail["session"]["status"] == "awaiting_acceptance"
        client.post(url + "/accept", json={}).raise_for_status()
    assert merged == [7]


@pytest.mark.parametrize("request_full", [False, True])
def test_no_conflict_source_change_runs_readonly_selection_agent_and_exact_case(
    tmp_path, monkeypatch, request_full,
):
    client = _client(tmp_path)
    root, topic, pulls, _ = _remote_batch_fixture(client, tmp_path, monkeypatch)
    (root / "AGENTS.md").write_text(
        "# 项目规则\n\n```powershell\nnode --test\npython -m pytest -q\n```\n\n自定义标准命令说明。\n",
        encoding="utf-8",
    )
    _git(root, "add", "AGENTS.md")
    _git(root, "commit", "-m", "add agents guide")
    _git(root, "push", "upstream", "main")
    (topic / "core.py").write_text("value = 1\n", encoding="utf-8")
    (topic / "test_core.py").write_text(
        "from core import value\n"
        "def test_value(): assert value == 1\n"
        "def test_other(): assert True\n",
        encoding="utf-8",
    )
    _git(topic, "add", ".")
    _git(topic, "commit", "-m", "add conflict-free source change")
    sha = _sha(topic, "HEAD")
    _git(root, "push", "upstream", f"{sha}:refs/pull/7/head")
    pull = pulls[0]
    pull["head"]["sha"] = sha
    pull.update(mergeable=True, mergeable_state="clean")
    jobs, merged, selection_calls, executed = [], [], [], []
    client.app.state.workbench_scheduler.enqueue = (
        lambda **job: jobs.append(job["runner"]) or {"id": "q"}
    )
    monkeypatch.setattr(conflict_agent, "_build_env_overrides", lambda *args: {})
    monkeypatch.setattr(
        conflict_agent.github_pr, "get_pull", lambda db, number, **kwargs: {"pull": pull},
    )

    def selection_agent(**kwargs):
        selection_calls.append(kwargs)
        assert kwargs["mode"] == "readonly"
        assert kwargs["timeout"] == 600
        prompt = kwargs["prompt"]
        if len(selection_calls) == 2:
            assert request_full and 'scope="full"' in prompt
            assert "test_core.py::test_value" in prompt
            return SimpleNamespace(ok=True, status="completed", text=_selection_reply({
                "scope": "full", "summary": "用户补充全量验证",
                "checks": [{"kind": "suite", "runner": "pytest", "reason": "用户要求"}],
                "coverage": [{"paths": ["core.py", "test_core.py"], "checks": ["suite::pytest"],
                              "reason": "全量回归"}],
            }), error="")
        query = client.post(f"{API}/sessions/{session_id}/run", json={"instruction": "还在进行吗"})
        assert "只读选测" in query.json()["progress_reply"]
        assert query.json()["pending_messages"] == []
        for expected in (
            "core.py", "test_core.py", "AGENTS.md", "自定义标准命令说明",
            "不修改工作区、不执行测试", "base..tree", "logic_issue", "主线另改",
        ):
            assert expected in prompt, expected
        return SimpleNamespace(ok=True, status="completed", text=_selection_reply({
            "scope": "affected_modules",
            "summary": "core.py 改动由 test_core.py::test_value 精确覆盖",
            "checks": [{
                "kind": "pytest", "file": "test_core.py", "selector": "test_value",
                "reason": "core.py 改动影响该用例",
            }],
            "coverage": [{
                "paths": ["core.py", "test_core.py"],
                "checks": ["pytest::test_core.py::test_value"],
                "reason": "改动源码和新增测试文件都由该用例覆盖",
            }],
            "limitations": [],
        }), error="")

    def fake_execute(root_path, tree, plan_jobs, **options):
        executed.append(plan_jobs)
        if request_full and len(executed) == 1:
            follow = client.post(f"{API}/sessions/{session_id}/run", json={"instruction": "再跑全量测试"})
            assert follow.json()["followup"]
        results = {}
        for entry, _item in plan_jobs:
            cases = entry.get("cases") or []
            selectors = [case.get("selector") or case["id"] for case in cases]
            entry.update(
                status="passed", reason="通过", timed_out=False,
                completed_cases=len(cases), elapsed_seconds=0.1,
            )
            results[entry["file"]] = {
                "status": "passed", "reason": "通过", "output": "",
                "timed_out": False, "completed_cases": len(cases),
                "elapsed_seconds": 0.1, "passed_cases": selectors,
            }
        return results

    def publish(conn, session, guard):
        guard()
        tip = conflict_agent._check_workspace(session, allow_untracked=True)
        pull["head"]["sha"] = tip
        conn.execute(
            "UPDATE wb_conflict_session SET pr_head_sha=? WHERE id=?",
            (tip, session["id"]),
        )
        conn.commit()
        return tip

    def merge(conn, number, body, *, conflict_guard, conflict_repo):
        conflict_guard()
        merged.append(number)
        return {"merged": True, "worktree_cleanup": {"deleted": False}}

    monkeypatch.setattr(conflict_agent, "run_cli_harness", selection_agent)
    monkeypatch.setattr(conflict_agent.triage.conflict_checks, "execute", fake_execute)
    monkeypatch.setattr(conflict_agent, "_publish_remote_resolution", publish)
    monkeypatch.setattr(conflict_agent.github_pr, "merge_pull", merge)
    response = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [7], "merge_mode": "auto",
    })
    assert response.status_code == 202, response.text
    session_id = response.json()["session_id"]
    jobs.pop()()
    detail = client.get(f"{API}/sessions/{session_id}").json()
    assert not detail["session"]["last_error"], detail["session"]["last_error"]
    assert len(selection_calls) == (2 if request_full else 1)
    session = detail["session"]
    assert selection_calls[0]["worktree_path"] != session["worktree_path"]
    assert len(executed) == len(selection_calls)
    entry, item = executed[0][0]
    assert entry["file"] == "test_core.py"
    argv = item["argv"]
    assert "test_core.py::test_value" in argv
    assert all("test_other" not in arg for arg in argv)
    assert detail["triage"]["selection_source"] == ("user_full" if request_full else "agent")
    assert detail["triage"]["selection_scope"] == ("full" if request_full else "affected_modules")
    if request_full:
        assert {group["file"] for group, _ in executed[1]} == {"test_core.py", "pytest"}
    assert [case["name"] for case in entry["cases"]] == ["test_value"]
    assert merged == [7]


def test_docs_only_batch_pr_skips_tests_without_agent_or_full_suite(
    tmp_path, monkeypatch,
):
    client = _client(tmp_path)
    root, _topic, pulls, _ = _remote_batch_fixture(client, tmp_path, monkeypatch)
    pull = pulls[0]
    pull.update(mergeable=True, mergeable_state="clean")
    jobs, merged = [], []
    client.app.state.workbench_scheduler.enqueue = (
        lambda **job: jobs.append(job["runner"]) or {"id": "q"}
    )
    monkeypatch.setattr(
        conflict_agent, "run_cli_harness",
        lambda **kwargs: pytest.fail("仅文档改动不应调用 Agent"),
    )
    monkeypatch.setattr(
        conflict_agent.triage.conflict_checks, "execute",
        lambda *args, **kwargs: pytest.fail("仅文档改动不应运行测试"),
    )
    monkeypatch.setattr(
        conflict_agent.github_pr, "get_pull", lambda db, number, **kwargs: {"pull": pull},
    )

    workspace = conflict_agent.github_pr._workspace(root)
    versions = []
    original = conflict_agent._ensure_remote_worktree

    def prepare(db, session, **kwargs):
        versions.append(conflict_agent.conflict_lease.inspect(workspace)["version"])
        return original(db, session, **kwargs)

    monkeypatch.setattr(conflict_agent, "_ensure_remote_worktree", prepare)

    def publish(conn, session, guard):
        guard()
        tip = conflict_agent._check_workspace(session, allow_untracked=True)
        pull["head"]["sha"] = tip
        conn.execute(
            "UPDATE wb_conflict_session SET pr_head_sha=? WHERE id=?",
            (tip, session["id"]),
        )
        conn.commit()
        return tip

    def merge(conn, number, body, *, conflict_guard, conflict_repo):
        conflict_guard()
        assert conflict_agent.conflict_lease.inspect(workspace)["version"] == versions[0]
        merged.append(number)
        return {"merged": True, "worktree_cleanup": {"deleted": False}}

    monkeypatch.setattr(conflict_agent, "_publish_remote_resolution", publish)
    monkeypatch.setattr(conflict_agent.github_pr, "merge_pull", merge)
    response = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [7], "merge_mode": "auto",
    })
    assert response.status_code == 202, response.text
    session_id = response.json()["session_id"]
    jobs.pop()()
    detail = client.get(f"{API}/sessions/{session_id}").json()
    assert not detail["session"]["last_error"], detail["session"]["last_error"]
    assert detail["triage"]["status"] == "skipped"
    assert detail["triage"]["selection_source"] == "rule_skip"
    assert "仅文档改动" in detail["triage"]["summary"]
    assert any(
        "按规则跳过功能测试" in event["title"]
        for event in detail["events"]
    )
    assert merged == [7]
    assert not conflict_agent.conflict_repo_lock.current(workspace)
    assert [e["title"] for e in detail["events"]].count("已取得远端仓库锁") == 1


def test_candidate_timeout_is_automatically_diagnosed_and_repaired(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root, topic, pulls, _ = _remote_batch_fixture(client, tmp_path, monkeypatch)
    test_file = topic / "test_core.py"
    test_file.write_text(
        "import time\n"
        "from core import value\n"
        "def test_value():\n"
        "    if value < 0:\n"
        "        time.sleep(20)\n"
        "    assert value > 0\n",
        encoding="utf-8",
    )
    (topic / "core.py").write_text("value = 1\n", encoding="utf-8")
    (topic / ".flowpilot").mkdir()
    (topic / ".flowpilot/conflict-tests.json").write_text(
        '{"backend":1,"suite":1}', encoding="utf-8",
    )
    _git(topic, "add", ".")
    _git(topic, "commit", "-m", "add timeout regression fixture")
    _git(root, "merge", "--ff-only", _sha(topic, "HEAD"))
    _git(root, "push", "upstream", "main")
    (topic / "core.py").write_text("value = -2\n", encoding="utf-8")
    _git(topic, "commit", "-am", "introduce a hanging regression")
    _git(topic, "push", "upstream", "HEAD:refs/pull/7/head")
    pull = pulls[0]
    pull["head"]["sha"] = _sha(topic, "HEAD")
    pull.update(mergeable=True, mergeable_state="clean")
    jobs, merged, repairs, selections = [], [], [], []
    client.app.state.workbench_scheduler.enqueue = lambda **job: jobs.append(job["runner"])
    monkeypatch.setattr(conflict_agent, "_build_env_overrides", lambda *args: {})

    def repair(**kwargs):
        if kwargs.get("mode") == "readonly":
            selections.append(kwargs["prompt"])
            assert "core.py" in kwargs["prompt"] and "test_core.py" in kwargs["prompt"]
            return SimpleNamespace(ok=True, status="completed", text=_selection_reply({
                "scope": "affected_modules",
                "summary": "core.py 改动由 test_core.py::test_value 覆盖",
                "checks": [{
                    "kind": "pytest", "file": "test_core.py", "selector": "test_value",
                    "reason": "core.py 改动直接影响该用例",
                }],
                "coverage": [{
                    "paths": ["core.py"],
                    "checks": ["pytest::test_core.py::test_value"],
                    "reason": "test_value 直接依赖 core.py",
                }],
                "limitations": [],
            }), error="")
        repairs.append(kwargs["prompt"])
        assert "测试超时" in kwargs["prompt"] and "test_core.py" in kwargs["prompt"]
        (Path(kwargs["worktree_path"]) / "core.py").write_text("value = 2\n", encoding="utf-8")
        return SimpleNamespace(ok=True, status="completed", text="已修复候选超时", error="")

    def publish(conn, session, guard):
        guard()
        tip = _sha(session["worktree_path"], "HEAD")
        pull["head"]["sha"] = tip
        _git(root, "push", "upstream", f"{tip}:refs/pull/7/head")
        conn.execute("UPDATE wb_conflict_session SET pr_head_sha=? WHERE id=?", (tip, session["id"]))
        conn.commit()
        return tip

    def merge(conn, number, body, *, conflict_guard, conflict_repo):
        conflict_guard()
        merged.append(number)
        return {"merged": True}

    monkeypatch.setattr(conflict_agent, "run_cli_harness", repair)
    monkeypatch.setattr(conflict_agent, "_publish_remote_resolution", publish)
    monkeypatch.setattr(conflict_agent.github_pr, "get_pull", lambda *a, **kw: {"pull": pull})
    monkeypatch.setattr(conflict_agent.github_pr, "merge_pull", merge)
    response = client.post(API + "/batches", json={
        "repo": str(root), "pr_numbers": [7], "merge_mode": "auto",
    })
    assert response.status_code == 202, response.text
    url = f"{API}/sessions/{response.json()['session_id']}"
    jobs.pop()()
    detail = client.get(url).json()
    assert not detail["session"]["last_error"], detail["session"]["last_error"]
    assert len(repairs) == 1
    assert len(selections) == 1
    messages = [msg["content"] for msg in detail["messages"]]
    assert any("第 1/8 次修复" in text and "测试超时" in text for text in messages)
    assert sum("开始验证合并结果" in text for text in messages) == 2
    test, = detail["triage"]["tests"]
    assert test["status"] == "passed" and not test.get("timed_out")
    assert merged == [7]


@pytest.mark.parametrize("mode", ["auto", "manual"])
def test_sequential_merge_resolves_second_pr_against_first(tmp_path_factory, monkeypatch, mode):
    folder = tmp_path_factory.mktemp("sequential")
    client = _client(folder)
    root, worktree, pulls, common = _remote_batch_fixture(client, folder, monkeypatch, numbers=(7, 8))
    filename = "test_labels.py"
    for number, pull in enumerate(pulls, 7):
        _git(worktree, "switch", "-c", f"topic-{number}", common)
        (worktree / filename).write_text(f"def test_label_{number}(): assert {number} > 0\n", encoding="utf-8")
        _git(worktree, "add", filename)
        _git(worktree, "commit", "-m", f"label {number}")
        _git(worktree, "push", "upstream", f"HEAD:refs/pull/{number}/head")
        pull["head"]["sha"] = _sha(worktree, "HEAD")
        pull.update(mergeable=True, mergeable_state="clean")
    jobs, merged, calls, selections = [], [], [], []
    client.app.state.workbench_scheduler.enqueue = lambda **job: jobs.append(job["runner"])
    monkeypatch.setattr(conflict_agent, "_build_env_overrides", lambda *args: {})

    def resolve(**kwargs):
        if kwargs.get("mode") == "readonly":
            selections.append(kwargs["task_id"])
            assert "test_labels.py" in kwargs["prompt"]
            return SimpleNamespace(ok=True, status="completed", text=_selection_reply({
                "scope": "affected_modules",
                "summary": "PR 新增的 test_labels.py 由 test_label_7 覆盖",
                "checks": [{
                    "kind": "pytest", "file": "test_labels.py", "selector": "test_label_7",
                    "reason": "PR 新增的测试用例",
                }],
                "coverage": [{
                    "paths": ["test_labels.py"],
                    "checks": ["pytest::test_labels.py::test_label_7"],
                    "reason": "本轮改动文件",
                }],
                "limitations": [],
            }), error="")
        calls.append(kwargs["task_id"])
        assert merged == [7] and kwargs["timeout"] is None
        assert "保留双方测试" in kwargs["prompt"]
        source = Path(kwargs["worktree_path"]) / filename
        assert "<<<<<<<" in source.read_text(encoding="utf-8")
        source.write_text("def test_label_7(): assert 7 > 0\ndef test_label_8(): assert 8 > 0\n", encoding="utf-8")
        return SimpleNamespace(ok=True, status="completed", text=_selection_reply({
            "scope": "conflict_modules",
            "summary": "冲突合并后完整保留 test_label_7 与 test_label_8",
            "checks": [
                {"kind": "pytest", "file": "test_labels.py", "selector": "test_label_7",
                 "reason": "保留 PR #7 的测试"},
                {"kind": "pytest", "file": "test_labels.py", "selector": "test_label_8",
                 "reason": "保留 PR #8 的测试"},
            ],
            "coverage": [{
                "paths": ["test_labels.py"],
                "checks": [
                    "pytest::test_labels.py::test_label_7",
                    "pytest::test_labels.py::test_label_8",
                ],
                "reason": "冲突文件中的两条用例都需要验证",
            }],
            "limitations": [],
        }), error="")

    def publish(conn, session, guard):
        guard()
        tip = _sha(session["worktree_path"], "HEAD")
        pulls[1]["head"]["sha"] = tip
        _git(root, "push", "upstream", f"{tip}:refs/pull/8/head")
        conn.execute("UPDATE wb_conflict_session SET pr_head_sha=? WHERE id=?", (tip, session["id"]))
        conn.commit()
        return tip

    def merge(conn, number, body, *, conflict_guard, conflict_repo):
        conflict_guard()
        assert body.expected_sha == pulls[number - 7]["head"]["sha"]
        _git(root, "merge", "--no-ff", body.expected_sha, "-m", f"merge {number}")
        _git(root, "push", "upstream", "main")
        merged.append(number)
        return {"merged": True, "sha": _sha(root, "main")}

    monkeypatch.setattr(conflict_agent, "run_cli_harness", resolve)
    monkeypatch.setattr(conflict_agent, "_publish_remote_resolution", publish)
    monkeypatch.setattr(conflict_agent.github_pr, "get_pull", lambda db, number, **kw: {"pull": pulls[number - 7]})
    monkeypatch.setattr(conflict_agent.github_pr, "merge_pull", merge)
    request = {
        "repo": str(root), "pr_numbers": [7, 8], "merge_mode": mode,
        "parallel_prepare": False,
        "instruction": "依次合并 PR 到 main，注意处理冲突，保留双方测试",
        "auto_cleanup_worktree": True, "expected_heads": {str(item["number"]): item["head"]["sha"] for item in pulls},
    }
    stale = client.post(API + "/batches", json={**request, "expected_heads": {"7": common, "8": common}})
    assert stale.status_code == 409 and not jobs
    response = client.post(API + "/batches", json=request)
    assert response.status_code == 202, response.text
    sessions = response.json()["sessions"]
    for index, session in enumerate(sessions):
        url = f"{API}/sessions/{session['id']}"
        base = _sha(root, "main")
        assert len(jobs) == 1
        jobs.pop()()
        detail = client.get(url).json()
        assert not detail["session"]["last_error"], detail["session"]["last_error"]
        assert detail["triage"]["base"] == base
        assert detail["triage"]["tests"][0]["completed_cases"] == index + 1
        if mode == "manual":
            assert detail["session"]["status"] == "awaiting_acceptance" and not jobs
            assert len(merged) == index and Path(detail["session"]["worktree_path"]).is_dir()
            accepted = client.post(url + "/accept", json={})
            assert accepted.status_code == 200, accepted.text
        result = client.get(url).json()["session"]
        assert result["status"] == "merged_cleaned", result.get("cleanup_reason")
        assert not Path(result["worktree_path"]).exists()
        assert _sha(root, result["recovery_ref"]) == _sha(root, result["branch"])
    assert calls == [sessions[1]["id"]] and merged == [7, 8] and not jobs
    assert selections == [sessions[0]["id"]]
    assert result["batch"]["status"] == "completed"
    assert Path(result["integration"]["worktree_path"]).is_dir()


def test_dispatch_discovers_new_prs_without_precreating_worktrees(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("dispatch")
    client = _client(tmp_path)
    root, _worktree, pulls, _sha = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7,),
    )
    queued = []
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: (
        queued.append(kwargs) or {"id": "q"}
    )

    created = client.post(f"{API}/dispatch", json={
        "repo": str(root),
        "pr_numbers": [],
        "watch_new_prs": True,
        "parallel_prepare": True,
    })
    assert created.status_code == 202, created.text
    first = created.json()["sessions"][0]
    assert first["pr_number"] == 7
    assert first["worktree_path"] == ""

    later = copy.deepcopy(pulls[0])
    later["number"] = 8
    later["html_url"] = "https://github.test/pull/8"
    later["head"]["ref"] = "feature/remote-8"
    pulls.append(later)

    listing = client.get(f"{API}/sessions")
    assert listing.status_code == 200, listing.text
    assert {item["pr_number"] for item in listing.json()["sessions"]} == {7, 8}
    snapshot = client.get(f"{API}/dispatch", params={"repo": str(root)})
    assert snapshot.status_code == 200, snapshot.text
    data = snapshot.json()
    assert [item["pr_number"] for item in data["queue"]] == [7, 8]
    assert all(item["worktree_path"] == "" for item in data["queue"])
    assert data["summary"]["waiting"] == 2
    assert data["batches"][0]["watch_new_prs"] == 1
    assert len(queued) == 1
    assert queued[0]["item_id"] == first["id"]
    assert all(item["exclusive_write"] is True for item in queued)


def test_cancel_watch_stops_future_discovery_without_stopping_current_batch(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("cancel-watch")
    client = _client(tmp_path)
    root, _worktree, pulls, _sha = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7,),
    )
    queued = []
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: (
        queued.append(kwargs) or {"id": "q"}
    )
    created = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [7], "watch_new_prs": True,
    })
    assert created.status_code == 202, created.text
    data = created.json()
    batch_id = data["batch"]["id"]
    first_id = data["session_id"]
    later = copy.deepcopy(pulls[0])
    later["number"] = 8
    later["html_url"] = "https://github.test/pull/8"
    later["head"]["ref"] = "feature/remote-8"
    pulls.append(later)

    cancelled = client.delete(f"{API}/batches/{batch_id}/watch")
    assert cancelled.status_code == 200, cancelled.text
    payload = cancelled.json()
    assert payload["batch"]["watch_new_prs"] == 0
    assert payload["batch"]["status"] == "processing"
    assert payload["session_id"] == first_id
    assert len(queued) == 1 and queued[0]["item_id"] == first_id
    detail = client.get(f"{API}/sessions/{first_id}").json()
    assert any(event["title"] == "已取消持续发现" for event in detail["events"])

    listed = client.get(f"{API}/sessions")
    assert listed.status_code == 200, listed.text
    assert 8 not in {
        item["pr_number"] for item in listed.json()["sessions"]
        if item.get("batch", {}).get("id") == batch_id
    }
    duplicate = client.delete(f"{API}/batches/{batch_id}/watch")
    assert duplicate.status_code == 200
    assert duplicate.json()["batch"]["watch_new_prs"] == 0


def test_cancel_watch_completes_idle_watching_batch(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("cancel-idle-watch")
    client = _client(tmp_path)
    root, _worktree, _pulls, _sha = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7,),
    )
    monkeypatch.setattr(
        conflict_agent.github_pr, "list_pulls",
        lambda *args, **kwargs: {"repository": {}, "pulls": []},
    )
    created = client.post(f"{API}/dispatch", json={
        "repo": str(root), "pr_numbers": [], "watch_new_prs": True,
    })
    assert created.status_code == 202, created.text
    batch_id = created.json()["batch"]["id"]
    assert created.json()["batch"]["status"] == "watching"

    terminated = client.post(f"{API}/batches/{batch_id}/terminate")
    assert terminated.status_code == 200, terminated.text
    assert terminated.json()["batch"]["status"] == "terminated"
    resumed = client.post(f"{API}/batches/{batch_id}/resume")
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["batch"]["status"] == "watching"
    assert resumed.json()["session_id"] == ""

    cancelled = client.delete(f"{API}/batches/{batch_id}/watch")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["batch"]["watch_new_prs"] == 0
    assert cancelled.json()["batch"]["status"] == "completed"
    assert cancelled.json()["session_id"] == ""


def test_cancel_watch_during_discovery_does_not_add_later_pr(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("cancel-watch-race")
    client = _client(tmp_path)
    root, _worktree, pulls, _sha = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7,),
    )
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: {"id": "q"}
    created = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [7], "watch_new_prs": True,
    })
    assert created.status_code == 202, created.text
    batch_id = created.json()["batch"]["id"]
    later = copy.deepcopy(pulls[0])
    later["number"] = 8
    later["html_url"] = "https://github.test/pull/8"
    later["head"]["ref"] = "feature/remote-8"

    def discover_while_cancelling(*args, **kwargs):
        with client.app.state.connect() as conn:
            conn.execute(
                "UPDATE wb_conflict_batch SET watch_new_prs=0 WHERE id=?",
                (batch_id,),
            )
            conn.commit()
        return {"repository": {}, "pulls": [later]}

    monkeypatch.setattr(
        conflict_agent.github_pr, "list_pulls", discover_while_cancelling,
    )
    listed = client.get(f"{API}/sessions")
    assert listed.status_code == 200, listed.text
    assert 8 not in {
        item["pr_number"] for item in listed.json()["sessions"]
        if item.get("batch", {}).get("id") == batch_id
    }
    with client.app.state.connect() as conn:
        batch = conn.execute(
            "SELECT watch_new_prs FROM wb_conflict_batch WHERE id=?",
            (batch_id,),
        ).fetchone()
    assert batch["watch_new_prs"] == 0


def test_manual_append_adds_to_same_batch_without_enabling_watch(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("manual-append")
    client = _client(tmp_path)
    root, _worktree, pulls, _sha = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7,),
    )
    queued = []
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: (
        queued.append(kwargs) or {"id": "q"}
    )

    created = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [7], "watch_new_prs": False,
    })
    assert created.status_code == 202, created.text
    batch_id = created.json()["batch"]["id"]
    assert created.json()["batch"]["parallel_prepare"] == 1

    later = copy.deepcopy(pulls[0])
    later["number"] = 8
    later["title"] = "手动追加的 PR"
    later["html_url"] = "https://github.test/pull/8"
    later["head"]["ref"] = "feature/manual-8"
    pulls.append(later)

    appended = client.post(f"{API}/batches/{batch_id}/pulls", json={
        "pr_numbers": [8],
        "expected_heads": {"8": later["head"]["sha"]},
    })
    assert appended.status_code == 202, appended.text
    data = appended.json()
    assert data["batch"]["id"] == batch_id
    assert data["batch"]["watch_new_prs"] == 0
    assert data["batch"]["parallel_prepare"] == 1
    assert len(data["added"]) == 1
    assert {item["pr_number"] for item in data["sessions"]} == {7, 8}
    assert all(item["batch"]["id"] == batch_id for item in data["sessions"])
    assert len(queued) == 1

    duplicate = client.post(f"{API}/batches/{batch_id}/pulls", json={
        "pr_numbers": [8],
    })
    assert duplicate.status_code == 202, duplicate.text
    assert duplicate.json()["added"] == []
    assert len(queued) == 1

    with client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_conflict_batch SET status='completed' WHERE id=?",
            (batch_id,),
        )
        conn.execute(
            "UPDATE wb_conflict_session SET turn_claimed=0,turn_waiting_for='' "
            "WHERE batch_id=?",
            (batch_id,),
        )
        conn.commit()
    latest = copy.deepcopy(later)
    latest["number"] = 9
    latest["title"] = "完成后手动追加的 PR"
    latest["html_url"] = "https://github.test/pull/9"
    latest["head"]["ref"] = "feature/manual-9"
    pulls.append(latest)
    reopened = client.post(f"{API}/batches/{batch_id}/pulls", json={
        "pr_numbers": [9],
    })
    assert reopened.status_code == 202, reopened.text
    assert reopened.json()["batch"]["id"] == batch_id
    assert reopened.json()["batch"]["status"] == "processing"
    assert reopened.json()["batch"]["current_session_id"] == reopened.json()["added"][0]
    assert len(queued) == 2


def test_remove_pr_from_batch_preserves_session_and_blocks_auto_discovery(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("remove-pr")
    client = _client(tmp_path)
    root, _worktree, _pulls, _sha = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7, 8, 9),
    )
    queued = []
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: (
        queued.append(kwargs) or {"id": "q"}
    )
    created = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [7, 8, 9], "watch_new_prs": True,
    })
    assert created.status_code == 202, created.text
    data = created.json()
    batch_id = data["batch"]["id"]
    by_pr = {item["pr_number"]: item["id"] for item in data["sessions"]}
    with client.app.state.connect() as conn:
        prepared = conflict_agent._ensure_remote_worktree(
            conn, conflict_agent._session(conn, by_pr[8]),
        )
    worktree = Path(prepared["worktree_path"])
    with client.app.state.connect() as conn:
        conn.execute(
            """UPDATE wb_conflict_session
               SET status='awaiting_acceptance',turn_claimed=0,
                   repo_lock_oid='',repo_lock_held=0,repo_lock_remote_version=0
               WHERE id=?""",
            (by_pr[8],),
        )
        conn.commit()
    event_count = len(client.get(f"{API}/sessions/{by_pr[8]}").json()["events"])

    removed = client.delete(f"{API}/batches/{batch_id}/pulls/8")
    assert removed.status_code == 200, removed.text
    payload = removed.json()
    assert payload["session_id"] == by_pr[7]
    assert [item["pr_number"] for item in payload["sessions"]] == [7, 9]
    remaining = next(
        item for item in payload["sessions"] if item["pr_number"] == 9
    )
    assert remaining["batch_order"] == 2
    assert payload["removed"] == {
        "session_id": by_pr[8], "pr_number": 8, "already_removed": False,
    }
    detached = client.get(f"{API}/sessions/{by_pr[8]}").json()
    assert detached["session"]["batch_id"] == ""
    assert detached["session"]["batch_order"] == 0
    assert detached["session"]["status"] == "paused"
    assert detached["session"]["archived"] == 1
    assert "batch" not in detached["session"]
    assert worktree.is_dir()
    assert len(detached["events"]) == event_count + 1
    assert detached["events"][-1]["title"] == "已移出批次"

    duplicate = client.delete(f"{API}/batches/{batch_id}/pulls/8")
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["removed"]["already_removed"] is True

    listed = client.get(f"{API}/sessions")
    assert listed.status_code == 200, listed.text
    assert by_pr[8] not in [item["id"] for item in listed.json()["sessions"]]
    archived = client.get(f"{API}/sessions?include_archived=1")
    assert archived.status_code == 200, archived.text
    archived_item = next(
        item for item in archived.json()["sessions"] if item["id"] == by_pr[8]
    )
    assert archived_item["archived"] == 1
    assert archived_item["batch_id"] == ""

    appended = client.post(f"{API}/batches/{batch_id}/pulls", json={
        "pr_numbers": [8],
    })
    assert appended.status_code == 202, appended.text
    assert appended.json()["added"] == [by_pr[8]]
    restored = next(
        item for item in appended.json()["sessions"] if item["pr_number"] == 8
    )
    assert restored["batch_order"] == 2
    assert restored["status"] == "ready"
    assert restored["archived"] == 0
    assert restored["batch"]["id"] == batch_id
    assert len(queued) == 1
    with client.app.state.connect() as conn:
        excluded = conn.execute(
            "SELECT COUNT(*) FROM wb_conflict_batch_removed "
            "WHERE batch_id=? AND pr_number=8",
            (batch_id,),
        ).fetchone()[0]
    assert excluded == 0


def test_legacy_detached_pr_sessions_are_archived_once(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("legacy-detached")
    client = _client(tmp_path)
    root, _worktree, _pulls, _sha = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7, 8),
    )
    queued = []
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: (
        queued.append(kwargs) or {"id": "q"}
    )
    created = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [7, 8], "watch_new_prs": False,
    })
    assert created.status_code == 202, created.text
    batch_id = created.json()["batch"]["id"]
    by_pr = {item["pr_number"]: item["id"] for item in created.json()["sessions"]}
    with client.app.state.connect() as conn:
        conn.execute(
            """UPDATE wb_conflict_session
               SET status='awaiting_acceptance',turn_claimed=0,
                   repo_lock_oid='',repo_lock_held=0,repo_lock_remote_version=0
               WHERE id=?""",
            (by_pr[8],),
        )
        conn.commit()
    removed = client.delete(f"{API}/batches/{batch_id}/pulls/8")
    assert removed.status_code == 200, removed.text
    with client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_conflict_session SET archived=0,archived_at='' WHERE id=?",
            (by_pr[8],),
        )
        conn.execute(
            "UPDATE wb_conflict_agent_config SET detached_prs_archived=0 WHERE id=1",
        )
        conn.commit()

    listed = client.get(f"{API}/sessions")
    assert listed.status_code == 200, listed.text
    assert by_pr[8] not in [item["id"] for item in listed.json()["sessions"]]
    with client.app.state.connect() as conn:
        row = conn.execute(
            "SELECT archived FROM wb_conflict_session WHERE id=?", (by_pr[8],),
        ).fetchone()
        flag = conn.execute(
            "SELECT detached_prs_archived FROM wb_conflict_agent_config WHERE id=1",
        ).fetchone()[0]
    assert row["archived"] == 1
    assert flag == 1

    restored = client.post(f"{API}/sessions/{by_pr[8]}/restore", json={})
    assert restored.status_code == 200, restored.text
    listed_again = client.get(f"{API}/sessions")
    assert listed_again.status_code == 200, listed_again.text
    assert by_pr[8] in [item["id"] for item in listed_again.json()["sessions"]]


def test_remove_current_pr_requires_idle_then_advances_batch(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("remove-current")
    client = _client(tmp_path)
    root, _worktree, _pulls, _sha = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7, 8),
    )
    queued = []
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: (
        queued.append(kwargs) or {"id": "q"}
    )
    created = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [7, 8],
    })
    assert created.status_code == 202, created.text
    data = created.json()
    batch_id = data["batch"]["id"]
    by_pr = {item["pr_number"]: item["id"] for item in data["sessions"]}

    active = client.delete(f"{API}/batches/{batch_id}/pulls/7")
    assert active.status_code == 409
    assert "正在执行" in active.json()["detail"]

    with conflict_agent._ACTIVE_LOCK:
        conflict_agent._ACTIVE_RUNS.pop(by_pr[7], None)
    with client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_conflict_session SET status='failed',turn_claimed=0 "
            "WHERE id=?",
            (by_pr[7],),
        )
        conn.execute(
            "UPDATE wb_conflict_batch SET status='failed' WHERE id=?",
            (batch_id,),
        )
        conn.commit()

    removed = client.delete(f"{API}/batches/{batch_id}/pulls/7")
    assert removed.status_code == 200, removed.text
    payload = removed.json()
    assert [item["pr_number"] for item in payload["sessions"]] == [8]
    assert payload["session_id"] == by_pr[8]
    assert payload["batch"]["status"] == "processing"
    assert payload["batch"]["current_session_id"] == by_pr[8]
    assert len(queued) == 2 and queued[-1]["item_id"] == by_pr[8]
    detached = client.get(f"{API}/sessions/{by_pr[7]}").json()["session"]
    assert detached["batch_id"] == ""
    assert detached["status"] == "failed"
    with conflict_agent._ACTIVE_LOCK:
        conflict_agent._ACTIVE_RUNS.pop(by_pr[8], None)


def test_accept_merges_through_unique_integration_worktree(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("integration-merge")
    client = _client(tmp_path)
    root, _worktree, _pulls, sha = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7,),
    )
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: {"id": "q"}
    created = client.post(f"{API}/dispatch", json={
        "repo": str(root), "pr_numbers": [7],
        "watch_new_prs": True, "parallel_prepare": True,
    })
    assert created.status_code == 202, created.text
    session = created.json()["sessions"][0]
    with conflict_agent._ACTIVE_LOCK:
        conflict_agent._ACTIVE_RUNS.pop(session["id"], None)
    with client.app.state.connect() as conn:
        prepared = conflict_agent._ensure_remote_worktree(conn, session)
        base = _sha(root, "main")
        tree = _sha(root, f"{sha}^{{tree}}")
        conflict_agent.triage.save(conn, prepared["id"], {
            "status": "passed", "base": base, "head": sha, "tree": tree,
            "planned": 1, "tests": [{"file": "test.py", "status": "passed", "failures": []}],
            "conflicts": [], "summary": "通过",
        })
        conn.execute(
            "UPDATE wb_conflict_session SET status='awaiting_acceptance' WHERE id=?",
            (prepared["id"],),
        )
        conn.execute(
            "UPDATE wb_conflict_batch SET status='waiting_acceptance' WHERE id=?",
            (prepared["batch_id"],),
        )
        conn.commit()

    merged = []

    def fake_merge(conn, number, body, *, conflict_guard, conflict_repo):
        conflict_guard()
        _git(root, "merge", "--no-ff", sha, "-m", f"merge PR #{number}")
        merged_sha = _sha(root, "main")
        _git(root, "push", "upstream", "main")
        merged.append((number, merged_sha))
        return {
            "merged": True,
            "sha": merged_sha,
            "worktree_cleanup": {"deleted": False},
            "pull": {"html_url": f"https://github.test/pull/{number}"},
        }

    monkeypatch.setattr(conflict_agent.github_pr, "merge_pull", fake_merge)
    accepted = client.post(
        f"{API}/sessions/{prepared['id']}/accept", json={"method": "merge"},
    )
    assert accepted.status_code == 200, accepted.text
    result = accepted.json()["merge"]
    integration = result["integration"]
    assert integration["recorded"] is True and integration["sync_ok"] is True
    assert integration["last_pr_number"] == 7
    integration_path = Path(integration["binding"]["worktree_path"])
    assert integration_path.is_dir()
    assert integration_path != Path(prepared["worktree_path"])
    assert not Path(prepared["worktree_path"]).exists()
    assert _sha(integration_path, "HEAD") == merged[0][1]
    assert _sha(root, f"refs/heads/{prepared['branch']}")

    with client.app.state.connect() as conn:
        again = conflict_agent.pr_integration.ensure_worktree(
            conn, root, "main", remote="upstream",
        )
    assert again["worktree_path"] == str(integration_path)
    assert again["head_sha"] == merged[0][1]


def test_abandoned_managed_pr_cleanup_is_recoverable(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("managed-cleanup")
    client = _client(tmp_path)
    root, _worktree, _pulls, _pr_sha = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7,),
    )
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: {"id": "q"}
    created = client.post(f"{API}/dispatch", json={
        "repo": str(root), "pr_numbers": [7],
        "watch_new_prs": True, "parallel_prepare": True,
    })
    assert created.status_code == 202, created.text
    session = created.json()["sessions"][0]
    with conflict_agent._ACTIVE_LOCK:
        conflict_agent._ACTIVE_RUNS.pop(session["id"], None)
    with client.app.state.connect() as conn:
        prepared = conflict_agent._ensure_remote_worktree(
            conn, conflict_agent._session(conn, session["id"]),
        )
        conn.execute(
            "UPDATE wb_conflict_session SET status='awaiting_acceptance' WHERE id=?",
            (prepared["id"],),
        )
        conn.execute(
            "UPDATE wb_conflict_batch SET status='waiting_acceptance' WHERE id=?",
            (prepared["batch_id"],),
        )
        conn.commit()

    skipped = client.post(
        f"{API}/batches/{prepared['batch_id']}/skip",
    )
    assert skipped.status_code == 200, skipped.text
    with client.app.state.connect() as conn:
        current = conflict_agent._session(conn, prepared["id"])
        assert current["status"] == "skipped"
        assert current["worktree_deleted"] == 1
        assert current["cleanup_state"] == "deleted"
        assert current["recovery_ref"].startswith("refs/flowpilot/recover/conflict/")
        assert conn.execute(
            "SELECT COUNT(*) FROM wb_conflict_message WHERE session_id=?",
            (prepared["id"],),
        ).fetchone()[0] > 0
    assert not Path(prepared["worktree_path"]).exists()
    assert _sha(root, f"refs/heads/{prepared['branch']}")


def test_auto_batch_serializes_turns_and_revalidates_on_updated_main(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("serial-auto")
    client = _client(tmp_path)
    root, worktree, pulls, _sha7 = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7, 8),
    )
    (worktree / "remote-feature-8.txt").write_text("remote feature 8\n", encoding="utf-8")
    _git(worktree, "add", "remote-feature-8.txt")
    _git(worktree, "commit", "-m", "remote feature 8")
    sha8 = _sha(worktree, "HEAD")
    _git(root, "push", "upstream", f"{sha8}:refs/pull/8/head")
    pulls[1]["head"]["sha"] = sha8
    for pull in pulls:
        pull.update(mergeable=True, mergeable_state="clean")

    jobs, merged, verified, verified_bases = [], [], [], []
    client.app.state.workbench_scheduler.enqueue = (
        lambda **kwargs: jobs.append(kwargs) or {"id": "q"}
    )
    monkeypatch.setattr(
        conflict_agent.github_pr, "get_pull",
        lambda db, number, **kwargs: {"pull": pulls[number - 7]},
    )
    monkeypatch.setattr(
        conflict_agent, "run_cli_harness",
        lambda **kwargs: pytest.fail("无冲突不应调用 Agent"),
    )

    def passed(session, report, **kwargs):
        verified.append(session["pr_number"])
        verified_bases.append(report.get("base"))
        tree = conflict_agent.triage._git(session["worktree_path"], "write-tree").strip()
        report.update(
            status="passed", tree=tree, summary="通过",
            tests=[{"file": "test.py", "status": "passed", "failures": []}],
        )
        kwargs["event"]("验证完成", report["summary"])
        return tree

    def publish_remote_resolution(conn, session, guard):
        guard()
        tip = conflict_agent._check_workspace(session, allow_untracked=True)
        pulls[session["pr_number"] - 7]["head"]["sha"] = tip
        conn.execute(
            "UPDATE wb_conflict_session SET pr_head_sha=?,updated=? WHERE id=?",
            (tip, conflict_agent._now(), session["id"]),
        )
        conn.commit()
        return tip

    def fake_merge(conn, number, body, *, conflict_guard, conflict_repo):
        conflict_guard()
        assert body.expected_sha == pulls[number - 7]["head"]["sha"]
        _git(root, "merge", "--no-ff", body.expected_sha, "-m", f"merge PR #{number}")
        merged_sha = _sha(root, "main")
        _git(root, "push", "upstream", "main")
        merged.append((number, merged_sha))
        return {
            "merged": True,
            "sha": merged_sha,
            "worktree_cleanup": {"deleted": False},
            "pull": {"html_url": f"https://github.test/pull/{number}"},
        }

    monkeypatch.setattr(conflict_agent.triage, "verify", passed)
    monkeypatch.setattr(
        conflict_agent, "_publish_remote_resolution", publish_remote_resolution,
    )
    monkeypatch.setattr(conflict_agent.github_pr, "merge_pull", fake_merge)

    created = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [7, 8],
        "merge_mode": "auto", "parallel_prepare": True,
    })
    assert created.status_code == 202, created.text
    data = created.json()
    by_pr = {item["pr_number"]: item["id"] for item in data["sessions"]}
    assert len(jobs) == 1 and jobs[0]["item_id"] == by_pr[7]
    with client.app.state.connect() as conn:
        later = conflict_agent._session(conn, by_pr[8])
        batch = conflict_agent._session(conn, by_pr[7])["batch"]
    assert later["status"] == "ready"
    assert later["waiting_reason"] == "等待 PR #7 合并"
    assert batch["current_session_id"] == by_pr[7]
    assert merged == [] and verified == []

    jobs.pop(0)["runner"]()
    assert [number for number, _sha_value in merged] == [7]
    assert verified == [7]
    assert len(jobs) == 1 and jobs[0]["item_id"] == by_pr[8]
    with client.app.state.connect() as conn:
        later = conflict_agent._session(conn, by_pr[8])
        batch = conflict_agent._session(conn, by_pr[7])["batch"]
    assert later["status"] == "queued"
    assert batch["current_session_id"] == by_pr[8]
    snapshot = client.get(f"{API}/dispatch", params={"repo": str(root)}).json()
    assert snapshot["summary"]["merged"] == 1
    assert snapshot["summary"]["waiting"] == 1
    assert snapshot["integrations"][0]["head_sha"] == _sha(root, "main")
    assert all(item["integration"]["branch"] == "flowpilot/integration-main"
               for item in snapshot["sessions"])

    jobs.pop(0)["runner"]()
    assert [number for number, _sha_value in merged] == [7, 8]
    assert verified == [7, 8]
    assert verified_bases[1] == merged[0][1]
    with client.app.state.connect() as conn:
        batch = conflict_agent._session(conn, by_pr[7])["batch"]
    assert batch["status"] == "completed"


def test_cross_batch_same_repo_waits_for_previous_pr_merge(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("cross-batch-serial")
    client = _client(tmp_path)
    root, worktree, pulls, _sha7 = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7, 8),
    )
    (worktree / "remote-feature-8.txt").write_text("remote feature 8\n", encoding="utf-8")
    _git(worktree, "add", "remote-feature-8.txt")
    _git(worktree, "commit", "-m", "remote feature 8")
    sha8 = _sha(worktree, "HEAD")
    _git(root, "push", "upstream", f"{sha8}:refs/pull/8/head")
    pulls[1]["head"]["sha"] = sha8
    for pull in pulls:
        pull.update(mergeable=True, mergeable_state="clean")
    initial_main = _sha(root, "main")

    jobs, merged, verified_bases = [], [], []
    client.app.state.workbench_scheduler.enqueue = (
        lambda **kwargs: jobs.append(kwargs) or {"id": "q"}
    )
    monkeypatch.setattr(
        conflict_agent.github_pr, "get_pull",
        lambda db, number, **kwargs: {"pull": pulls[number - 7]},
    )
    monkeypatch.setattr(conflict_agent, "run_cli_harness", lambda **kwargs: None)

    def passed(session, report, **kwargs):
        verified_bases.append((session["pr_number"], report.get("base")))
        tree = conflict_agent.triage._git(session["worktree_path"], "write-tree").strip()
        report.update(
            status="passed", tree=tree, summary="通过",
            tests=[{"file": "test.py", "status": "passed", "failures": []}],
        )
        return tree

    def publish(conn, session, guard):
        guard()
        tip = conflict_agent._check_workspace(session, allow_untracked=True)
        pulls[session["pr_number"] - 7]["head"]["sha"] = tip
        conn.execute(
            "UPDATE wb_conflict_session SET pr_head_sha=? WHERE id=?",
            (tip, session["id"]),
        )
        conn.commit()
        return tip

    def merge(conn, number, body, *, conflict_guard, conflict_repo):
        conflict_guard()
        _git(root, "merge", "--no-ff", body.expected_sha, "-m", f"merge PR #{number}")
        merged_sha = _sha(root, "main")
        _git(root, "push", "upstream", "main")
        merged.append((number, merged_sha))
        return {"merged": True, "sha": merged_sha, "worktree_cleanup": {"deleted": False}}

    monkeypatch.setattr(conflict_agent.triage, "verify", passed)
    monkeypatch.setattr(conflict_agent, "_publish_remote_resolution", publish)
    monkeypatch.setattr(conflict_agent.github_pr, "merge_pull", merge)

    first = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [7], "merge_mode": "auto",
        "parallel_prepare": True,
    })
    assert first.status_code == 202, first.text
    second = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [8], "merge_mode": "auto",
        "parallel_prepare": True,
    })
    assert second.status_code == 202, second.text
    second_id = second.json()["session_id"]
    second_batch_id = second.json()["batch"]["id"]
    assert len(jobs) == 1 and jobs[0]["item_id"] == first.json()["session_id"]

    waiting = client.get(f"{API}/sessions/{second_id}").json()["session"]
    assert waiting["status"] == "queued"
    assert waiting["waiting_reason"] == "等待 PR #7 合并"
    assert waiting["batch"]["status"] == "queued"

    jobs.pop(0)["runner"]()
    assert [number for number, _sha_value in merged] == [7]
    assert len(jobs) == 1 and jobs[0]["item_id"] == second_id
    queued = client.get(f"{API}/sessions/{second_id}").json()["session"]
    assert queued["batch"]["status"] == "processing"
    assert queued["waiting_reason"] == ""

    jobs.pop(0)["runner"]()
    assert [number for number, _sha_value in merged] == [7, 8]
    assert verified_bases == [(7, initial_main), (8, merged[0][1])]
    final = client.get(f"{API}/sessions/{second_id}").json()["session"]
    assert final["batch"]["id"] == second_batch_id
    assert final["batch"]["status"] == "completed"


def _unrepairable_verify(session, report, **kwargs):
    report.update(
        status="manual",
        summary="无关联自动化测试，需人工确认",
        tests=[{
            "file": "test_missing.py", "status": "skipped",
            "reason": "无关联测试",
        }],
    )
    raise RuntimeError(report["summary"])


def test_skip_failed_current_pr_releases_turn_and_wakes_next_in_batch(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("skip-wakes-next")
    client = _client(tmp_path)
    root, _worktree, pulls, _sha = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7, 8),
    )
    for pull in pulls:
        pull.update(mergeable=True, mergeable_state="clean")
    jobs = []
    client.app.state.workbench_scheduler.enqueue = (
        lambda **kwargs: jobs.append(kwargs) or {"id": "q"}
    )
    monkeypatch.setattr(
        conflict_agent.github_pr, "get_pull",
        lambda db, number, **kwargs: {"pull": pulls[number - 7]},
    )
    monkeypatch.setattr(conflict_agent, "run_cli_harness", lambda **kwargs: None)
    monkeypatch.setattr(conflict_agent.triage, "verify", _unrepairable_verify)

    created = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [7, 8],
        "merge_mode": "auto", "parallel_prepare": True,
    })
    assert created.status_code == 202, created.text
    data = created.json()
    batch_id = data["batch"]["id"]
    by_pr = {item["pr_number"]: item["id"] for item in data["sessions"]}
    assert len(jobs) == 1 and jobs[0]["item_id"] == by_pr[7]

    jobs.pop(0)["runner"]()
    with client.app.state.connect() as conn:
        first = conflict_agent._session(conn, by_pr[7])
        second = conflict_agent._session(conn, by_pr[8])
    assert first["status"] == "failed" and first["turn_claimed"] == 1
    assert second["waiting_reason"] == "等待 PR #7 合并"
    assert not jobs

    skipped = client.post(f"{API}/batches/{batch_id}/skip")
    assert skipped.status_code == 200, skipped.text
    with client.app.state.connect() as conn:
        first = conflict_agent._session(conn, by_pr[7])
        second = conflict_agent._session(conn, by_pr[8])
    assert first["status"] == "skipped" and first["turn_claimed"] == 0
    assert len(jobs) == 1 and jobs[0]["item_id"] == by_pr[8]
    assert second["status"] == "queued" and second["turn_claimed"] == 1
    assert second["waiting_reason"] == ""


def test_terminate_failed_batch_releases_turn_for_other_batch(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("terminate-wakes-other")
    client = _client(tmp_path)
    root, _worktree, pulls, _sha = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7, 8),
    )
    for pull in pulls:
        pull.update(mergeable=True, mergeable_state="clean")
    jobs = []
    client.app.state.workbench_scheduler.enqueue = (
        lambda **kwargs: jobs.append(kwargs) or {"id": "q"}
    )
    monkeypatch.setattr(
        conflict_agent.github_pr, "get_pull",
        lambda db, number, **kwargs: {"pull": pulls[number - 7]},
    )
    monkeypatch.setattr(conflict_agent, "run_cli_harness", lambda **kwargs: None)
    monkeypatch.setattr(conflict_agent.triage, "verify", _unrepairable_verify)

    first = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [7], "merge_mode": "auto",
    })
    assert first.status_code == 202, first.text
    first_batch = first.json()["batch"]["id"]
    first_id = first.json()["session_id"]
    jobs.pop(0)["runner"]()
    with client.app.state.connect() as conn:
        failed = conflict_agent._session(conn, first_id)
    assert failed["status"] == "failed" and failed["turn_claimed"] == 1

    second = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [8], "merge_mode": "auto",
        "parallel_prepare": True,
    })
    assert second.status_code == 202, second.text
    second_id = second.json()["session_id"]
    with client.app.state.connect() as conn:
        waiting = conflict_agent._session(conn, second_id)
    assert waiting["status"] == "queued" and waiting["waiting_reason"] == "等待 PR #7 合并"
    assert waiting["turn_claimed"] == 0 and not jobs

    terminated = client.post(f"{API}/batches/{first_batch}/terminate")
    assert terminated.status_code == 200, terminated.text
    with client.app.state.connect() as conn:
        old = conflict_agent._session(conn, first_id)
        woken = conflict_agent._session(conn, second_id)
    assert old["status"] == "cancelled" and old["turn_claimed"] == 0
    assert len(jobs) == 1 and jobs[0]["item_id"] == second_id
    assert woken["status"] == "queued" and woken["turn_claimed"] == 1
    assert woken["waiting_reason"] == ""


def test_cancel_running_session_releases_turn_when_runner_stops(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("cancel-releases-turn")
    client = _client(tmp_path)
    root, _worktree, pulls, _sha = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7, 8),
    )
    for pull in pulls:
        pull.update(mergeable=True, mergeable_state="clean")
    jobs = []
    client.app.state.workbench_scheduler.enqueue = (
        lambda **kwargs: jobs.append(kwargs) or {"id": "q"}
    )
    monkeypatch.setattr(
        conflict_agent.github_pr, "get_pull",
        lambda db, number, **kwargs: {"pull": pulls[number - 7]},
    )
    monkeypatch.setattr(conflict_agent, "run_cli_harness", lambda **kwargs: None)

    first = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [7], "merge_mode": "auto",
    })
    assert first.status_code == 202, first.text
    first_id = first.json()["session_id"]
    second = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [8], "merge_mode": "auto",
    })
    assert second.status_code == 202, second.text
    second_id = second.json()["session_id"]
    with client.app.state.connect() as conn:
        waiting = conflict_agent._session(conn, second_id)
    assert waiting["waiting_reason"] == "等待 PR #7 合并"
    assert len(jobs) == 1 and jobs[0]["item_id"] == first_id

    cancelled = client.post(f"{API}/sessions/{first_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    with client.app.state.connect() as conn:
        still_owner = conflict_agent._session(conn, first_id)
    assert still_owner["status"] == "cancelled" and still_owner["turn_claimed"] == 1

    jobs.pop(0)["runner"]()
    with client.app.state.connect() as conn:
        old = conflict_agent._session(conn, first_id)
        woken = conflict_agent._session(conn, second_id)
    assert old["turn_claimed"] == 0
    assert len(jobs) == 1 and jobs[0]["item_id"] == second_id
    assert woken["turn_claimed"] == 1 and woken["waiting_reason"] == ""


def test_refreshing_existing_pr_archives_and_cleans_old_worktree(
    tmp_path_factory, monkeypatch,
):
    tmp_path = tmp_path_factory.mktemp("refresh-existing")
    client = _client(tmp_path)
    root, worktree, pulls, old_sha = _remote_batch_fixture(
        client, tmp_path, monkeypatch, numbers=(7,),
    )
    client.app.state.workbench_scheduler.enqueue = lambda **kwargs: {"id": "q"}

    created = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [7],
    })
    assert created.status_code == 202, created.text
    session = created.json()["sessions"][0]
    with conflict_agent._ACTIVE_LOCK:
        conflict_agent._ACTIVE_RUNS.pop(session["id"], None)
    with client.app.state.connect() as conn:
        prepared = conflict_agent._ensure_remote_worktree(
            conn, conflict_agent._session(conn, session["id"]),
        )
        conn.execute(
            "UPDATE wb_conflict_session SET status='awaiting_acceptance' WHERE id=?",
            (prepared["id"],),
        )
        conn.commit()
    old_path = Path(prepared["worktree_path"])
    old_branch = prepared["branch"]

    terminated = client.post(f"{API}/batches/{prepared['batch_id']}/terminate")
    assert terminated.status_code == 200, terminated.text
    snapshot = client.get(f"{API}/dispatch", params={"repo": str(root)}).json()
    assert snapshot["summary"]["abandoned"] == 1
    (worktree / "remote-feature-v2.txt").write_text("remote feature v2\n", encoding="utf-8")
    _git(worktree, "add", "remote-feature-v2.txt")
    _git(worktree, "commit", "-m", "remote feature v2")
    new_sha = _sha(worktree, "HEAD")
    _git(root, "push", "upstream", f"{new_sha}:refs/pull/7/head")
    pulls[0]["head"]["sha"] = new_sha

    refreshed = client.post(f"{API}/batches", json={
        "repo": str(root), "pr_numbers": [7],
    })
    assert refreshed.status_code == 202, refreshed.text
    item = refreshed.json()["sessions"][0]
    assert item["id"] == session["id"]
    assert item["pr_head_sha"] == new_sha
    assert item["worktree_path"] == ""
    assert item["recovery_ref"].endswith(f"before-refresh-{old_sha[:12]}")
    assert not old_path.exists()
    assert _sha(root, f"refs/heads/{old_branch}") == old_sha
    assert _sha(root, item["recovery_ref"]) == old_sha
