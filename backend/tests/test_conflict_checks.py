from concurrent.futures import Future
import threading
import time

import pytest

import conflict_checks as checks
import check_runner


def test_project_budgets():
    assert checks.budgets("{}") == {
        "frontend": 120, "backend": 600, "suite": 1200, "concurrency": 4,
    }
    assert checks.budgets('{"backend":42}')["backend"] == 42
    assert checks.budgets('{"concurrency":8}')["concurrency"] == 8
    for invalid in [
        '[]', '{"suite":0}', '{"backend":true}', '{"typo":120}', '{',
        '{"concurrency":0}', '{"concurrency":9}', '{"concurrency":true}',
    ]:
        with pytest.raises(ValueError):
            checks.budgets(invalid)


def test_shared_export_reads_git_once_per_batch_but_writes_independent_copies(monkeypatch, tmp_path):
    reads = []
    tree = "a" * 40
    oid = "b" * 40

    def snapshot(root, commit):
        reads.append((root, commit))
        return (("file", "100644", oid, 4),), f"{oid} blob 4\nbase\n".encode()

    def run(root, commit, item, description, **kw):
        directory = tmp_path / str(item["index"])
        directory.mkdir()
        check_runner._export(root, commit, directory)
        assert (directory / "file").read_bytes() == b"base"
        (directory / "file").write_text(str(item["index"]))
        return dict(status="passed", reason="完成", output="", completed_cases=1)

    monkeypatch.setattr(check_runner, "_read_export", snapshot)
    monkeypatch.setattr(check_runner, "run", run)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})
    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    for start in (0, 4):
        jobs = [({"file": str(i), "timeout": 5}, {"index": i, "timeout": 5, "argv": ["python"]})
                for i in range(start, start + 4)]
        checks.execute(".", tree, jobs, event=lambda *_: None, on_process=None,
                       cancelled=lambda: False, automatic=True, concurrency=4)
    assert reads == [(".", tree), (".", tree)]
    assert all((tmp_path / str(i) / "file").read_text() == str(i) for i in range(8))
    with check_runner.share_export():
        for root, ref in [(".", tree), (".", "c" * 40), ("other", tree), (".", "HEAD"), (".", "HEAD")]:
            check_runner._export_source(root, ref)
    assert len(reads) == 7


def test_shared_export_rejects_corrupt_blob_on_every_copy(monkeypatch, tmp_path):
    monkeypatch.setattr(check_runner, "_read_export",
                        lambda *args: ((("file", "100644", "a", 4),), b"b blob 4\nbase\n"))
    with check_runner.share_export():
        for _ in range(2):
            with pytest.raises(ValueError, match="清单与提交不符"):
                check_runner._export(".", "a" * 40, tmp_path)
    assert not (tmp_path / "file").exists()


def _execute(monkeypatch, run, size=1, concurrency=4):
    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})
    monkeypatch.setattr(check_runner, "run", run)
    jobs = [({"file": f"test_{n}.py", "timeout": 600},
             {"timeout": 600, "argv": ["python"], "index": n})
            for n in range(size)]
    events = []
    owner = threading.get_ident()

    def event(title, detail):
        assert threading.get_ident() == owner
        events.append((title, jobs[0][0].get("completed_cases")))

    checks.execute(".", "tree", jobs, event=event, on_process=None,
                   cancelled=lambda: False, automatic=True, concurrency=concurrency)
    return [e for e, _ in jobs], events


@pytest.mark.parametrize("outcomes", [["failed"], ["timeout", "passed"], ["timeout", "timeout"]])
def test_only_timeouts_retry(monkeypatch, outcomes):
    calls = []

    def run(root, tree, item, desc, **kw):
        outcome = outcomes[len(calls)]
        calls.append(item["timeout"])
        kw["progress"](3, "progress")
        return dict(status="blocked" if outcome == "timeout" else outcome, reason=outcome,
                    output="tail", timed_out=outcome == "timeout", elapsed_seconds=7, completed_cases=4)

    (entry,), events = _execute(monkeypatch, run)
    assert calls == [600, 1200][:len(outcomes)]
    assert ("", 3) in events
    assert len(entry["attempts"]) == len(outcomes)
    assert entry["attempts"][0]["output"] == "tail"
    assert entry["completed_cases"] == 4 and entry["elapsed_seconds"] == 7
    if outcomes[-1] == "timeout":
        assert entry["status"] == "blocked" and "人工确认" in entry["reason"]
    else:
        assert entry["status"] == outcomes[-1]


