"""Exercise the conflict HTTP workflow with local Git and an isolated test database."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import conflict_agent
import conflict_test_triage as triage
from test_conflict_resolution import _git, _repo


def _write(root, name, content):
    (root / name).write_text(content, encoding="utf-8")


def test_prepare_handles_deep_pr_paths_with_repo_longpaths_disabled(tmp_path):
    root, worktree = _repo(tmp_path)
    relative = Path("feature") / ("nested-" * 15) / ("more-" * 21) / "changes.py"
    (root / relative).parent.mkdir(parents=True)
    _write(root, relative, "value = 322\n")
    _git(root, "-c", "core.longpaths=true", "add", "--", relative.as_posix())
    _git(root, "-c", "core.longpaths=true", "commit", "-m", "long path")
    _git(root, "config", "core.longpaths", "false")

    report = triage.prepare({"worktree_path": str(worktree)})

    assert len(str(worktree / relative)) > 260
    assert not report["conflicts"]
    assert (worktree / relative).read_text() == "value = 322\n"
    assert triage._git(root, "config", "--local", "core.longpaths").strip() == "false"


def _case_verify_environment(
        tmp_path, monkeypatch, *, groups, results, report=None, commands=None, original=None):
    base, head, tree = "b" * 40, "h" * 40, "t" * 40
    commands = commands or []
    calls = []

    def git(path, *args):
        return {
            ("rev-parse", "HEAD"): head,
            ("write-tree",): tree,
        }[args]

    def execute(root, current_tree, jobs, **options):
        calls.extend(item["argv"] for _entry, item in jobs)
        return {
            entry["file"]: dict(results[entry["file"]])
            for entry, _item in jobs
        }

    planned = {
        "changed": set(),
        "original": set(original or ()),
        "candidate": {group["file"] for group in groups},
        "required": {group["file"] for group in groups if group.get("required")},
        "selected": {group["file"] for group in groups},
        "suites": {},
        "reasons": {
            group["file"]: group["selection_reason"] for group in groups
        },
        "files": groups,
        "required_cases": [
            case["id"]
            for group in groups for case in group["cases"]
            if case.get("required")
        ] + [item["id"] for item in commands],
        "commands": commands,
        "scope": "affected_modules",
        "summary": "按 Agent 清单执行",
        "limitations": [],
        "coverage": [],
        "preserved": [],
        "skip": False,
    }
    monkeypatch.setattr(triage, "_paths", lambda *args: set())
    monkeypatch.setattr(triage, "_git", git)
    monkeypatch.setattr(
        triage.selection, "build_plan", lambda *args, **kwargs: planned,
    )
    monkeypatch.setattr(triage.git_tree, "_operation_blocker", lambda path: "")
    monkeypatch.setattr(triage.git_tree, "_is_ancestor", lambda *args: True)
    monkeypatch.setattr(
        triage.git_tree, "_run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0),
    )
    monkeypatch.setattr(triage.conflict_checks, "execute", execute)
    current = {
        "base": base, "head": head, "conflicts": [], "tests": [],
        **(report or {}),
    }

    def verify(**options):
        return triage.verify(
            {"worktree_path": str(tmp_path)}, current, select_optional=True,
            event=lambda *_: None, on_process=None, cancelled=lambda: False,
            **options,
        )

    return current, calls, verify, tree


def test_case_triage_runs_windows_npm_command_through_node(tmp_path, monkeypatch):
    node_root = tmp_path / "nodejs"
    script = node_root / "node_modules/npm/bin/npm-cli.js"
    script.parent.mkdir(parents=True)
    script.write_text("", encoding="utf-8")
    node = node_root / "node.exe"
    node.write_bytes(b"")
    npm = tmp_path / "shims/npm.cmd"
    npm.parent.mkdir(parents=True)
    npm.write_text("", encoding="utf-8")
    (npm.parent / "npm").write_text("", encoding="utf-8")
    which = triage.shutil.which
    monkeypatch.setattr(triage.shutil, "which", lambda name, **kw: (
        str(npm.parent / "npm") if name == "npm" else
        str(npm) if name in {"npm.cmd", "npm.bat", "npm.ps1"} else
        str(node) if name == "node" else which(name, **kw)
    ))
    command = {
        "id": "command::npm run build",
        "kind": "command",
        "argv": ["npm", "run", "build"],
        "purpose": "build",
        "label": "构建协作流资源",
        "reason": "缺少对应测试",
        "limitation": "未覆盖运行时行为",
    }
    report, calls, verify, tree = _case_verify_environment(
        tmp_path,
        monkeypatch,
        groups=[],
        commands=[command],
        results={"build · 构建协作流资源": {
            "status": "passed",
            "reason": "构建命令成功退出。",
            "output": "",
            "timed_out": False,
            "completed_cases": 1,
            "elapsed_seconds": 1,
            "passed_cases": [],
        }},
    )
    assert verify() == tree
    assert calls == [["node", str(script), "run", "build"]]
    assert report["tests"][0]["command"] == ["npm", "run", "build"]


def _case_group(file, kind, cases):
    return {
        "file": file,
        "kind": kind,
        "required": True,
        "selection_reason": "精准选测",
        "cases": cases,
    }


def _case(case_id, selector, name, *, whole_file=False):
    return {
        "id": case_id,
        "name": name,
        "selector": selector,
        "whole_file": whole_file,
        "required": True,
        "reason": "内容引用",
        "status": "pending",
    }


def test_case_triage_runs_exact_pytest_nodeids_and_requires_each_case(tmp_path, monkeypatch):
    first = "backend/test_core.py::test_value"
    second = "backend/test_core.py::test_other"
    group = _case_group("backend/test_core.py", "pytest", [
        _case(first, first, "test_value"),
        _case(second, second, "test_other"),
    ])
    report, calls, verify, tree = _case_verify_environment(
        tmp_path,
        monkeypatch,
        groups=[group],
        results={"backend/test_core.py": {
            "status": "passed", "reason": "通过", "output": "",
            "timed_out": False, "completed_cases": 2, "elapsed_seconds": 1,
            "passed_cases": [first, second],
        }},
    )
    assert verify() == tree
    assert first in calls[0] and second in calls[0]
    assert "./backend/test_core.py" not in calls[0]
    assert [case["status"] for case in report["tests"][0]["cases"]] == [
        "passed", "passed",
    ]

    report, _calls, verify, _tree = _case_verify_environment(
        tmp_path,
        monkeypatch,
        groups=[group],
        results={"backend/test_core.py": {
            "status": "passed", "reason": "通过", "output": "",
            "timed_out": False, "completed_cases": 2, "elapsed_seconds": 1,
            "passed_cases": [first],
        }},
    )
    with pytest.raises(RuntimeError, match="未通过"):
        verify()
    assert [case["status"] for case in report["tests"][0]["cases"]] == [
        "passed", "blocked",
    ]

    report, _calls, verify, _tree = _case_verify_environment(
        tmp_path,
        monkeypatch,
        groups=[group],
        results={"backend/test_core.py": {
            "status": "passed", "reason": "通过",
            "output": "backend/test_core.py::test_other SKIPPED\n",
            "timed_out": False, "completed_cases": 2, "elapsed_seconds": 1,
            "passed_cases": [first, second],
        }},
    )
    with pytest.raises(RuntimeError, match="未通过"):
        verify()
    assert report["tests"][0]["status"] == "blocked"
    assert {case["status"] for case in report["tests"][0]["cases"]} == {"blocked"}


def test_fixed_gate_failure_returns_raw_evidence_without_baseline(tmp_path, monkeypatch):
    case_id = "backend/test_core.py::test_value"
    group = _case_group("backend/test_core.py", "pytest", [
        _case(case_id, case_id, "test_value"),
    ])
    report, _calls, verify, _tree = _case_verify_environment(
        tmp_path,
        monkeypatch,
        groups=[group],
        results={"backend/test_core.py": {
            "status": "failed", "reason": "断言失败", "output": "AssertionError: boom\n",
            "timed_out": False, "completed_cases": 1, "elapsed_seconds": 1,
            "passed_cases": [],
        }},
    )
    trees = []

    def execute(root, tree, jobs, **options):
        trees.append(tree)
        assert tree != "b" * 40
        entry, _item = jobs[0]
        entry.update(
            status="failed", exit_code=1,
            output="FAILED backend/test_core.py::test_value - AssertionError: boom\n1 failed\n",
        )
        result = {
            "status": "failed", "reason": "断言失败",
            "output": "FAILED backend/test_core.py::test_value - AssertionError: boom\n1 failed\n",
            "timed_out": False, "completed_cases": 1, "elapsed_seconds": 1,
            "passed_cases": [],
        }
        return {entry["file"]: result}

    monkeypatch.setattr(triage.conflict_checks, "execute", execute)
    with pytest.raises(RuntimeError, match="未通过"):
        verify(fixed_gate=True, compare_baseline=False)

    assert trees == ["t" * 40]
    assert report["tests"][0]["baseline"] == "not_run"
    assert report["tests"][0]["failures"][0]["kind"] == "new"
    assert "AssertionError: boom" in report["tests"][0]["failures"][0]["detail"]


def test_fixed_gate_abnormal_exit_preserves_checkpoint_without_repair(tmp_path, monkeypatch):
    case_id = "backend/test_core.py::test_value"
    group = _case_group("backend/test_core.py", "pytest", [
        _case(case_id, case_id, "test_value"),
    ])
    reason = "pytest 进程异常终止，退出码 -1。已保留 1 个已通过用例，自动续跑后仍异常终止。"
    report, _calls, verify, _tree = _case_verify_environment(
        tmp_path,
        monkeypatch,
        groups=[group],
        results={"backend/test_core.py": {
            "status": "blocked", "abnormal_exit": True, "exit_code": -1,
            "timed_out": False, "completed_cases": 1,
            "passed_cases": [case_id], "elapsed_seconds": 2,
            "reason": reason, "output": "",
        }},
    )

    with pytest.raises(RuntimeError, match="未通过"):
        verify(fixed_gate=True, compare_baseline=False)

    entry = report["tests"][0]
    assert entry["status"] == "blocked"
    assert entry["abnormal_exit"] is True
    assert entry["blocked_kind"] == "terminated"
    assert entry["baseline"] == "not_run"
    assert entry["exit_code"] == -1
    assert entry["passed_cases"] == [case_id]
    assert "pytest 进程异常终止，退出码 -1" in entry["reason"]
    assert report["status"] == "manual"
    assert "进程异常终止" in report["summary"]
    assert conflict_agent._repairable(report) is False
    with pytest.raises(RuntimeError):
        conflict_agent._require_auto_tests(report)


def test_fixed_gate_mixed_assertion_failure_and_abnormal_exit_stays_repairable(
        tmp_path, monkeypatch):
    case_id = "backend/test_core.py::test_value"
    other_id = "backend/test_core.py::test_other"
    group = _case_group("backend/test_core.py", "pytest", [
        _case(case_id, case_id, "test_value"),
        _case(other_id, other_id, "test_other"),
    ])
    report, _calls, verify, _tree = _case_verify_environment(
        tmp_path,
        monkeypatch,
        groups=[group],
        results={"backend/test_core.py": {
            "status": "failed", "abnormal_exit": True, "exit_code": -1,
            "timed_out": False, "completed_cases": 2,
            "passed_cases": [other_id],
            "elapsed_seconds": 2, "reason": "检查命令退出码非零。",
            "output": (
                "FAILED backend/test_core.py::test_value - AssertionError: boom\n"
                "1 failed in 0.12s\n"
                "backend/test_core.py::test_other PASSED [ 50%]\n"
            ),
            "failures": [{
                "id": "failure-1", "case": case_id, "kind": "new",
                "detail": "AssertionError: boom",
            }],
        }},
    )

    with pytest.raises(RuntimeError, match="未通过"):
        verify(fixed_gate=True, compare_baseline=False)

    entry = report["tests"][0]
    assert entry["status"] == "failed"
    assert entry["abnormal_exit"] is True
    assert entry["baseline"] == "not_run"
    assert entry["failures"][0]["case"] == case_id
    assert conflict_agent._repairable(report) is True


def test_baseline_comparison_mixed_failure_and_abnormal_exit_marks_not_run(
        tmp_path, monkeypatch):
    case_id = "backend/test_core.py::test_value"
    other_id = "backend/test_core.py::test_other"
    group = _case_group("backend/test_core.py", "pytest", [
        _case(case_id, case_id, "test_value"),
        _case(other_id, other_id, "test_other"),
    ])
    report, _calls, verify, _tree = _case_verify_environment(
        tmp_path,
        monkeypatch,
        groups=[group],
        original={"backend/test_core.py"},
        results={"backend/test_core.py": {
            "status": "failed", "abnormal_exit": True, "exit_code": -1,
            "timed_out": False, "completed_cases": 2, "passed_cases": [other_id],
            "elapsed_seconds": 2, "reason": "检查命令退出码非零。",
            "output": (
                "FAILED backend/test_core.py::test_value - AssertionError: boom\n"
                "1 failed in 0.12s\n"
            ),
            "failures": [{
                "id": "failure-1", "case": case_id, "kind": "new",
                "detail": "AssertionError: boom",
            }],
        }},
    )

    with pytest.raises(RuntimeError, match="未通过"):
        verify(fixed_gate=False, compare_baseline=True)

    entry = report["tests"][0]
    assert entry["status"] == "failed"
    assert entry["abnormal_exit"] is True
    assert entry["baseline"] == "not_run"
    assert entry["failures"][0]["case"] == case_id


def test_interrupted_verification_records_resumable_checkpoint_and_baseline(
        tmp_path, monkeypatch):
    case_id = "backend/test_core.py::test_value"
    group = _case_group("backend/test_core.py", "pytest", [
        _case(case_id, case_id, "test_value"),
    ])
    report, _calls, verify, tree = _case_verify_environment(
        tmp_path, monkeypatch, groups=[group],
        results={"backend/test_core.py": {}},
    )
    reason = "验证因服务关闭中断，已保存断点，重启后可继续。"

    def interrupt(root, current_tree, jobs, **options):
        entry = jobs[0][0]
        entry.update(
            status="blocked", interrupted=True, passed_cases=[case_id],
            checkpoint_tree=current_tree, checkpoint_fingerprint="fp",
        )
        raise triage.conflict_checks.VerificationInterrupted(reason)

    monkeypatch.setattr(triage.conflict_checks, "execute", interrupt)
    with pytest.raises(triage.conflict_checks.VerificationInterrupted, match="已保存断点"):
        verify(fixed_gate=True, compare_baseline=False)

    entry = report["tests"][0]
    assert entry["status"] == "blocked"
    assert entry["interrupted"] is True
    assert entry["blocked_kind"] == "interrupted"
    assert entry["baseline"] == "not_run"
    assert entry["checkpoint_tree"] == tree
    assert entry["passed_cases"] == [case_id]
    assert report["status"] == "manual"
    assert reason in report["summary"]
    assert conflict_agent._repairable(report) is False


def test_triage_reuses_same_tree_passed_cases_as_resume(tmp_path, monkeypatch):
    base, head, tree = "b" * 40, "h" * 40, "t" * 40
    case_id = "backend/test_core.py::test_value"
    group = _case_group("backend/test_core.py", "pytest", [
        _case(case_id, case_id, "test_value"),
    ])
    planned = {
        "changed": set(), "original": set(), "candidate": {"backend/test_core.py"},
        "required": {"backend/test_core.py"}, "selected": {"backend/test_core.py"},
        "suites": {}, "reasons": {"backend/test_core.py": "精准选测"},
        "files": [group], "required_cases": [case_id], "commands": [],
        "scope": "affected_modules", "summary": "精准选测", "limitations": [],
        "coverage": [], "preserved": [], "skip": False,
    }
    seen = {}
    command = ["python", "-m", "pytest", "-v", "-r", "fE", "--color=no", case_id]

    def execute(root, current_tree, jobs, **options):
        seen.update(options)
        return {
            entry["file"]: {
                "status": "passed", "reason": "通过", "output": "",
                "timed_out": False, "abnormal_exit": False,
                "completed_cases": 1, "passed_cases": [case_id],
                "elapsed_seconds": 1, "exit_code": 0,
            }
            for entry, _item in jobs
        }

    monkeypatch.setattr(triage, "_paths", lambda *args: set())
    monkeypatch.setattr(
        triage,
        "_git",
        lambda path, *args: {
            ("rev-parse", "HEAD"): head,
            ("write-tree",): tree,
        }[args],
    )
    monkeypatch.setattr(triage.selection, "build_plan", lambda *args, **kwargs: planned)
    monkeypatch.setattr(triage.git_tree, "_operation_blocker", lambda path: "")
    monkeypatch.setattr(triage.git_tree, "_is_ancestor", lambda *args: True)
    monkeypatch.setattr(
        triage.git_tree, "_run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0),
    )
    monkeypatch.setattr(triage.conflict_checks, "execute", execute)
    report = {
        "base": base, "head": head, "tree": tree, "conflicts": [],
        "tests": [{
            "file": "backend/test_core.py", "status": "blocked",
            "abnormal_exit": True, "command": command,
            "checkpoint_tree": tree, "passed_cases": [case_id],
        }],
    }

    triage.verify(
        {"worktree_path": str(tmp_path)}, report, select_optional=True,
        automatic=True, fixed_gate=False, compare_baseline=False,
        event=lambda *_: None, on_process=None, cancelled=lambda: False,
    )

    resumed = seen["resume"]["backend/test_core.py"]
    assert resumed["passed_cases"] == [case_id]
    assert resumed["checkpoint_tree"] == tree

    report["tests"] = [{
        "file": "backend/test_core.py", "status": "passed",
        "command": command, "checkpoint_tree": tree, "passed_cases": [case_id],
    }]
    seen.clear()
    triage.verify(
        {"worktree_path": str(tmp_path)}, report, select_optional=True,
        automatic=True, fixed_gate=False, compare_baseline=False,
        event=lambda *_: None, on_process=None, cancelled=lambda: False,
    )
    assert "resume" not in seen


def test_case_triage_runs_node_name_pattern_instead_of_whole_file(tmp_path, monkeypatch):
    group = _case_group("frontend/core.test.mjs", "node", [
        _case("frontend/core.test.mjs::alpha", "alpha", "alpha"),
        _case("frontend/core.test.mjs::beta", "beta", "beta"),
    ])
    _report, calls, verify, tree = _case_verify_environment(
        tmp_path,
        monkeypatch,
        groups=[group],
        results={"frontend/core.test.mjs": {
            "status": "passed", "reason": "通过", "output": "",
            "timed_out": False, "completed_cases": 2, "elapsed_seconds": 1,
            "passed_cases": ["alpha", "beta"],
        }},
    )
    assert verify() == tree
    assert "--test-name-pattern=^(?:alpha|beta)$" in calls[0]
    assert "./frontend/core.test.mjs" in calls[0]
    assert calls[0].count("./frontend/core.test.mjs") == 1


def test_case_triage_keeps_previous_required_case_when_agent_renames_it(tmp_path, monkeypatch):
    removed = "backend/test_core.py::test_removed"
    kept = "backend/test_core.py::test_kept"
    group = _case_group("backend/test_core.py", "pytest", [
        _case(kept, kept, "test_kept"),
    ])
    report, _calls, verify, _tree = _case_verify_environment(
        tmp_path,
        monkeypatch,
        groups=[group],
        results={"backend/test_core.py": {
            "status": "passed", "reason": "通过", "output": "",
            "timed_out": False, "completed_cases": 1, "elapsed_seconds": 1,
            "passed_cases": [kept],
        }},
        report={"required_case_ids": [removed]},
    )
    with pytest.raises(RuntimeError, match="未通过"):
        verify()
    assert set(report["required_case_ids"]) == {removed, kept}
    missing = next(
        case for test in report["tests"] for case in test["cases"]
        if case["id"] == removed
    )
    assert missing["status"] == "blocked"
    assert missing["runnable"] is False


def test_case_triage_adds_agent_supplied_case_to_required_checklist(tmp_path, monkeypatch):
    existing = "backend/test_core.py::test_existing"
    added = "backend/test_core.py::test_added"
    group = _case_group("backend/test_core.py", "pytest", [
        _case(existing, existing, "test_existing"),
        _case(added, added, "test_added"),
    ])
    report, _calls, verify, tree = _case_verify_environment(
        tmp_path,
        monkeypatch,
        groups=[group],
        results={"backend/test_core.py": {
            "status": "passed", "reason": "通过", "output": "",
            "timed_out": False, "completed_cases": 2, "elapsed_seconds": 1,
            "passed_cases": [existing, added],
        }},
        report={"required_case_ids": [existing]},
    )
    assert verify() == tree
    assert report["required_case_ids"] == [added, existing]
    assert report["planned_cases"] == 2
    assert {case["id"] for case in report["tests"][0]["cases"]} == {existing, added}


def test_conflict_prompt_lets_agent_verify_before_fixed_delivery_gate(tmp_path):
    report = {
        "base": "b" * 40,
        "conflicts": [],
        "tests": [{
            "file": "backend/test_core.py", "status": "failed",
            "cases": [{
                "id": "backend/test_core.py::test_value",
                "name": "test_value", "status": "failed",
                "required": True, "reason": "内容引用",
            }],
        }],
    }
    prompt = conflict_agent._build_conflict_prompt(
        {
            "worktree_path": str(tmp_path),
            "pr_number": 1,
            "base_branch": "main",
        },
        "",
        report,
        can_delegate=True,
    )
    assert "结束本轮前自行运行与改动直接相关的验证" in prompt
    assert "调用 request_delivery 请求 FlowPilot 运行固定门禁" in prompt
    assert "只在收到交付请求后" in prompt
    assert "delegate_task" in prompt and "wait_tasks" in prompt
    assert "只有存在多个互不依赖" in prompt
    assert "禁止自行运行任何测试" not in prompt
    assert "选测清单" not in prompt


def test_conflict_prompt_ignores_legacy_selection_errors(tmp_path):
    report = {
        "base": "b" * 40,
        "conflicts": ["backend/core.py"],
        "tests": [],
        "selection_error": "选测清单未覆盖规则要求的改动或冲突路径：backend/helper.py",
    }
    prompt = conflict_agent._build_conflict_prompt(
        {
            "worktree_path": str(tmp_path),
            "pr_number": 1,
            "base_branch": "main",
        },
        "",
        report,
    )
    assert "backend/core.py" in prompt
    assert "选测清单" not in prompt
    assert "选测" not in prompt
    assert "自行为" in prompt or "自行运行" in prompt


@pytest.mark.parametrize("case", [
    "related", "unrelated", "new", "unknown", "candidate_timeout",
    "baseline_timeout", "both_timeout", "environment",
])
def test_automatic_mode_compares_main_and_classifies_failures(tmp_path, monkeypatch, case):
    base, head, tree = "b" * 40, "h" * 40, "t" * 40
    selected_names = {"test_core.py", "test_extra.py"}
    configured = ["{}"]
    failing_name = "test_core.py" if case == "related" else "test_extra.py"
    select_optional = []

    def plan(*args):
        select_optional.append(args[-1])
        return (
            {"core.py"},
            {"test_core.py", "test_extra.py", triage.conflict_checks.CONFIG},
            selected_names,
            {"test_core.py"}, selected_names, {},
            {"test_core.py": "名称匹配", "test_extra.py": "内容引用"},
        )

    def build_plan_with_cases(path, tree, base, conflicts, select_optional, report):
        planned = plan(path, tree, base, head, conflicts, select_optional)
        changed, original, candidate, required, selected, suites, reasons = planned
        files = [
            {
                "file": name,
                "kind": "pytest",
                "required": True,
                "selection_reason": reasons[name],
                "cases": [{
                    "id": name,
                    "name": "整文件",
                    "selector": "",
                    "whole_file": True,
                    "required": True,
                    "reason": reasons[name],
                    "status": "pending",
                }],
            }
            for name in sorted(selected)
        ]
        return {
            "changed": changed,
            "original": original,
            "candidate": candidate,
            "required": required,
            "selected": selected,
            "suites": suites,
            "reasons": reasons,
            "files": files,
            "required_cases": [name for name in sorted(selected)],
            "commands": [],
            "scope": "affected_modules",
            "summary": "",
            "limitations": [],
            "coverage": [],
            "preserved": [],
            "skip": False,
        }

    def paths(*args):
        return set()

    def git(path, *args):
        return {
            ("rev-parse", "HEAD"): head,
            ("write-tree",): tree,
            ("show", f"{base}:{triage.conflict_checks.CONFIG}"): configured[0],
        }[args]

    failed = dict(
        status="failed", reason="检查命令退出码非零",
        output="FAILED test_case - AssertionError: boom\n1 failed\n",
        timed_out=False, completed_cases=0, elapsed_seconds=1,
    )
    baseline = failed
    if case == "candidate_timeout":
        failed = dict(
            status="blocked", reason="检查超时，已终止整个进程树。",
            output="partial test output", timed_out=True, completed_cases=1,
            elapsed_seconds=2,
        )
        baseline = dict(
            status="passed", reason="通过", output="1 passed",
            timed_out=False, completed_cases=1, elapsed_seconds=1,
        )
    elif case == "new":
        baseline = failed | {
            "output": "FAILED test_case - AssertionError: old\n1 failed\n",
        }
    elif case == "unknown":
        baseline = dict(
            status="blocked", reason="pytest 未收集到测试用例",
            output="no tests ran", timed_out=False,
            completed_cases=0, elapsed_seconds=1,
        )
    elif case in ("baseline_timeout", "both_timeout"):
        baseline = dict(
            status="blocked", reason="超时", output="partial",
            timed_out=True, completed_cases=1, elapsed_seconds=2,
        )
        if case == "both_timeout":
            failed = dict(baseline)
    elif case == "environment":
        failed = dict(
            status="blocked", reason="测试依赖或运行程序缺失。",
            output="ModuleNotFoundError: No module named 'missing_dep'",
            timed_out=False, completed_cases=0, elapsed_seconds=1,
        )
        baseline = failed

    calls = []

    def execute(root, current_tree, jobs, **options):
        calls.append((current_tree, options["automatic"],
                      [entry["file"] for entry, _ in jobs], options["concurrency"]))
        if len(calls) == 1:
            configured[0] = '{"concurrency":6}'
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
    monkeypatch.setattr(triage.selection, "build_plan", build_plan_with_cases)
    monkeypatch.setattr(triage.git_tree, "_operation_blocker", lambda path: "")
    monkeypatch.setattr(triage.git_tree, "_is_ancestor", lambda *args: True)
    monkeypatch.setattr(
        triage.git_tree, "_run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0),
    )
    monkeypatch.setattr(triage.conflict_checks, "execute", execute)
    report = {"base": base, "head": head, "conflicts": ["core.py"], "tests": []}

    def verify(**options):
        return triage.verify(
            {"worktree_path": str(tmp_path)}, report, select_optional=True,
            automatic=True, event=lambda *_: None, on_process=None,
            cancelled=lambda: False, **options,
        )

    if case in ("related", "unrelated"):
        assert verify() == tree
        assert report["status"] == "passed"
        assert report["test_concurrency_limit"] == 4
        assert all(call[-1] == 4 for call in calls)
        assert select_optional == [True]
        target = next(test for test in report["tests"] if test["file"] == failing_name)
        assert target["status"] == "deferred"
        assert [failure["kind"] for failure in target["failures"]] == [case]
        assert f"1 项既有{'相关' if case == 'related' else '无关'}失败" in report["summary"]
    else:
        with pytest.raises(RuntimeError, match="未通过"):
            verify()
        assert report["test_concurrency_limit"] == 4
        assert all(call[-1] == 4 for call in calls)
        if case in ("baseline_timeout", "both_timeout"):
            assert report["status"] == "manual"
        else:
            assert report["status"] == "failed"
        target = next(test for test in report["tests"] if test["file"] == failing_name)
        if case in ("new", "candidate_timeout"):
            assert target["status"] == "failed"
            assert target["failures"][0]["kind"] == "new"
        elif case == "environment":
            assert target["status"] == "blocked"
            assert target["blocked_kind"] == "environment"
            assert "验证环境受阻" in report["summary"]
            assert len(calls) == 1
            assert triage.accept_reviewed_baseline(report) is False
            with pytest.raises(RuntimeError):
                conflict_agent._require_auto_tests(report)
        else:
            assert target["status"] == "blocked"
            assert target.get("timed_out", False) is (case in ("baseline_timeout", "both_timeout"))
    assert calls[0] == (tree, True, ["test_core.py", "test_extra.py"], 4)
    if case != "environment":
        assert calls[1] == (base, False, [failing_name], 4)
    assert report["planned"] == 2
    assert len(report["tests"]) == 2
    calls.clear()
    if case in ("related", "unrelated"):
        assert verify() == tree
    else:
        with pytest.raises(RuntimeError, match="未通过"):
            verify()
    assert report["test_concurrency_limit"] == 6
    assert calls and all(call[-1] == 6 for call in calls)
    if case in ("related", "unrelated"):
        calls.clear()
        with pytest.raises(RuntimeError, match="未通过"):
            verify(prefer_repair=True, repair_attempts=0)
        assert report["status"] == "failed"
        assert conflict_agent._repairable(report) is True
        assert verify(prefer_repair=True, repair_attempts=1) == tree
        assert report["status"] == "passed"
        assert report.get("agent_reviewed_failures") is True
        failing = next(
            test for test in report["tests"] if test["file"] == failing_name
        )
        assert failing["status"] == "deferred"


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
    triage._git(worktree, "add", "--", *files)

    if case == "empty":
        manifest = {
            "scope": "conflict_modules",
            "summary": "仓库没有对应自动化测试，使用标准静态编译检查并标记局限",
            "checks": [{
                "kind": "command",
                "argv": ["python", "-m", "compileall", "-q", "backend"],
                "purpose": "static",
                "label": "static",
                "reason": "没有对应自动化测试",
                "limitation": "静态编译检查不能覆盖运行时行为",
            }],
            "coverage": [{
                "paths": files,
                "checks": ["command::python -m compileall -q backend"],
                "reason": "后端冲突文件缺少对应自动化测试",
            }],
            "limitations": ["静态编译检查不能覆盖运行时行为"],
        }
    elif case == "mixed":
        manifest = {
            "scope": "full",
            "summary": "前后端跨模块冲突且影响范围不清，执行 pytest 与 npm test 全量套件",
            "checks": [
                {"kind": "suite", "runner": "pytest", "reason": "后端冲突需运行 pytest 套件"},
                {"kind": "suite", "runner": "npm test", "reason": "前端冲突需运行 npm test 套件"},
            ],
            "coverage": [{
                "paths": files,
                "checks": ["suite::pytest", "suite::npm test"],
                "reason": "跨前后端冲突，需要两端全套测试",
            }],
            "limitations": [],
        }
    else:
        manifest = {
            "scope": "full",
            "summary": "后端冲突影响范围不明，由现有 pytest 套件覆盖",
            "checks": [{
                "kind": "suite", "runner": "pytest",
                "reason": "后端冲突需运行 pytest 套件",
            }],
            "coverage": [{
                "paths": files,
                "checks": ["suite::pytest"],
                "reason": "后端冲突文件由 pytest 覆盖",
            }],
            "limitations": [],
        }
    report["agent_selection"] = triage.selection._normalize_manifest(manifest)

    def verify(**options):
        triage.verify(session, report, select_optional=True, event=lambda *_: None,
                      on_process=None, cancelled=lambda: False, **options)

    if case == "empty":
        verify()
        assert report["status"] == "passed"
        assert report["selection_source"] == "agent"
        assert report["selection_scope"] == "conflict_modules"
        assert [t["file"] for t in report["tests"]] == ["static · static"]
        assert report["tests"][0]["case_mode"] == "command"
        assert report["tests"][0]["limitation"]
    else:
        if case == "failed":
            with pytest.raises(RuntimeError, match="提交前测试未通过"):
                verify()
            assert report["tests"][0]["failures"][0]["kind"] == "new"
        else:
            verify()
            assert report["status"] == "passed"
            assert [t["status"] for t in report["tests"]] == ["passed", "passed"]
        assert [t["file"] for t in report["tests"]] == (
            ["npm test", "pytest"] if case == "mixed" else ["pytest"]
        )


@pytest.mark.parametrize("asked", [False, True])
def test_missing_selection_retries_without_running_full_suites(tmp_path, monkeypatch, asked):
    def git(path, *args):
        return {
            ("rev-parse", "HEAD"): "h" * 40,
            ("write-tree",): "t" * 40,
        }[args]

    monkeypatch.setattr(triage, "_paths", lambda *args: set())
    monkeypatch.setattr(triage, "_git", git)
    monkeypatch.setattr(triage.git_tree, "_operation_blocker", lambda *args: "")
    monkeypatch.setattr(triage.git_tree, "_is_ancestor", lambda *args: True)
    monkeypatch.setattr(
        triage.git_tree, "_run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0),
    )
    monkeypatch.setattr(
        triage.conflict_checks, "execute",
        lambda *args, **kwargs: pytest.fail("选测失败不应运行任何测试"),
    )
    monkeypatch.setattr(
        triage.selection, "collect_facts",
        lambda *args: {
            "changed": {"backend/core.py"},
            "diff_stat": "",
            "original": set(),
            "candidate": {"backend/core.py", "backend/test_core.py"},
            "conflicts": set(),
            "source_changed": {"backend/core.py"},
            "source_conflicts": set(),
            "tests_changed": set(),
            "required_paths": {"backend/core.py"},
            "minimum_scope": "affected_modules",
            "modules": set(),
            "test_files": {"backend/test_core.py"},
            "has_python": True,
            "has_python_source": True,
            "package_test": "node --test",
            "package_build": False,
            "instructions": "",
        },
    )
    report = {
        "base": "b" * 40, "head": "h" * 40,
        "conflicts": ["backend/core.py"], "tests": [],
    }
    if asked:
        report["selection_asked"] = True
    calls = []

    def selection_agent(problem, tree):
        calls.append(problem)
        return "没有有效清单"

    events = []
    with pytest.raises(RuntimeError, match="选测"):
        triage.verify(
            {"worktree_path": str(tmp_path)}, report, select_optional=True,
            event=lambda title, detail: events.append((title, detail)),
            on_process=None, cancelled=lambda: False,
            selection_agent=selection_agent,
        )
    assert len(calls) == 2
    assert report["status"] == "failed"
    assert report["selection_source"] == "selection_failed"
    assert "选测清单" in report["selection_error"]
    assert any("选测失败" in title for title, _detail in events)


@pytest.mark.parametrize("failure", [
    "invalid", "Codex CLI 执行超时 (240s)", "HTTP 502", "resume", "stale", "persistent", "partial", "logic",
    "weakened_smoke",
])
def test_invalid_selection_retry_drops_rejected_checks_and_runs_valid_manifest(
    tmp_path, monkeypatch, failure,
):
    candidate = "t" * 40

    def git(path, *args):
        return {
            ("rev-parse", "HEAD"): "h" * 40,
            ("write-tree",): candidate,
        }[args]

    monkeypatch.setattr(triage, "_paths", lambda *args: set())
    monkeypatch.setattr(triage, "_git", git)
    monkeypatch.setattr(triage.git_tree, "_operation_blocker", lambda *args: "")
    monkeypatch.setattr(triage.git_tree, "_is_ancestor", lambda *args: True)
    monkeypatch.setattr(
        triage.git_tree, "_run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0),
    )
    monkeypatch.setattr(
        triage.selection, "collect_facts",
        lambda *args: {
            "changed": {"backend/core.py"},
            "diff_stat": "",
            "original": set(),
            "candidate": {"backend/core.py", "backend/other.py", "backend/test_core.py"},
            "conflicts": set(),
            "source_changed": {"backend/core.py"},
            "source_conflicts": set(),
            "tests_changed": set(),
            "required_paths": {"backend/core.py", "backend/other.py"} if failure == "partial" else {"backend/core.py"},
            "minimum_scope": "affected_modules",
            "modules": set(),
            "test_files": {"backend/test_core.py"},
            "has_python": True,
            "has_python_source": True,
            "package_test": None,
            "package_build": False,
            "instructions": "`python -m pytest -q`",
        },
    )
    monkeypatch.setattr(
        triage.selection, "_tree_source",
        lambda *args: "def test_ok():\n    pass\n",
    )
    executed = []

    def execute(root, tree, jobs, **options):
        results = {}
        for entry, item in jobs:
            executed.extend(item["argv"])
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

    monkeypatch.setattr(triage.conflict_checks, "execute", execute)

    def reply(selector):
        return (
            triage.selection.SELECTION_START + "\n" + json.dumps({
                "scope": "affected_modules",
                "summary": "core.py 改动由该用例覆盖",
                "checks": [{
                    "kind": "pytest", "file": "backend/test_core.py",
                    "selector": selector, "reason": "直接依赖 core.py",
                }],
                "coverage": [{
                    "paths": ["backend/core.py"],
                    "checks": [f"pytest::backend/test_core.py::{selector}"],
                    "reason": "test_core 直接依赖 core.py",
                }],
                "limitations": [],
            }, ensure_ascii=False) + "\n" + triage.selection.SELECTION_END
        )

    calls = []
    replies = [reply("test_missing"), reply("test_ok")]

    def selection_agent(problem, tree):
        calls.append(problem)
        if failure == "weakened_smoke":
            assert "只读复核冒烟修复" in problem
            if len(calls) == 1:
                return reply("test_missing")
            assert "用例不存在" in problem
            return reply("test_ok").replace('"scope":', '"logic_issue":"修复删除了保存断言", "scope":')
        if failure == "logic":
            if len(calls) == 1:
                return reply("test_ok").replace('"scope":', '"logic_issue":"主线调用方读取 id，PR 只返回 key", "scope":')
            assert "复核修复" in problem
            return reply("test_ok")
        if failure == "partial":
            if len(calls) == 1:
                return reply("test_ok")
            assert report["missing_coverage"] == ["backend/other.py"]
            assert not executed
            return reply("test_ok").replace("backend/core.py", "backend/other.py")
        if failure == "persistent":
            report["selection_error"] = "HTTP 502"
            return None
        if len(calls) == 1 and failure not in ("invalid", "stale"):
            report["selection_error"] = failure
            replies.pop(0)
            return None
        return replies.pop(0)

    report = {"base": "b" * 40, "head": "h" * 40, "conflicts": [], "tests": [], "selection_asked": True}
    session = {"worktree_path": str(tmp_path)}
    if failure == "weakened_smoke":
        report["failed_browser_tree"] = "a" * 40
        triage.selection.capture_selection(report, reply("test_ok"))
        with pytest.raises(RuntimeError, match="删除了保存断言"):
            triage.verify(session, report, select_optional=True, event=lambda *_: None,
                          on_process=None, cancelled=lambda: False, selection_agent=selection_agent)
        assert len(calls) == 2 and report["tests"][0]["status"] == "passed"
        with pytest.raises(RuntimeError, match="删除了保存断言"):
            conflict_agent._require_auto_tests(report)
        return
    if failure == "logic":
        with pytest.raises(RuntimeError, match="合并逻辑不兼容"):
            triage.verify(session, report, select_optional=True, event=lambda *_: None,
                          on_process=None, cancelled=lambda: False, selection_agent=selection_agent)
        assert report["tests"][0]["status"] == "passed" and conflict_agent._repairable(report)
        assert "只返回 key" in conflict_agent._repair_issue_list(report)[0]
        assert not triage.accept_reviewed_baseline(report)
        with pytest.raises(RuntimeError, match="合并逻辑不兼容"):
            conflict_agent._require_auto_tests(report)
        candidate = "f" * 40
        executed.clear()
    if failure in ("resume", "stale"):
        report.update(tree=("t" if failure == "resume" else "z") * 40, selection_error="HTTP 502")
        session["last_output"] = reply("test_ok")
    if failure == "persistent":
        with pytest.raises(RuntimeError, match="只读选测执行失败：HTTP 502"):
            triage.verify(session, report, select_optional=True, event=lambda *_: None,
                          on_process=None, cancelled=lambda: False, selection_agent=selection_agent)
        assert len(calls) == 2 and not executed
        return
    tree = triage.verify(
        session, report, select_optional=True,
        event=lambda *_: None, on_process=None, cancelled=lambda: False,
        selection_agent=selection_agent,
    )
    assert tree == candidate
    if failure == "logic":
        assert len(calls) == 2 and not report.get("logic_issue")
    elif failure == "partial":
        assert len(calls) == 2
        assert {path for group in report["agent_selection"]["coverage"]
                for path in group["paths"]} == {"backend/core.py", "backend/other.py"}
    elif failure == "resume":
        assert not calls
    else:
        assert len(calls) == 2
        assert ("用例不存在" if failure in ("invalid", "stale") else failure) in calls[1]
    assert report["status"] == "passed"
    assert report["selection_source"] == "agent"
    assert [item["id"] for item in report["agent_selection"]["checks"]] == [
        "pytest::backend/test_core.py::test_ok",
    ]
    assert any("test_ok" in arg for arg in executed)
    assert all("test_missing" not in arg for arg in executed)


def test_user_full_request_is_reported_and_emitted(tmp_path, monkeypatch):
    def git(path, *args):
        return {
            ("rev-parse", "HEAD"): "h" * 40,
            ("write-tree",): "t" * 40,
        }[args]

    monkeypatch.setattr(triage, "_paths", lambda *args: set())
    monkeypatch.setattr(triage, "_git", git)
    monkeypatch.setattr(triage.git_tree, "_operation_blocker", lambda *args: "")
    monkeypatch.setattr(triage.git_tree, "_is_ancestor", lambda *args: True)
    monkeypatch.setattr(
        triage.git_tree, "_run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0),
    )
    group = _case_group("pytest", "pytest", [
        _case("suite::pytest", "", "pytest", whole_file=True),
    ])
    monkeypatch.setattr(triage.selection, "build_plan", lambda *args: {
        "changed": {"core.py"}, "original": set(), "candidate": set(),
        "required": set(), "selected": {"pytest"}, "suites": {"pytest": "pytest"},
        "files": [group], "commands": [], "required_cases": ["suite::pytest"], "skip": False,
        "scope": "full", "summary": "用户明确要求执行全量测试",
        "limitations": [], "coverage": [], "preserved": [],
        "selection_source": "user_full", "skip_reason": "",
    })
    monkeypatch.setattr(triage.conflict_checks, "execute", lambda *args, **kwargs: {
        "pytest": {"status": "passed", "completed_cases": 1},
    })
    report = {
        "base": "b" * 40, "head": "h" * 40, "conflicts": [], "tests": [],
        "user_requested_full": True,
    }
    events = []
    triage.verify(
        {"worktree_path": str(tmp_path)}, report, select_optional=True,
        event=lambda title, detail: events.append((title, detail)),
        on_process=None, cancelled=lambda: False,
    )
    assert report["selection_source"] == "user_full"
    assert report["selection_scope"] == "full"
    assert ("用户明确要求全量测试", "用户明确要求执行全量测试") in events


@pytest.mark.parametrize("changed, expected", [
    (set(), "无净改动"),
    ({"docs/guide.md"}, "仅文档改动"),
])
def test_rule_skip_does_not_call_selection_agent_or_run_tests(
    tmp_path, monkeypatch, changed, expected,
):
    def git(path, *args):
        return {
            ("rev-parse", "HEAD"): "h" * 40,
            ("write-tree",): "t" * 40,
        }[args]

    monkeypatch.setattr(triage, "_paths", lambda *args: set())
    monkeypatch.setattr(triage, "_git", git)
    monkeypatch.setattr(triage.git_tree, "_operation_blocker", lambda *args: "")
    monkeypatch.setattr(triage.git_tree, "_is_ancestor", lambda *args: True)
    monkeypatch.setattr(
        triage.git_tree, "_run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0),
    )
    monkeypatch.setattr(
        triage.conflict_checks, "execute",
        lambda *args, **kwargs: pytest.fail("规则跳过不应运行测试"),
    )
    monkeypatch.setattr(
        triage.selection, "collect_facts",
        lambda *args: {
            "changed": changed,
            "diff_stat": "",
            "original": set(changed),
            "candidate": set(changed),
            "conflicts": set(),
            "source_changed": set(),
            "source_conflicts": set(),
            "tests_changed": set(),
            "required_paths": set(),
            "minimum_scope": "docs_only",
            "modules": set(),
            "test_files": set(),
            "has_python": False,
            "has_python_source": False,
            "package_test": "node --test",
            "package_build": False,
            "instructions": "",
        },
    )
    report = {
        "base": "b" * 40, "head": "h" * 40, "conflicts": [], "tests": [],
    }
    events = []
    tree = triage.verify(
        {"worktree_path": str(tmp_path)}, report, select_optional=True,
        event=lambda title, detail: events.append((title, detail)),
        on_process=None, cancelled=lambda: False,
        selection_agent=lambda *args: pytest.fail("规则跳过不应调用选测 Agent"),
    )
    assert tree == "t" * 40
    assert report["status"] == "skipped"
    assert report["selection_source"] == "rule_skip"
    assert expected in report["summary"]
    assert any("按规则跳过" in title for title, _detail in events)


def test_slow_tests_first_without_moving_commands():
    jobs = [({"file": name}, {"kind": "test" if name != "build" else "command"})
            for name in ("a", "build", "b", "c")]
    scheduled = triage.prioritize_tests(jobs, {"c": 30, "b": 1})
    assert [job[0]["file"] for job in scheduled] == ["c", "build", "b", "a"]


def test_preliminary_paths_include_clean_changes_and_conflicts(monkeypatch):
    monkeypatch.setattr(triage.selection, "_paths", lambda *_: {"README.md", "backend/clean.py"})
    assert triage.selection.preliminary_scope(".", "base", ["backend/core.py"]) == (
        ["backend/clean.py", "backend/core.py"], "conflict_modules",
    )


def test_prepare_falls_back_from_missing_base_remote_to_origin(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(triage.git_tree, "_remote_names", lambda path: ["origin"])
    monkeypatch.setattr(
        triage.git_tree, "_remote_url",
        lambda path, remote: "https://github.com/cjhDuke/FlowPilot.git" if remote == "origin" else "",
    )
    monkeypatch.setattr(
        triage.git_tree, "_run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=b"", stderr=b""),
    )
    monkeypatch.setattr(triage, "_paths", lambda *_: set())

    def git(path, *args):
        calls.append(args)
        if args[0] == "fetch":
            return ""
        if args == ("rev-parse", "FETCH_HEAD"):
            return "base123\n"
        if args == ("rev-parse", "HEAD"):
            return "head456\n"
        raise AssertionError(args)

    monkeypatch.setattr(triage, "_git", git)
    report = triage.prepare({
        "worktree_path": str(tmp_path),
        "base_remote": "upstream",
        "base_branch": "main",
    })
    assert calls[0] == ("fetch", "--no-tags", "--", "origin", "refs/heads/main")
    assert report["base"] == "base123" and report["head"] == "head456"
