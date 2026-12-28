"""Bounded, per-PR validation. Only the caller updates the report and SQLite."""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextvars import copy_context
import json
from pathlib import Path
from queue import SimpleQueue
import re
import threading
import time

import check_runner
import conflict_cache


CONFIG = ".flowpilot/conflict-tests.json"
DEFAULTS = {"frontend": 120, "backend": 600, "suite": 1200, "concurrency": 4}
INCOMPLETE_EXIT_KINDS = ("timeout", "crash", "process_terminated", "cancelled")


def budgets(content):
    overrides = json.loads(content)
    if (not isinstance(overrides, dict) or overrides.keys() - DEFAULTS.keys()
            or any(type(v) is not int for v in overrides.values())
            or any(not 1 <= v <= (8 if key == "concurrency" else 86400)
                   for key, v in overrides.items())):
        raise ValueError(
            f"{CONFIG} 仅接受 frontend、backend、suite 的整数秒数（1–86400），"
            "以及 concurrency 整数（1–8）。"
        )
    return DEFAULTS | overrides


def _snapshot(result, timeout):
    return {"timeout": timeout, "status": result["status"], "reason": result["reason"],
            "timed_out": result.get("timed_out", False),
            "elapsed_seconds": result.get("elapsed_seconds", 0),
            "completed_cases": result.get("completed_cases", 0),
            "exit_code": result.get("exit_code"), "runtime": result.get("runtime", {}),
            "exit_kind": result.get("exit_kind") or "unknown",
            "passed_cases": list(result.get("passed_cases") or []),
            "skipped_cases": result.get("skipped_cases", 0),
            "shards": result.get("shards") or [],
            "output": check_runner._redact(result.get("output", ""))[-4000:]}


def _pytest_command(item):
    argv = item.get("argv") or []
    if not argv:
        return False
    program = Path(str(argv[0])).stem.lower()
    return program in {"pytest", "py.test"} or (
        program.startswith("python") and argv[1:3] == ["-m", "pytest"]
    )


def _node_test_command(item):
    argv = item.get("argv") or []
    return bool(
        argv and Path(str(argv[0])).name.lower().startswith("node")
        and "--test" in argv
    )


def _resume_item(item, passed_cases):
    if not passed_cases:
        return item, 0
    argv = list(item["argv"])
    if _pytest_command(item):
        argv.extend(f"--deselect={case}" for case in passed_cases)
    elif _node_test_command(item):
        pattern = "^(?:" + "|".join(re.escape(case) for case in passed_cases) + ")$"
        argv.insert(-1, f"--test-skip-pattern={pattern}")
    else:
        return item, 0
    return dict(item, argv=argv), len(passed_cases)


def _case_ids(values):
    return list(dict.fromkeys(str(case) for case in (values or []) if case))


def remaining_cases(entry):
    cases = entry.get("cases") or []
    passed = set(entry.get("passed_cases") or [])
    status = entry.get("status")
    if status == "passed" and not entry.get("timed_out"):
        return []
    remaining = [
        case.get("id") or case.get("name") or ""
        for case in cases
        if (case.get("id") not in passed
            and case.get("name") not in passed
            and case.get("status") not in ("passed", "deferred"))
    ]
    if (len(cases) == 1 and cases[0].get("whole_file")
            and str(cases[0].get("id") or "").startswith("suite::")):
        count = int(entry.get("completed_cases") or len(passed) or 0)
        return [f"完整测试套件剩余用例（已通过 {count} 个）"]
    if cases:
        return remaining
    if status in ("failed", "blocked", "running") or entry.get("timed_out"):
        return ["完整测试套件尚未完成"]
    return []


def _aggregate_exit_kind(results, status):
    kinds = {
        str(result.get("exit_kind") or "")
        for result in results
    }
    for kind in INCOMPLETE_EXIT_KINDS:
        if kind == "timeout":
            if any(result.get("timed_out") for result in results):
                return kind
        elif kind in kinds:
            return kind
    if status == "passed":
        return "checkpoint_complete" if "checkpoint_complete" in kinds else "success"
    if status == "failed":
        return (
            "assertion_or_test_failure"
            if "assertion_or_test_failure" in kinds else
            "command_failed"
        )
    if status == "blocked":
        return (
            "success"
            if kinds and kinds <= {"success", "checkpoint_complete"}
            else "environment"
        )
    return "unknown"


def _representative_result(results, exit_kind, status):
    if not results:
        return {}
    for result in results:
        if exit_kind == "timeout" and result.get("timed_out"):
            return result
        if result.get("exit_kind") == exit_kind:
            return result
    for wanted in (status, "failed", "blocked"):
        for result in results:
            if result.get("status") == wanted:
                return result
    return results[0]