def test_timeout_retry_deselects_pytest_cases_that_already_passed(monkeypatch):
    calls = []
    outcomes = iter([
        {
            "status": "blocked", "reason": "timeout", "timed_out": True,
            "completed_cases": 3, "passed_cases": [
                "backend/tests/test_group.py::test_one",
                "backend/tests/test_group.py::test_two[param]",
            ],
        },
        {
            "status": "passed", "reason": "通过", "timed_out": False,
            "completed_cases": 1,
        },
    ])
    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})

    def run(root, tree, item, description, **kwargs):
        calls.append(item["argv"])
        kwargs["progress"](1, "progress")
        return next(outcomes)

    monkeypatch.setattr(check_runner, "run", run)
    entry = {"file": "backend/tests/test_group.py", "timeout": 600}
    item = {
        "kind": "test", "timeout": 600,
        "argv": ["python", "-m", "pytest", "-v", "./backend/tests/test_group.py"],
    }
    checks.execute(".", "tree", [(entry, item)], event=lambda *_: None,
                   on_process=None, cancelled=lambda: False, automatic=True)

    assert len(calls) == 2
    assert "--deselect=backend/tests/test_group.py::test_one" not in calls[0]
    assert "--deselect=backend/tests/test_group.py::test_one" in calls[1]
    assert "--deselect=backend/tests/test_group.py::test_two[param]" in calls[1]
    assert entry["status"] == "passed"
    assert entry["completed_cases"] == 3
    assert "续跑复用前次 2 个" in entry["reason"]
    assert len(entry["attempts"]) == 2


def test_timeout_retry_skips_node_cases_that_already_passed(monkeypatch):
    calls = []
    outcomes = iter([
        {
            "status": "blocked", "reason": "timeout", "timed_out": True,
            "completed_cases": 2, "passed_cases": ["用例 A", "参数[1]"],
        },
        {
            "status": "passed", "reason": "通过", "timed_out": False,
            "completed_cases": 1,
        },
    ])
    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})

    def run(root, tree, item, description, **kwargs):
        calls.append(item["argv"])
        return next(outcomes)

    monkeypatch.setattr(check_runner, "run", run)
    entry = {"file": "frontend/sample.test.mjs", "timeout": 120}
    item = {
        "kind": "test", "timeout": 120,
        "argv": [
            "node", "--test", "--test-reporter=tap",
            "./frontend/sample.test.mjs",
        ],
    }
    checks.execute(".", "tree", [(entry, item)], event=lambda *_: None,
                   on_process=None, cancelled=lambda: False, automatic=True)

    assert len(calls) == 2
    assert not any(arg.startswith("--test-skip-pattern") for arg in calls[0])
    skip = next(arg for arg in calls[1] if arg.startswith("--test-skip-pattern"))
    assert skip == "--test-skip-pattern=^(?:用例\\ A|参数\\[1\\])$"
    assert entry["status"] == "passed"
    assert entry["completed_cases"] == 3


def test_limits_concurrency_without_skipping_automatic_checks(monkeypatch):
    lock = threading.Lock()
    calls = []
    active = 0
    peak = 0

    def run(*args, **kw):
        nonlocal active, peak
        with lock:
            calls.append(1)
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return dict(status="failed", reason="failed")

    entries, _ = _execute(monkeypatch, run, 5)
    assert len(calls) == 5
    assert peak == 4
    assert [entry["status"] for entry in entries] == ["failed"] * 5


def test_configurable_concurrency_fills_slots_in_fifo_order(monkeypatch):
    releases = [threading.Event() for _ in range(5)]
    starts = []
    observed = threading.Condition()
    result = {}

    def run(root, tree, item, description, **kwargs):
        with observed:
            starts.append(item["index"])
            observed.notify_all()
        releases[item["index"]].wait(timeout=5)
        return dict(status="passed", reason="通过")

    def worker():
        try:
            result["entries"], _ = _execute(monkeypatch, run, 5, concurrency=2)
        except BaseException as exc:
            result["error"] = exc

    thread = threading.Thread(target=worker)
    thread.start()
    try:
        with observed:
            assert observed.wait_for(lambda: len(starts) >= 2, timeout=2)
            assert starts[:2] == [0, 1]
        releases[1].set()
        with observed:
            assert observed.wait_for(lambda: len(starts) >= 3, timeout=2)
            assert starts[:3] == [0, 1, 2]
    finally:
        for release in releases:
            release.set()
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert "error" not in result
    assert [entry["status"] for entry in result["entries"]] == ["passed"] * 5


