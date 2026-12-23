"""Exercise the conflict HTTP workflow with local Git and an isolated test database."""
from pathlib import Path
from types import SimpleNamespace

import pytest

import conflict_agent
import conflict_test_triage as triage
from test_conflict_resolution import _client, _git, _repo, _requirement, requirement_lock_remote


def _write(root, name, content):
    (root / name).write_text(content, encoding="utf-8")


@pytest.mark.parametrize("case", [
    "related", "unrelated", "new", "unknown", "baseline_timeout",
])
def test_automatic_mode_compares_main_and_classifies_failures(tmp_path, monkeypatch, case):
    base, head, tree = "b" * 40, "h" * 40, "t" * 40
    selected_names = {"test_core.py", "test_extra.py"}
    failing_name = "test_core.py" if case == "related" else "test_extra.py"
    select_optional = []

    def plan(*args):
        select_optional.append(args[-1])
        return (
            {"core.py"}, {"test_core.py", "test_extra.py"}, selected_names,
            {"test_core.py"}, selected_names, {},
            {"test_core.py": "名称匹配", "test_extra.py": "内容引用"},
        )

    def paths(*args):
        return set()

    def git(path, *args):
        return {
            ("rev-parse", "HEAD"): head,
            ("write-tree",): tree,
            ("show", f"{base}:{triage.conflict_checks.CONFIG}"): "{}",
        }[args]

    failed = dict(
        status="failed", reason="检查命令退出码非零",
        output="FAILED test_case - AssertionError: boom\n1 failed\n",
        timed_out=False, completed_cases=0, elapsed_seconds=1,
    )
    baseline = failed
    if case == "new":
        baseline = failed | {
            "output": "FAILED test_case - AssertionError: old\n1 failed\n",
        }
    elif case == "unknown":
        baseline = dict(
            status="blocked", reason="pytest 未收集到测试用例",
            output="no tests ran", timed_out=False,
            completed_cases=0, elapsed_seconds=1,
        )
    elif case == "baseline_timeout":
        baseline = dict(
            status="blocked", reason="超时", output="partial",
            timed_out=True, completed_cases=1, elapsed_seconds=2,
        )

    calls = []

    def execute(root, current_tree, jobs, **options):
        calls.append((current_tree, options["automatic"],
                      [entry["file"] for entry, _ in jobs]))
        results = {}
        if current_tree == tree:
            for entry, _ in jobs:
                result = failed if entry["file"] == failing_name else dict(
                    status="passed", reason="通过", output="1 passed",
                    timed_out=False, completed_cases=1, elapsed_seconds=1,
                )
                entry.update({key: result[key] for key in
                              ("status", "reason", "timed_out", "completed_cases",
                               "elapsed_seconds")})
                results[entry["file"]] = result
        else:
            assert len(jobs) == 1
            comparison, _ = jobs[0]
            comparison.update({key: baseline[key] for key in
                               ("status", "reason", "timed_out", "completed_cases",
                                "elapsed_seconds")})
            results[comparison["file"]] = baseline
        return results

    monkeypatch.setattr(triage, "_paths", paths)
    monkeypatch.setattr(triage, "_git", git)
    monkeypatch.setattr(triage, "plan", plan)
    monkeypatch.setattr(triage.git_tree, "_operation_blocker", lambda path: "")
    monkeypatch.setattr(triage.git_tree, "_is_ancestor", lambda *args: True)
    monkeypatch.setattr(
        triage.git_tree, "_run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0),
    )
    monkeypatch.setattr(triage.conflict_checks, "execute", execute)
    report = {"base": base, "head": head, "conflicts": ["core.py"], "tests": []}

    def verify():
        return triage.verify(
            {"worktree_path": str(tmp_path)}, report, select_optional=True,
            automatic=True, event=lambda *_: None, on_process=None,
            cancelled=lambda: False,
        )

    if case in ("related", "unrelated"):
        assert verify() == tree
        assert report["status"] == "passed"
        assert select_optional == [True]
        target = next(test for test in report["tests"] if test["file"] == failing_name)
        assert target["status"] == "deferred"
        assert [failure["kind"] for failure in target["failures"]] == [case]
        assert f"1 项既有{'相关' if case == 'related' else '无关'}失败" in report["summary"]
    else:
        with pytest.raises(RuntimeError, match="未通过"):
            verify()
        if case == "baseline_timeout":
            assert report["status"] == "manual"
        else:
            assert report["status"] == "failed"
        target = next(test for test in report["tests"] if test["file"] == failing_name)
        if case == "new":
            assert target["status"] == "failed"
            assert target["failures"][0]["kind"] == "new"
        else:
            assert target["status"] == "blocked"
            assert target.get("timed_out", False) is (case == "baseline_timeout")
    assert calls[0] == (tree, True, ["test_core.py", "test_extra.py"])
    assert calls[1] == (base, False, [failing_name])
    assert report["planned"] == 2
    assert len(report["tests"]) == 2


