import copy
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

import check_runner
import conflict_checks as checks
import conflict_test_triage as triage


def _git(root, *args):
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=False,
    )
    return result.stdout.decode("utf-8", "replace").strip()


def _run(monkeypatch, run, jobs):
    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})
    monkeypatch.setattr(check_runner, "run", run)
    return checks.execute(
        ".", "tree", jobs,
        event=lambda *_: None,
        on_process=None,
        cancelled=lambda: False,
        automatic=True,
        concurrency=4,
    )


def test_resume_with_all_cases_deselected_completes_without_faking_exit_code(
    monkeypatch,
):
    calls = []

    def run(root, tree, item, description, **options):
        calls.append(item)
        if len(calls) == 1:
            options["case_progress"]([
                "test_checkpoint.py::test_one",
                "test_checkpoint.py::test_two",
            ])
            return {
                "status": "blocked",
                "reason": "超时",
                "timed_out": True,
                "exit_code": -9,
                "completed_cases": 2,
                "passed_cases": [
                    "test_checkpoint.py::test_one",
                    "test_checkpoint.py::test_two",
                ],
                "elapsed_seconds": 3,
            }
        return {
            "status": "blocked",
            "reason": "pytest 未收集到测试用例。",
            "timed_out": False,
            "no_tests": True,
            "exit_code": 5,
            "exit_kind": "environment",
            "completed_cases": 0,
            "passed_cases": [],
            "elapsed_seconds": 0.2,
        }

    entry = {
        "file": "pytest",
        "timeout": 60,
        "cases": [{
            "id": "suite::pytest",
            "name": "完整 pytest",
            "whole_file": True,
        }],
    }
    item = {
        "argv": ["python", "-m", "pytest", "-v"],
        "kind": "test",
        "timeout": 60,
        "required_cases": 1,
    }
    results = _run(monkeypatch, run, [(entry, item)])

    result = results["pytest"]
    assert len(calls) == 2
    assert [call["timeout"] for call in calls] == [60, 120]
    assert "--deselect=test_checkpoint.py::test_one" in calls[1]["argv"]
    assert "--deselect=test_checkpoint.py::test_two" in calls[1]["argv"]
    assert result["status"] == entry["status"] == "passed"
    assert result["exit_code"] == 5
    assert result["exit_kind"] == "checkpoint_complete"
    assert result["passed_cases"] == [
        "test_checkpoint.py::test_one",
        "test_checkpoint.py::test_two",
    ]
    assert result["completed_cases"] == 2
    assert "返回 5" in result["reason"]
    assert entry["remaining_cases"] == []