def test_required_long_timeout_without_any_progress_does_not_repeat(monkeypatch):
    calls = []
    def run(root, tree, item, description, **kw):
        calls.append(item["timeout"])
        return dict(status="blocked", timed_out=True, reason="超时",
                    output="", completed_cases=0, elapsed_seconds=item["timeout"])
    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "run", run)
    item = {"argv": ["python", "-m", "pytest", "test.py::test_slow"], "kind": "test",
            "timeout": 600, "required_cases": 1}
    entry = {"file": "test.py", "timeout": 600}
    checks.execute(".", "tree", [(entry, item)], event=lambda *_: None,
                   on_process=None, cancelled=lambda: False, automatic=True)
    assert calls == [600] and entry["status"] == "blocked"
    assert "等待对照基线" in entry["reason"]


def test_real_timeout_saves_partial_output(monkeypatch):
    monkeypatch.setattr(check_runner, "_export", lambda *a: None)
    script = "import time; print('test.py::test_ok PASSED [ 50%]\\ntoken=hidden', flush=True); time.sleep(10)"
    item = {"kind": "test", "argv": ["python", "-c", script], "timeout": 2}
    samples = []
    result = check_runner.run(".", "tree", item, check_runner.describe(item),
                              progress=lambda n, out: samples.append(n))
    assert result["timed_out"] and result["status"] == "blocked"
    assert result["elapsed_seconds"] >= 2
    assert samples[-1] == result["completed_cases"] == 1
    assert result["passed_cases"] == ["test.py::test_ok"]
    assert "PASSED" in result["output"] and "hidden" not in result["output"]


def test_passes_are_reused_only_with_stable_inputs(tmp_path, monkeypatch):
    calls = []
    environment = ["v1"]
    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: environment[0])

    def run(root, tree, item, description, **kwargs):
        calls.append(tree)
        return dict(status="passed", reason="通过", completed_cases=1, exit_code=0,
                    timed_out=False, no_tests=False, output="1 passed", elapsed_seconds=1)

    monkeypatch.setattr(check_runner, "run", run)

    def verify(tree="a" * 40, filename="test_core.py"):
        entry = {"file": filename, "timeout": 600}
        item = {"kind": "test", "timeout": 600, "argv": ["python", "-m", "pytest", filename]}
        checks.execute(str(tmp_path), tree, [(entry, item)], event=lambda *_: None,
                       on_process=None, cancelled=lambda: False, automatic=True)
        return entry

    assert not verify()["cached"]
    assert verify()["cached"]
    assert not verify(tree="b" * 40)["cached"]
    assert not verify(filename="test_other.py")["cached"]
    environment[0] = "v2"
    assert not verify()["cached"]
    assert len(calls) == 4
    versions = iter(["v2", "v3"])
    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: next(versions))
    assert verify()["status"] == "blocked"


def test_automatic_queue_caches_only_passed_results(monkeypatch):
    cached = {}
    calls = []
    puts = []
    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: "stable")
    monkeypatch.setattr(checks.conflict_cache, "key",
                        lambda root, tree, item, description, fingerprint: item["argv"][1])
    monkeypatch.setattr(checks.conflict_cache, "get", cached.get)

    def put(key, result):
        puts.append(key)
        cached[key] = result
        return True

    monkeypatch.setattr(checks.conflict_cache, "put", put)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})

    def run(root, tree, item, description, **kwargs):
        name = item["argv"][1]
        calls.append(name)
        if name == "timeout":
            return dict(status="blocked", reason="timeout", output="partial",
                        timed_out=True, completed_cases=1, elapsed_seconds=1)
        return dict(status="passed" if name == "pass" else "failed", reason=name,
                    output="1 passed" if name == "pass" else "failed",
                    timed_out=False, completed_cases=1, elapsed_seconds=1)

    monkeypatch.setattr(check_runner, "run", run)

    def execute():
        jobs = [
            ({"file": f"test_{name}.py", "timeout": 1},
             {"kind": "test", "timeout": 1, "argv": ["python", name]})
            for name in ("pass", "failed", "timeout")
        ]
        checks.execute(".", "tree", jobs, event=lambda *_: None, on_process=None,
                       cancelled=lambda: False, automatic=True)
        return {entry["file"]: entry for entry, _ in jobs}

    first = execute()
    assert calls.count("pass") == 1
    assert calls.count("failed") == 1
    assert calls.count("timeout") == 2
    assert puts == ["pass"]
    assert {name: test["status"] for name, test in first.items()} == {
        "test_pass.py": "passed", "test_failed.py": "failed", "test_timeout.py": "blocked",
    }

    calls.clear()
    second = execute()
    assert calls.count("pass") == 0
    assert calls.count("failed") == 1
    assert calls.count("timeout") == 2
    assert second["test_pass.py"]["cached"] is True
    assert second["test_failed.py"]["cached"] is False
    assert second["test_timeout.py"]["cached"] is False