@pytest.mark.parametrize("case", ["mixed", "empty", "failed"])
def test_unmapped_conflicts_use_area_suites(tmp_path, monkeypatch, case):
    root, worktree = _repo(tmp_path)
    files = ["backend/service.py"]
    (root / "backend").mkdir()
    if case == "mixed":
        (root / "frontend").mkdir()
        files.append("frontend/theme.css")
        _write(root, "package.json", '{"scripts":{"test":"node --test"}}')
        _write(root, "frontend/other.test.mjs", "throw Error('unrelated file')\n")
        # Exercise the Windows npm entry point without relying on a global npm install.
        script = tmp_path / "node_modules/npm/bin/npm-cli.js"
        script.parent.mkdir(parents=True)
        script.write_text("require('node:test')('npm test', () => require('node:assert').equal(process.argv[2], 'test'))",
                          encoding="utf-8")
        which = triage.shutil.which
        monkeypatch.setattr(triage.shutil, "which", lambda name, **kw: (
            str(tmp_path / "npm.cmd") if name == "npm" else which(name, **kw)
        ))
    if case != "empty":
        _write(root, "test_other.py", """from pathlib import Path
def test_value():
    assert '4' not in Path('backend/service.py').read_text(encoding='utf-8')
""")
    for name in files:
        _write(root, name, "value = 0\n")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "fixtures")
    _git(worktree, "merge", "--ff-only", "main")
    for name in files:
        _write(root, name, "value = 1\n")
        _write(worktree, name, "value = 2\n")
    _git(root, "commit", "-am", "base")
    _git(worktree, "commit", "-am", "feature")
    session = {"worktree_path": str(worktree)}
    report = triage.prepare(session)
    assert report["conflicts"] == files
    for name in files:
        _write(worktree, name, f"value = {4 if case == 'failed' else 3}\n")
    _git(worktree, "add", "--", *files)

    def verify():
        triage.verify(session, report, select_optional=True, event=lambda *_: None,
                      on_process=None, cancelled=lambda: False)

    if case == "failed":
        with pytest.raises(RuntimeError, match="提交前测试未通过"):
            verify()
        assert report["tests"][0]["failures"][0]["kind"] == "new"
    else:
        verify()
    if case == "empty":
        assert report["status"] == "manual"
        assert report["summary"] == "无关联自动化测试，需人工确认"
    elif case == "mixed":
        assert report["status"] == "passed"
        assert [t["status"] for t in report["tests"]] == ["passed", "passed"]
    assert [t["file"] for t in report["tests"]] == (["npm test", "pytest"] if case == "mixed" else ["pytest"])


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
        assert "禁止暂存" in kwargs["prompt"]
        return SimpleNamespace(ok=True, text="合并已解决", error="", status="completed")

    if failure == "unrelated":
        def unresolved(**kwargs):
            return SimpleNamespace(ok=True, text="未实际处理冲突", error="", status="completed")

        monkeypatch.setattr(conflict_agent, "run_cli_harness", unresolved)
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
            return SimpleNamespace(ok=True, text="已修复 core", error="", status="completed")

        monkeypatch.setattr(conflict_agent, "run_cli_harness", repair)
        assert client.post(f"{url}/run", json={}).status_code == 202
        retried = client.get(url).json()
        assert retried["session"]["status"] == "awaiting_acceptance", retried
        assert retried["triage"]["status"] == "passed"