@check_runner.share_export()
def execute(root, tree, jobs, *, event, on_process, cancelled, automatic, concurrency=4):
    if not jobs:
        return {}
    if type(concurrency) is not int or not 1 <= concurrency <= 8:
        raise ValueError("测试并发上限必须是 1–8 的整数。")
    fingerprint = conflict_cache.fingerprint(root)
    updates = SimpleQueue()
    successes = []
    success_lock = threading.Lock()

    def execute_unit(item, passed_cases, publish):
        description = check_runner.describe(item)
        key = conflict_cache.key(root, tree, item, description, fingerprint)
        cached = conflict_cache.get(key) if key else None
        if cached:
            return cached, key, True
        attempts = []
        passed_cases = _case_ids(passed_cases)
        environment_retry = ""
        result = None
        for attempt in (1, 2):
            if cancelled():
                raise RuntimeError("用户已取消执行。")
            timeout = item["timeout"] * (1 if environment_retry else attempt)
            attempt_item, preserved = _resume_item(item, passed_cases)
            start = time.monotonic()
            publish(
                "运行测试" if attempt == 1 else
                f"{environment_retry}，重建隔离副本并复测" if environment_retry else
                "超时，放宽预算续跑未完成用例",
                attempt=attempt, attempts=list(attempts), timeout=timeout,
                elapsed_seconds=0, completed_cases=preserved, output="",
                status="running", passed_cases=list(passed_cases),
            )
            live_cases = list(passed_cases)

            def progress(count, output):
                publish(
                    elapsed_seconds=round(time.monotonic() - start, 1),
                    completed_cases=max(preserved + count, len(live_cases)),
                    output=output[-4000:], passed_cases=list(live_cases),
                )

            def case_progress(cases):
                nonlocal live_cases
                live_cases = _case_ids([
                    *live_cases, *(cases or []),
                ])
                publish(
                    elapsed_seconds=round(time.monotonic() - start, 1),
                    completed_cases=max(preserved + len(live_cases), len(live_cases)),
                    passed_cases=list(live_cases),
                )

            result = check_runner.run(
                root, tree, dict(attempt_item, timeout=timeout), description,
                on_process=on_process, progress=progress, case_progress=case_progress,
                cancelled=cancelled,
            )
            result = dict(result)
            merged_passed = _case_ids([
                *passed_cases, *(result.get("passed_cases") or []),
            ])
            result["passed_cases"] = merged_passed
            result["completed_cases"] = max(
                preserved + int(result.get("completed_cases") or 0),
                len(merged_passed),
            )
            if (preserved and _pytest_command(item)
                    and result.get("exit_code") == 5 and result.get("no_tests")):
                result.update(
                    status="passed",
                    no_tests=False,
                    exit_kind="checkpoint_complete",
                    reason=(
                        f"续跑未发现剩余用例，复用前次通过 {preserved} 个"
                        "（pytest 因全部用例已取消选择而返回 5）。"
                    ),
                )
            if (preserved and result.get("status") == "passed"
                    and result.get("exit_kind") != "checkpoint_complete"):
                result["reason"] = (
                    f"测试通过 {result['completed_cases']} 个用例"
                    f"（续跑复用前次 {preserved} 个）。"
                )
            attempts.append(_snapshot(result, timeout))
            if result["status"] == "passed":
                attempts[-1].pop("output", None)
            if attempt == 1 and result["status"] == "blocked" and not result.get("timed_out"):
                environment_retry = check_runner.environment_problem(
                    result.get("output", "") + "\n" + result.get("reason", ""),
                )
                if environment_retry:
                    continue
            if (item.get("required_cases") and result.get("timed_out")
                    and not result.get("passed_cases") and not result.get("completed_cases")
                    and timeout >= 120):
                break
            if (not result.get("timed_out") or result.get("skipped_cases")
                    or (item.get("required_cases") and not _pytest_command(item)
                        and not _node_test_command(item))):
                break
            passed_cases = merged_passed
        result = dict(result or {})
        result["attempts"] = attempts
        publish(attempts=attempts, passed_cases=result.get("passed_cases") or [])
        if (key and not cached and result.get("status") == "passed"
                and not result.get("skipped_cases")):
            with success_lock:
                successes.append((key, result))
        return result, key, False

    def sharded(index, item, publish):
        shard_files = [
            list(shard) for shard in (item.get("shard_files") or []) if shard
        ]
        if len(shard_files) < 2 or not _pytest_command(item):
            return None
        base_argv = list(item["argv"])
        initial = list(jobs[index][0].get("passed_cases") or [])
        progress = {
            "completed_cases": 0,
            "passed_cases": [],
            "output": "",
            "elapsed_seconds": 0,
            "status": "running",
        }
        shard_progress = {}
        lock = threading.Lock()
        shard_outcomes = [None] * len(shard_files)

        def child_publish(shard_index):
            def publish_child(title="", **fields):
                with lock:
                    current = shard_progress.setdefault(shard_index, {
                        "completed_cases": 0,
                        "passed_cases": [],
                        "elapsed_seconds": 0,
                        "timeout": 0,
                    })
                    if "completed_cases" in fields:
                        current["completed_cases"] = max(
                            int(current.get("completed_cases") or 0),
                            int(fields["completed_cases"] or 0),
                        )
                    if fields.get("passed_cases"):
                        current["passed_cases"] = _case_ids([
                            *current.get("passed_cases", []), *fields["passed_cases"],
                        ])
                    if fields.get("elapsed_seconds") is not None:
                        current["elapsed_seconds"] = max(
                            float(current.get("elapsed_seconds") or 0),
                            float(fields["elapsed_seconds"] or 0),
                        )
                    if fields.get("timeout"):
                        current["timeout"] = max(
                            int(current.get("timeout") or 0),
                            int(fields["timeout"] or 0),
                        )
                    progress["completed_cases"] = sum(
                        int(value.get("completed_cases") or 0)
                        for value in shard_progress.values()
                    )
                    progress["passed_cases"] = _case_ids([
                        case
                        for value in shard_progress.values()
                        for case in (value.get("passed_cases") or [])
                    ])
                    progress["elapsed_seconds"] = max(
                        (float(value.get("elapsed_seconds") or 0)
                         for value in shard_progress.values()),
                        default=0,
                    )
                    progress["timeout"] = max(
                        (int(value.get("timeout") or 0)
                         for value in shard_progress.values()),
                        default=0,
                    ) or progress.get("timeout", 0)
                    if fields.get("output"):
                        progress["output"] = fields["output"][-4000:]
                    snapshot = dict(progress)
                publish(title or "运行完整测试分片", **snapshot)
            return publish_child

        def run_shard(shard_index, files):
            shard_item = dict(item)
            shard_item.pop("shard_files", None)
            shard_item["argv"] = [*base_argv, *[f"./{name}" for name in files]]
            shard_item["required_cases"] = max(1, len(files))
            passed = [
                case for case in initial
                if any(case.startswith(name + "::") for name in files)
            ]
            result, key, cached = execute_unit(
                shard_item, passed, child_publish(shard_index),
            )
            return shard_index, result, key, cached

        workers = max(1, min(
            len(shard_files),
            max(1, concurrency - max(0, len(jobs) - 1)),
        ))
        with ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="conflict-shard") as pool:
            futures = [
                pool.submit(copy_context().run, run_shard, index, files)
                for index, files in enumerate(shard_files)
            ]
            for future in futures:
                shard_index, result, key, cached = future.result()
                shard_outcomes[shard_index] = (result, key, cached)
        results = [outcome[0] for outcome in shard_outcomes if outcome]
        keys = [(outcome[1], outcome[2]) for outcome in shard_outcomes if outcome]
        if any(result.get("status") == "failed" for result in results):
            status = "failed"
        elif any(
                result.get("status") != "passed"
                or result.get("skipped_cases") or result.get("no_tests")
                for result in results):
            status = "blocked"
        else:
            status = "passed"
        passed_cases = _case_ids([
            case for result in results for case in (result.get("passed_cases") or [])
        ])
        outputs = []
        for number, result in enumerate(results, 1):
            text = check_runner._redact(result.get("output") or "").strip()
            if text:
                outputs.append(f"[分片 {number}]\n{text}")
        exit_kind = _aggregate_exit_kind(results, status)
        representative = _representative_result(results, exit_kind, status)
        skipped_cases = sum(int(result.get("skipped_cases") or 0) for result in results)
        if status == "passed":
            reason = (
                f"完整测试通过 {sum(int(result.get('completed_cases') or 0) for result in results)}"
                f" 个用例（并行分片 {len(results)}）。"
            )
        elif skipped_cases:
            reason = f"完整测试存在 {skipped_cases} 个跳过用例，不能判定通过。"
        else:
            reason = next((
                result.get("reason") for result in results
                if result.get("status") == "failed"
            ), "") or next((
                result.get("reason") for result in results
                if result.get("status") != "passed"
            ), "完整测试未通过。")
        merged = {
            "status": status,
            "reason": reason,
            "output": "\n\n".join(outputs)[-16000:],
            "timed_out": any(result.get("timed_out") for result in results),
            "completed_cases": sum(int(result.get("completed_cases") or 0) for result in results),
            "elapsed_seconds": max((result.get("elapsed_seconds") or 0 for result in results), default=0),
            "exit_code": representative.get("exit_code"),
            "exit_kind": exit_kind,
            "runtime": next((result.get("runtime") for result in results if result.get("runtime")), {}),
            "failures": [
                failure for result in results for failure in (result.get("failures") or [])
            ],
            "no_tests": any(result.get("no_tests") for result in results),
            "passed_cases": passed_cases,
            "skipped_cases": sum(int(result.get("skipped_cases") or 0) for result in results),
            "shards": [
                {
                    "index": number,
                    "status": result.get("status"),
                    "reason": result.get("reason"),
                    "exit_code": result.get("exit_code"),
                    "exit_kind": result.get("exit_kind") or "unknown",
                    "timed_out": bool(result.get("timed_out")),
                    "elapsed_seconds": result.get("elapsed_seconds") or 0,
                    "completed_cases": result.get("completed_cases") or 0,
                    "passed_cases": result.get("passed_cases") or [],
                    "remaining_cases": (
                        [] if result.get("status") == "passed"
                        else ["分片内仍有未完成用例"]
                    ),
                }
                for number, result in enumerate(results, 1)
            ],
        }
        cached = bool(keys) and all(shard_cached for _key, shard_cached in keys)
        return merged, keys, cached

    def run(index, item):
        def publish(title="", **fields):
            updates.put((index, title, fields))

        passed = list(jobs[index][0].get("passed_cases") or [])
        if item.get("shard_files"):
            result, _keys, cached = sharded(index, item, publish)
            return result, None, cached
        description = check_runner.describe(item)
        key = conflict_cache.key(root, tree, item, description, fingerprint)
        result = conflict_cache.get(key) if key else None
        if result:
            return result, key, True
        result, key, cached = execute_unit(item, passed, publish)
        return result, key, cached

    def drain():
        while not updates.empty():
            index, title, fields = updates.get()
            entry = jobs[index][0]
            entry.update(fields)
            entry["remaining_cases"] = remaining_cases(entry)
            event(title, f"{entry['file']} · {entry['timeout']} 秒")

    # Submit only free slots while preserving all selected checks in the plan.
    pending = {}
    results = {}
    cursor = 0
    with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="conflict-test") as pool:
        while pending or cursor < len(jobs):
            if cancelled():
                raise RuntimeError("用户已取消执行。")
            while cursor < len(jobs) and len(pending) < concurrency:
                entry, item = jobs[cursor]
                future = pool.submit(copy_context().run, run, cursor, item)
                pending[future] = cursor
                cursor += 1
            done, _ = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
            drain()
            for future in done:
                index = pending.pop(future)
                entry, item = jobs[index]
                result, key, cached = future.result()
                result = dict(result)
                if result.get("timed_out"):
                    reason = "放宽预算后仍超时，需人工确认。"
                    if item.get("required_cases"):
                        reason = "测试超时，已保留执行记录，等待对照基线并排查。"
                    result.update(status="blocked", reason=reason)
                elif result.get("skipped_cases") and result.get("status") == "passed":
                    result.update(
                        status="blocked",
                        reason=(
                            f"测试有 {result['skipped_cases']} 个用例被跳过，"
                            "不能判定通过。"
                        ),
                    )
                entry.update(
                    _snapshot(result, entry.get("timeout", item["timeout"])),
                    cached=cached,
                )
                entry["remaining_cases"] = remaining_cases(entry)
                results[entry["file"]] = result
                if entry["status"] == "passed":
                    entry.pop("output", None)
                    entry["remaining_cases"] = []
                event("验证结果复用" if cached else "测试结束", entry["file"] + " · " + entry["reason"])
    for entry, _ in jobs[cursor:]:
        entry.update(status="skipped", reason="前序检查未通过，未启动。")
        entry["remaining_cases"] = remaining_cases(entry)
    if cancelled():
        raise RuntimeError("用户已取消执行。")
    if fingerprint is not None and (successes or any(e.get("cached") for e, _ in jobs)):
        if conflict_cache.fingerprint(root) != fingerprint:
            for entry, _ in jobs:
                if entry["status"] == "passed":
                    entry.update(status="blocked", reason="验证期间依赖或运行时发生变化，需重新验证。")
                    results[entry["file"]] = dict(results[entry["file"]], status="blocked", reason=entry["reason"])
        else:
            for key, result in successes:
                conflict_cache.put(key, result)
    return results