def test_auto_report_persists_manual_timeout_and_project_limit(tmp_path, monkeypatch):
    import conflict_test_triage as triage
    from types import SimpleNamespace

    name = "frontend/account.test.mjs"
    monkeypatch.setattr(triage, "_paths", lambda *args: set())
    monkeypatch.setattr(triage.git_tree, "_operation_blocker", lambda path: "")
    monkeypatch.setattr(triage.git_tree, "_is_ancestor", lambda *args: True)
    monkeypatch.setattr(triage.git_tree, "_run", lambda *args, **kw: SimpleNamespace(returncode=0))
    monkeypatch.setattr(triage.selection, "build_plan", lambda *args, **kw: {
        "changed": {name},
        "original": {checks.CONFIG},
        "candidate": {name},
        "required": {name},
        "selected": {name},
        "suites": {},
        "reasons": {name: "直接改动"},
        "files": [{
            "file": name,
            "kind": "node",
            "required": True,
            "selection_reason": "直接改动",
            "cases": [{
                "id": name, "name": "整文件", "selector": "",
                "whole_file": True, "required": True,
                "reason": "直接改动", "status": "pending",
            }],
        }],
        "required_cases": [name],
        "commands": [],
        "scope": "affected_modules",
        "summary": "直接改动",
        "limitations": [],
        "coverage": [],
        "preserved": [],
        "skip": False,
    })

    def git(path, *args):
        return {("rev-parse", "HEAD"): "head", ("write-tree",): "tree",
                ("show", "base:" + checks.CONFIG): '{"frontend":7}'}[args]

    calls = []

    def run(root, tree, item, description, **kw):
        calls.append(item["timeout"])
        return dict(status="blocked", timed_out=True, reason="超时",
                    completed_cases=5, output="progress", elapsed_seconds=item["timeout"])

    monkeypatch.setattr(triage, "_git", git)
    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "run", run)
    report = dict(base="base", head="head", conflicts=[])
    with pytest.raises(RuntimeError, match="未通过"):
        triage.verify({"worktree_path": str(tmp_path)}, report, select_optional=True, automatic=True,
                      event=lambda *_: None, on_process=None, cancelled=lambda: False)
    assert calls == [7, 14]
    assert report["status"] == "manual" and "人工确认" in report["summary"]
    entry, = report["tests"]
    assert entry["selection_reason"] == "直接改动"
    assert entry["timed_out"] and entry["output"] == "progress"
    assert entry["elapsed_seconds"] == 14 and entry["completed_cases"] == 5


def test_abnormal_exit_resumes_beyond_two_attempts_when_progress_continues(monkeypatch):
    calls = []
    outcomes = [
        dict(status="blocked", abnormal_exit=True, exit_code=-1, timed_out=False,
             completed_cases=1, passed_cases=[f"test.py::case{n}"],
             reason="pytest 进程异常终止，退出码 -1。", output="")
        for n in range(1, 4)
    ] + [
        dict(status="passed", abnormal_exit=False, exit_code=0, timed_out=False,
             completed_cases=1, passed_cases=["test.py::case4"], reason="通过", output=""),
    ]

    def run(root, tree, item, description, **kwargs):
        calls.append(list(item["argv"]))
        kwargs["case_progress"]([f"test.py::case{len(calls)}"])
        return outcomes[len(calls) - 1]

    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})
    monkeypatch.setattr(check_runner, "run", run)
    entry = {"file": "test.py", "timeout": 600}
    item = {"kind": "test", "timeout": 600,
            "argv": ["python", "-m", "pytest", "-v", "./test.py"]}
    checks.execute(".", "tree", [(entry, item)], event=lambda *_: None,
                   on_process=None, cancelled=lambda: False, automatic=True, concurrency=1)

    assert len(calls) == 4
    for index, argv in enumerate(calls[1:], start=1):
        assert f"--deselect=test.py::case{index}" in argv
    assert entry["status"] == "passed"
    assert entry["completed_cases"] == 4
    assert len(entry["attempts"]) == 4
    assert "续跑复用前次 3 个" in entry["reason"]