def test_complete_pytest_resume_is_verified_by_a_real_timed_out_process(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(
        checks.conflict_cache, "fingerprint", lambda root: None,
    )
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.invalid")
    _git(root, "config", "user.name", "Test")
    (root / "test_checkpoint.py").write_text(
        "import os\n"
        "import time\n"
        "\n"
        "def test_finishes():\n"
        "    os.write(1, b'PASSED [100%]\\n')\n"
        "    time.sleep(30)\n",
        encoding="utf-8",
    )
    _git(root, "add", "--all")
    _git(root, "commit", "-qm", "checkpoint fixture")
    revision = _git(root, "rev-parse", "HEAD")
    entry = {
        "file": "test_checkpoint.py",
        "timeout": 10,
        "cases": [{
            "id": "test_checkpoint.py::test_finishes",
            "name": "test_finishes",
            "selector": "test_checkpoint.py::test_finishes",
        }],
    }
    item = {
        "argv": [
            sys.executable, "-m", "pytest", "-s", "-v", "--color=no",
            "./test_checkpoint.py",
        ],
        "kind": "test",
        "timeout": 10,
        "required_cases": 1,
    }

    result = checks.execute(
        str(root), revision, [(entry, item)],
        event=lambda *_: None,
        on_process=None,
        cancelled=lambda: False,
        automatic=True,
        concurrency=1,
    )[entry["file"]]

    assert result["attempts"][0]["passed_cases"] == [
        "test_checkpoint.py::test_finishes",
    ], result["attempts"][0]["output"]
    assert result["status"] == "passed", result
    assert result["exit_code"] == 5
    assert result["exit_kind"] == "checkpoint_complete"
    assert result["passed_cases"] == ["test_checkpoint.py::test_finishes"]
    assert len(result["attempts"]) == 2
    assert result["attempts"][0]["timed_out"] is True
    assert result["attempts"][1]["exit_kind"] == "checkpoint_complete"
    assert entry["remaining_cases"] == []


def test_shards_resume_only_unfinished_files_and_merge_progress(monkeypatch):
    calls = []

    def run(root, tree, item, description, **options):
        target = next(arg for arg in item["argv"] if arg.startswith("./"))
        calls.append((target, item["argv"]))
        if target == "./test_a.py":
            assert "--deselect=test_a.py::test_done" in item["argv"]
            return {
                "status": "passed",
                "reason": "续跑完成",
                "exit_code": 0,
                "completed_cases": 0,
                "passed_cases": [],
                "elapsed_seconds": 0.1,
            }
        return {
            "status": "passed",
            "reason": "通过",
            "exit_code": 0,
            "completed_cases": 1,
            "passed_cases": ["test_b.py::test_new"],
            "elapsed_seconds": 0.2,
        }

    entry = {
        "file": "pytest",
        "timeout": 120,
        "passed_cases": ["test_a.py::test_done"],
        "cases": [{
            "id": "suite::pytest",
            "name": "完整 pytest",
            "whole_file": True,
        }],
    }
    item = {
        "argv": ["python", "-m", "pytest", "-v", "--color=no"],
        "kind": "test",
        "timeout": 120,
        "required_cases": 1,
        "shard_files": [["test_a.py"], ["test_b.py"]],
    }
    result = _run(monkeypatch, run, [(entry, item)])["pytest"]

    assert [target for target, _ in calls] == ["./test_a.py", "./test_b.py"]
    assert result["status"] == "passed"
    assert result["completed_cases"] == 2
    assert result["passed_cases"] == [
        "test_a.py::test_done", "test_b.py::test_new",
    ]
    assert [shard["passed_cases"] for shard in result["shards"]] == [
        ["test_a.py::test_done"], ["test_b.py::test_new"],
    ]
    assert all(shard["remaining_cases"] == [] for shard in result["shards"])
    assert entry["remaining_cases"] == []


def test_shard_results_preserve_crash_exit_code_and_kind(monkeypatch):
    def run(root, tree, item, description, **options):
        target = next(arg for arg in item["argv"] if arg.startswith("./"))
        if target == "./test_a.py":
            return {
                "status": "failed",
                "reason": "断言失败",
                "exit_code": 1,
                "exit_kind": "assertion_or_test_failure",
                "completed_cases": 1,
                "passed_cases": [],
                "elapsed_seconds": 0.2,
            }
        return {
            "status": "failed",
            "reason": "访问冲突",
            "exit_code": 0xC0000005,
            "exit_kind": "crash",
            "completed_cases": 0,
            "passed_cases": [],
            "elapsed_seconds": 0.1,
        }

    entry = {"file": "pytest", "timeout": 120}
    item = {
        "argv": ["python", "-m", "pytest", "-v"],
        "kind": "test",
        "timeout": 120,
        "shard_files": [["test_a.py"], ["test_b.py"]],
    }
    result = _run(monkeypatch, run, [(entry, item)])["pytest"]

    assert result["status"] == "failed"
    assert result["exit_kind"] == "crash"
    assert result["exit_code"] == 0xC0000005
    assert [shard["exit_kind"] for shard in result["shards"]] == [
        "assertion_or_test_failure", "crash",
    ]
    assert [shard["exit_code"] for shard in result["shards"]] == [1, 0xC0000005]
    assert all(shard["remaining_cases"] for shard in result["shards"])


def test_shards_cache_their_own_result_instead_of_the_merged_suite(monkeypatch):
    cache = {}
    puts = []
    calls = []
    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: "stable")
    monkeypatch.setattr(checks.conflict_cache, "get", cache.get)

    def put(key, result):
        puts.append(key)
        cache[key] = copy.deepcopy(result)

    monkeypatch.setattr(checks.conflict_cache, "put", put)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})

    def key(root, tree, item, description, fingerprint):
        return next(arg for arg in item["argv"] if arg.startswith("./"))

    monkeypatch.setattr(checks.conflict_cache, "key", key)

    def run(root, tree, item, description, **options):
        target = next(arg for arg in item["argv"] if arg.startswith("./"))
        calls.append(target)
        return {
            "status": "passed",
            "reason": "通过",
            "exit_code": 0,
            "completed_cases": 1,
            "passed_cases": [target + "::test_one"],
            "elapsed_seconds": 0.1,
        }

    monkeypatch.setattr(check_runner, "run", run)

    def execute():
        entry = {"file": "pytest", "timeout": 120}
        item = {
            "argv": ["python", "-m", "pytest", "-v"],
            "kind": "test",
            "timeout": 120,
            "shard_files": [["test_a.py"], ["test_b.py"]],
        }
        result = checks.execute(
            ".", "tree", [(entry, item)],
            event=lambda *_: None,
            on_process=None,
            cancelled=lambda: False,
            automatic=True,
        )["pytest"]
        return result, entry

    first, first_entry = execute()

    assert set(puts) == {"./test_a.py", "./test_b.py"}
    assert cache["./test_a.py"]["passed_cases"] == ["./test_a.py::test_one"]
    assert cache["./test_b.py"]["passed_cases"] == ["./test_b.py::test_one"]
    assert first["passed_cases"] == [
        "./test_a.py::test_one", "./test_b.py::test_one",
    ]
    assert first_entry["cached"] is False

    calls.clear()
    second, second_entry = execute()

    assert calls == []
    assert second["passed_cases"] == first["passed_cases"]
    assert second_entry["cached"] is True