def test_abnormal_exit_without_progress_keeps_partial_cases_and_reason(monkeypatch):
    outcomes = iter([
        dict(status="blocked", abnormal_exit=True, exit_code=-1, timed_out=False,
             completed_cases=1, passed_cases=["test.py::ok"],
             reason="pytest 进程异常终止，退出码 -1。", output=""),
        dict(status="blocked", abnormal_exit=True, exit_code=-1, timed_out=False,
             completed_cases=0, passed_cases=[],
             reason="pytest 进程异常终止，退出码 -1。", output=""),
    ])

    def run(root, tree, item, description, **kwargs):
        return next(outcomes)

    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})
    monkeypatch.setattr(check_runner, "run", run)
    entry = {"file": "test.py", "timeout": 600}
    item = {"kind": "test", "timeout": 600,
            "argv": ["python", "-m", "pytest", "-v", "./test.py"]}
    checks.execute(".", "tree", [(entry, item)], event=lambda *_: None,
                   on_process=None, cancelled=lambda: False, automatic=True)

    assert entry["status"] == "blocked"
    assert entry["abnormal_exit"] is True
    assert entry["exit_code"] == -1
    assert entry["passed_cases"] == ["test.py::ok"]
    assert len(entry["attempts"]) == 2
    assert "pytest 进程异常终止，退出码 -1" in entry["reason"]
    assert "已保留 1 个已通过用例" in entry["reason"]
    assert "无法可靠对照" not in entry["reason"]


def test_full_pytest_suite_is_sharded_and_scales_timeout(monkeypatch):
    nodes = [f"backend/tests/test_{index}.py::test_case_{index}" for index in range(1340)]
    shard_calls = []

    def run(root, tree, item, description, **kwargs):
        if "--collect-only" in item["argv"]:
            return dict(status="passed", reason="收集完成", output="\n".join(nodes),
                        timed_out=False, completed_cases=0, exit_code=0,
                        elapsed_seconds=0)
        selected = [arg for arg in item["argv"] if "::" in arg]
        assert "-v" in item["argv"]
        shard_calls.append((selected, item["timeout"]))
        return dict(status="passed", reason="通过", output="", timed_out=False,
                    completed_cases=len(selected), passed_cases=selected,
                    exit_code=0, elapsed_seconds=1)

    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})
    monkeypatch.setattr(check_runner, "run", run)
    entry = {"file": "pytest", "timeout": 1200}
    item = {
        "kind": "test", "timeout": 1200, "required_cases": 1, "full_suite": True,
        "argv": ["python", "-m", "pytest", "-v", "-r", "fE", "--color=no"],
    }
    checks.execute(".", "tree", [(entry, item)], event=lambda *_: None,
                   on_process=None, cancelled=lambda: False, automatic=True, concurrency=4)

    assert len(shard_calls) == 14
    assert all(len(selected) <= checks.PYTEST_SHARD_CASES for selected, _ in shard_calls)
    assert {node for selected, _ in shard_calls for node in selected} == set(nodes)
    assert {timeout for _, timeout in shard_calls} == {600}
    assert checks._shard_timeout(1200, 1340, 14, 4) == 575
    assert entry["status"] == "passed"
    assert entry["completed_cases"] == 1340
    assert entry["shard_count"] == 14
    assert entry["attempts"][0]["status"] == "passed"
    assert entry["attempts"][0]["completed_cases"] == 1340


def test_full_pytest_resume_reuses_persisted_passed_cases(monkeypatch):
    nodes = [f"backend/tests/test_{index}.py::test_case_{index}" for index in range(1302)]
    shard_calls = []

    def run(root, tree, item, description, **kwargs):
        if "--collect-only" in item["argv"]:
            return dict(status="passed", reason="收集完成", output="\n".join(nodes),
                        timed_out=False, completed_cases=0, exit_code=0,
                        elapsed_seconds=0)
        selected = [arg for arg in item["argv"] if "::" in arg]
        shard_calls.append((selected, item["timeout"]))
        return dict(status="passed", reason="通过", output="", timed_out=False,
                    completed_cases=len(selected), passed_cases=selected,
                    exit_code=0, elapsed_seconds=1)

    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})
    monkeypatch.setattr(check_runner, "run", run)
    entry = {"file": "pytest", "timeout": 1200}
    item = {
        "kind": "test", "timeout": 1200, "required_cases": 1, "full_suite": True,
        "argv": ["python", "-m", "pytest", "-v", "-r", "fE", "--color=no"],
    }
    old = {
        "status": "blocked", "abnormal_exit": True,
        "checkpoint_tree": "tree",
        "passed_cases": nodes[:-1],
    }
    checks.execute(
        ".", "tree", [(entry, item)], event=lambda *_: None,
        on_process=None, cancelled=lambda: False, automatic=True, concurrency=4,
        resume={"pytest": old},
    )

    assert shard_calls == [([nodes[-1]], 1200)]
    assert entry["status"] == "passed"
    assert entry["completed_cases"] == 1302
    assert "续跑复用前次 1301 个" in entry["reason"]


def test_full_pytest_shard_timeout_retries_once_with_scaled_budget(monkeypatch):
    nodes = [f"tests/test_{index}.py::test_case_{index}" for index in range(3)]
    shard_calls = []

    def run(root, tree, item, description, **kwargs):
        if "--collect-only" in item["argv"]:
            return dict(status="passed", reason="收集完成", output="\n".join(nodes),
                        timed_out=False, completed_cases=0, exit_code=0,
                        elapsed_seconds=0)
        selected = [arg for arg in item["argv"] if "::" in arg]
        shard_calls.append((selected, item["timeout"]))
        if len(shard_calls) == 1:
            return dict(status="blocked", reason="检查超时，已终止整个进程树。",
                        timed_out=True, abnormal_exit=False, completed_cases=0,
                        passed_cases=[], exit_code=-1, output="",
                        elapsed_seconds=item["timeout"])
        return dict(status="passed", reason="通过", timed_out=False,
                    abnormal_exit=False, completed_cases=len(selected),
                    passed_cases=selected, exit_code=0, output="",
                    elapsed_seconds=1)

    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})
    monkeypatch.setattr(check_runner, "run", run)
    entry = {"file": "pytest", "timeout": 1200}
    item = {
        "kind": "test", "timeout": 1200, "required_cases": 1, "full_suite": True,
        "argv": ["python", "-m", "pytest", "-v", "-r", "fE", "--color=no"],
    }
    checks.execute(
        ".", "tree", [(entry, item)], event=lambda *_: None, on_process=None,
        cancelled=lambda: False, automatic=True, concurrency=4,
    )

    assert shard_calls == [(nodes, 1200), (nodes, 2400)]
    assert entry["status"] == "passed"
    assert entry["completed_cases"] == 3


def test_sharded_abnormal_exit_does_not_hide_assertion_failures():
    failed = {
        "status": "failed", "reason": "检查命令退出码非零。",
        "timed_out": False, "abnormal_exit": False, "interrupted": False,
        "completed_cases": 1, "exit_code": 1, "output": "FAILED test_a.py::test_a",
        "failures": [{"case": "test_a.py::test_a", "kind": "new", "detail": "AssertionError"}],
        "passed_cases": [], "skipped_cases": 0, "elapsed_seconds": 1,
    }
    abnormal = {
        "status": "blocked", "reason": "pytest 进程异常终止，退出码 -1。",
        "timed_out": False, "abnormal_exit": True, "interrupted": False,
        "completed_cases": 1, "exit_code": -1, "output": "",
        "failures": [], "passed_cases": ["test_b.py::test_b"], "skipped_cases": 0,
        "elapsed_seconds": 1,
    }
    result = checks._aggregate_result(
        [failed, abnormal], [], 2,
        {"timeout": 1200}, "t" * 40, None,
    )

    assert result["status"] == "failed"
    assert result["abnormal_exit"] is True
    assert result["exit_code"] == -1
    assert result["failures"] == failed["failures"]
    assert result["passed_cases"] == ["test_b.py::test_b"]