def test_service_restart_keeps_running_pytest_progress_and_scaled_budget(
    tmp_path, monkeypatch,
):
    case = {
        "id": "suite::pytest",
        "name": "完整 pytest",
        "selector": "",
        "whole_file": True,
        "required": True,
        "reason": "固定门禁",
        "status": "pending",
        "runnable": True,
    }
    passed_before = [
        "test_checkpoint.py::test_one",
        "test_checkpoint.py::test_two",
    ]
    plan = {
        "changed": {"backend/core.py"},
        "original": set(),
        "candidate": {"backend/core.py"},
        "required": {"pytest"},
        "selected": {"pytest"},
        "suites": {"pytest": "pytest"},
        "files": [{
            "file": "pytest",
            "kind": "pytest",
            "required": True,
            "selection_reason": "固定门禁",
            "cases": [case],
        }],
        "commands": [],
        "required_cases": ["suite::pytest"],
        "scope": "full",
        "summary": "完整 pytest",
        "limitations": [],
        "coverage": [],
        "preserved": [],
        "skip": False,
        "selection_source": "fixed_gate",
        "skip_reason": "",
    }
    executed = []

    def git(path, *args):
        return {
            ("rev-parse", "HEAD"): "h" * 40,
            ("write-tree",): "t" * 40,
        }[args]

    def execute(root, tree, jobs, **options):
        initial = []
        for entry, item in jobs:
            initial.append((dict(entry), item))
            entry.update(
                status="passed",
                reason="通过",
                passed_cases=[*passed_before, "test_checkpoint.py::test_three"],
                completed_cases=3,
                exit_code=0,
                exit_kind="success",
                timed_out=False,
                elapsed_seconds=1,
            )
        executed.extend(initial)
        return {
            entry["file"]: {
                "status": "passed",
                "reason": "通过",
                "passed_cases": list(entry["passed_cases"]),
                "completed_cases": 3,
                "exit_code": 0,
                "exit_kind": "success",
                "timed_out": False,
                "elapsed_seconds": 1,
            }
            for entry, _item in jobs
        }

    def paths(path, *args):
        if args[:1] == ("ls-tree",):
            return {"backend/tests/test_a.py", "backend/tests/test_b.py"}
        return set()

    monkeypatch.setattr(triage, "_paths", paths)
    monkeypatch.setattr(triage, "_git", git)
    monkeypatch.setattr(triage.git_tree, "_operation_blocker", lambda *args: "")
    monkeypatch.setattr(triage.git_tree, "_is_ancestor", lambda *args: True)
    monkeypatch.setattr(
        triage.git_tree, "_run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0),
    )
    monkeypatch.setattr(
        triage.selection, "build_plan",
        lambda *args, **kwargs: plan,
    )
    monkeypatch.setattr(triage.conflict_checks, "execute", execute)
    report = {
        "base": "b" * 40,
        "head": "h" * 40,
        "tree": "t" * 40,
        "conflicts": [],
        "status": "testing",
        "tests": [{
            "file": "pytest",
            "tree": "t" * 40,
            "status": "running",
            "reason": "正在执行",
            "passed_cases": passed_before,
            "completed_cases": 2,
            "command": ["python", "-m", "pytest", "-v", "-r", "fE", "--color=no"],
            "cases": [dict(case)],
        }],
    }

    tree = triage.verify(
        {"worktree_path": str(tmp_path)},
        report,
        select_optional=False,
        event=lambda *_: None,
        on_process=None,
        cancelled=lambda: False,
        automatic=True,
        fixed_gate=True,
        compare_baseline=False,
        timeout_scale=3.0,
    )

    assert tree == "t" * 40
    entry, item = executed[0]
    assert entry["passed_cases"] == passed_before
    assert entry["completed_cases"] == 2
    assert item["timeout"] == 3600
    assert item["shard_files"] == [
        ["backend/tests/test_a.py"], ["backend/tests/test_b.py"],
    ]
    assert report["timeout_scale"] == 3.0
    assert report["status"] == "passed"
    assert report["tests"][0]["passed_cases"] == [
        *passed_before, "test_checkpoint.py::test_three",
    ]
    assert report["tests"][0]["remaining_cases"] == []