def test_sharded_shutdown_before_any_shard_counts_checkpoint_once(monkeypatch):
    nodes = [f"tests/test_{index}.py::test_case_{index}" for index in range(150)]

    def run(root, tree, item, description, **kwargs):
        if "--collect-only" in item["argv"]:
            return dict(status="passed", reason="收集完成", output="\n".join(nodes),
                        timed_out=False, completed_cases=0, exit_code=0,
                        elapsed_seconds=0)
        raise AssertionError("取消后不应继续启动分片")

    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})
    monkeypatch.setattr(check_runner, "run", run)
    flags = {"cancelled": False}

    def event(title, detail):
        if title == "全量 pytest 分片":
            flags["cancelled"] = True

    entry = {"file": "pytest", "timeout": 1200}
    item = {
        "kind": "test", "timeout": 1200, "required_cases": 1, "full_suite": True,
        "argv": ["python", "-m", "pytest", "-v", "-r", "fE", "--color=no"],
    }
    with pytest.raises(checks.VerificationInterrupted, match="服务关闭中断"):
        checks.execute(
            ".", "tree", [(entry, item)], event=event, on_process=None,
            cancelled=lambda: flags["cancelled"], shutting_down=lambda: True,
            automatic=True, concurrency=4,
            resume={"pytest": {
                "checkpoint_tree": "tree",
                "passed_cases": ["tests/test_0.py::test_case_0"],
            }},
        )

    assert entry["status"] == "blocked" and entry["interrupted"] is True
    assert entry["passed_cases"] == ["tests/test_0.py::test_case_0"]
    assert entry["completed_cases"] == 1


def test_cancelled_result_is_interrupted_even_if_process_exit_looks_abnormal(monkeypatch):
    case = "tests/test_a.py::test_a"
    flags = {"cancelled": False}

    def run(root, tree, item, description, **kwargs):
        flags["cancelled"] = True
        return dict(
            status="blocked", reason="pytest 进程异常终止，退出码 -1。",
            output="", timed_out=False, abnormal_exit=True, interrupted=False,
            completed_cases=1, passed_cases=[case], exit_code=-1,
            elapsed_seconds=1, failures=[], skipped_cases=0,
        )

    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})
    monkeypatch.setattr(check_runner, "run", run)
    entry = {"file": "tests/test_a.py", "timeout": 600}
    item = {
        "kind": "test", "timeout": 600, "required_cases": 1,
        "argv": ["python", "-m", "pytest", "-v", "-r", "fE", case],
    }
    with pytest.raises(checks.VerificationInterrupted):
        checks.execute(
            ".", "tree", [(entry, item)], event=lambda *_: None,
            on_process=None, cancelled=lambda: flags["cancelled"],
            shutting_down=lambda: True, automatic=True,
        )

    assert entry["status"] == "blocked"
    assert entry["interrupted"] is True
    assert entry["abnormal_exit"] is False
    assert entry["passed_cases"] == [case]


def test_interruption_persists_partial_cases_before_raising(monkeypatch):
    started = threading.Event()
    cancelled = {"value": False}

    def run(root, tree, item, description, **kwargs):
        kwargs["case_progress"](["test.py::ok"])
        started.set()
        while not cancelled["value"]:
            time.sleep(0.01)
        return dict(
            status="blocked", reason="验证已停止，已终止整个进程树。",
            timed_out=False, abnormal_exit=False, interrupted=True,
            completed_cases=1, passed_cases=["test.py::ok"],
            exit_code=-1, output="", elapsed_seconds=0,
        )

    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})
    monkeypatch.setattr(check_runner, "run", run)
    entry = {"file": "test.py", "timeout": 600}
    item = {"kind": "test", "timeout": 600,
            "argv": ["python", "-m", "pytest", "-v", "./test.py"]}
    events = []
    outcome = {}

    def execute():
        try:
            checks.execute(
                ".", "tree", [(entry, item)],
                event=lambda title, detail: events.append((title, detail)),
                on_process=None, cancelled=lambda: cancelled["value"],
                automatic=True, concurrency=1,
            )
        except Exception as exc:
            outcome["error"] = exc

    thread = threading.Thread(target=execute)
    thread.start()
    try:
        assert started.wait(timeout=3)
        cancelled["value"] = True
        thread.join(timeout=5)
    finally:
        cancelled["value"] = True
        thread.join(timeout=5)

    assert not thread.is_alive()
    assert isinstance(outcome.get("error"), checks.VerificationInterrupted)
    assert entry["status"] == "blocked"
    assert entry["interrupted"] is True
    assert entry["completed_cases"] == 1
    assert entry["passed_cases"] == ["test.py::ok"]
    assert events


def test_interpreter_shutdown_saves_completed_and_resumable_checks(monkeypatch):
    class ShuttingDownPool:
        def __init__(self, *args, **kwargs):
            self.calls = 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def submit(self, function, *args):
            self.calls += 1
            if self.calls > 1:
                raise RuntimeError(
                    "cannot schedule new futures after interpreter shutdown"
                )
            future = Future()
            try:
                future.set_result(function(*args))
            except Exception as exc:
                future.set_exception(exc)
            return future

    def run(root, tree, item, description, **kwargs):
        if "--collect-only" in item["argv"]:
            return dict(status="passed", reason="收集完成", output="\n".join([
                "test_a.py::test_a", "test_b.py::test_b",
            ]), timed_out=False, completed_cases=0, exit_code=0, elapsed_seconds=0)
        return dict(status="passed", reason="通过", output="", timed_out=False,
                    completed_cases=1, passed_cases=["test_a.py::test_a"],
                    exit_code=0, elapsed_seconds=1)

    monkeypatch.setattr(checks, "ThreadPoolExecutor", ShuttingDownPool)
    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})
    monkeypatch.setattr(check_runner, "run", run)
    first = {"file": "test_a.py", "timeout": 600}
    second = {"file": "pytest", "timeout": 1200}
    jobs = [
        (first, {"kind": "test", "timeout": 600,
                 "argv": ["python", "-m", "pytest", "-v", "./test_a.py"]}),
        (second, {"kind": "test", "timeout": 1200, "full_suite": True,
                  "argv": ["python", "-m", "pytest", "-v"]}),
    ]
    with pytest.raises(checks.VerificationInterrupted, match="已保存断点"):
        checks.execute(
            ".", "tree", jobs, event=lambda *_: None, on_process=None,
            cancelled=lambda: False, automatic=True, concurrency=2,
            resume={"pytest": {
                "checkpoint_tree": "tree", "passed_cases": ["test_b.py::test_b"],
            }},
        )

    assert first["status"] == "passed"
    assert first["completed_cases"] == 1
    assert second["status"] == "blocked"
    assert second["interrupted"] is True
    assert second["passed_cases"] == ["test_b.py::test_b"]


def test_service_shutdown_keeps_checkpoint_and_reports_restartable_interrupt(monkeypatch):
    monkeypatch.setattr(checks.conflict_cache, "fingerprint", lambda root: None)
    monkeypatch.setattr(check_runner, "describe", lambda item: {})
    entry = {"file": "pytest", "timeout": 1200}
    item = {
        "kind": "test", "timeout": 1200, "full_suite": True,
        "argv": ["python", "-m", "pytest", "-v"],
    }
    with pytest.raises(checks.VerificationInterrupted, match="服务关闭中断"):
        checks.execute(
            ".", "tree", [(entry, item)], event=lambda *_: None, on_process=None,
            cancelled=lambda: True, shutting_down=lambda: True,
            automatic=True, concurrency=1,
            resume={"pytest": {
                "checkpoint_tree": "tree", "passed_cases": ["test.py::test_a"],
            }},
        )

    assert entry["status"] == "blocked"
    assert entry["interrupted"] is True
    assert entry["passed_cases"] == ["test.py::test_a"]
    assert "服务关闭中断" in entry["reason"]
    assert "已保存断点" in entry["reason"]


def test_pytest_shards_and_resume_args_stay_below_windows_command_limit():
    long_nodes = [
        f"backend/tests/test_module_{index}.py::test_case_" + "x" * 160
        for index in range(100)
    ]
    chunks = checks._pytest_shards(long_nodes)
    assert len(chunks) > 1
    assert [node for chunk in chunks for node in chunk] == long_nodes
    assert all(
        len(chunk) <= checks.PYTEST_SHARD_CASES
        and sum(len(node) + 3 for node in chunk) <= checks.PYTEST_SHARD_CHARS
        for chunk in chunks
    )

    item = {"argv": ["python", "-m", "pytest", "-v", "./test.py"]}
    argv, preserved = checks._resume_item(item, long_nodes)
    assert 0 < preserved < len(long_nodes)
    assert sum(len(argument) + 3 for argument in argv) <= checks.PYTEST_ARGS_CHARS


def test_shard_resume_keeps_cases_with_common_prefix():
    item = {"argv": ["python", "-m", "pytest", "-v", "t.py::test_a", "t.py::test_ab"],
            "shard_index": 1}
    remaining, count = checks._resume_item(item, ["t.py::test_a"])
    assert count == 1
    assert remaining["argv"] == ["python", "-m", "pytest", "-v", "t.py::test_ab"]