def test_checkpoint_identity_rejects_a_different_selected_command():
    prior = {
        "tree": "t" * 40,
        "command": ["python", "-m", "pytest", "test_a.py::test_one"],
    }
    assert triage._checkpoint_matches(prior, "t" * 40, prior["command"])
    assert not triage._checkpoint_matches(
        prior,
        "t" * 40,
        ["python", "-m", "pytest", "test_a.py::test_one", "test_a.py::test_two"],
    )
    assert not triage._checkpoint_matches(prior, "x" * 40, prior["command"])
    assert triage._checkpoint_matches({"tree": "t" * 40}, "t" * 40, prior["command"])


def test_remaining_cases_tracks_live_suite_and_explicit_case_progress():
    suite = {
        "status": "running",
        "completed_cases": 3,
        "passed_cases": ["test_a.py::test_one"],
        "cases": [{
            "id": "suite::pytest",
            "name": "完整 pytest",
            "whole_file": True,
        }],
    }
    assert checks.remaining_cases(suite) == [
        "完整测试套件剩余用例（已通过 3 个）",
    ]
    explicit = {
        "status": "blocked",
        "passed_cases": ["test_a.py::test_one"],
        "cases": [
            {"id": "test_a.py::test_one", "status": "passed"},
            {"id": "test_a.py::test_two", "status": "pending"},
        ],
    }
    assert checks.remaining_cases(explicit) == ["test_a.py::test_two"]
    assert checks.remaining_cases({**explicit, "status": "passed"}) == []


@pytest.mark.parametrize("args, flags, expected", [
    ((None, "blocked", "test"), {"timed_out": True}, "timeout"),
    ((0xC0000005, "failed", "test"), {}, "crash"),
    (
        (1, "failed", "test"),
        {"output": "worker 'gw0' crashed while running test_worker.py"},
        "crash",
    ),
    ((-9, "failed", "test"), {}, "process_terminated"),
    ((1, "failed", "test"), {"output": "KeyboardInterrupt"}, "process_terminated"),
    ((1, "failed", "test"), {}, "assertion_or_test_failure"),
    ((-9, "blocked", "test"), {"interrupted": True}, "cancelled"),
])
def test_exit_kind_keeps_abnormal_endings_distinct(args, flags, expected):
    exit_code, status, kind = args
    assert check_runner._exit_kind(
        exit_code, status, kind, **flags,
    ) == expected
