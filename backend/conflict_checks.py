"""Bounded, per-PR validation. Only the caller updates the report and SQLite."""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextvars import copy_context
import json
from queue import SimpleQueue
from threading import Event
import time

import check_runner
import conflict_cache


CONFIG = ".flowpilot/conflict-tests.json"
DEFAULTS = {"frontend": 120, "backend": 600, "suite": 1200}


def budgets(content):
    overrides = json.loads(content)
    if (not isinstance(overrides, dict) or overrides.keys() - DEFAULTS.keys()
            or any(type(v) is not int or not 1 <= v <= 86400 for v in overrides.values())):
        raise ValueError(f"{CONFIG} 仅接受 frontend、backend、suite 的整数秒数（1–86400）。")
    return DEFAULTS | overrides


def _snapshot(result, timeout):
    return {"timeout": timeout, "status": result["status"], "reason": result["reason"],
            "timed_out": result.get("timed_out", False),
            "elapsed_seconds": result.get("elapsed_seconds", 0),
            "completed_cases": result.get("completed_cases", 0),
            "output": result.get("output", "")[-4000:]}


def execute(root, tree, jobs, *, event, on_process, cancelled, automatic):
    if not jobs:
        return {}
    fingerprint = conflict_cache.fingerprint(root)
    updates = SimpleQueue()
    successes = []
    stop = Event()

    def interrupted():
        return stop.is_set() or cancelled()

    def run(index, item):
        def publish(title="", **fields):
            updates.put((index, title, fields))

        description = check_runner.describe(item)
        key = conflict_cache.key(root, tree, item, description, fingerprint)
        result = conflict_cache.get(key) if key else None
        if result:
            return result, key, True
        attempts = []
        for attempt in (1, 2):
            if cancelled():
                raise RuntimeError("用户已取消执行。")
            timeout = item["timeout"] * attempt
            start = time.monotonic()
            publish("运行测试" if attempt == 1 else "超时，放宽预算重试",
                    attempt=attempt, attempts=list(attempts), timeout=timeout,
                    elapsed_seconds=0, completed_cases=0, output="", status="running")

            def progress(count, output):
                publish(elapsed_seconds=round(time.monotonic() - start, 1),
                        completed_cases=count, output=output[-4000:])

            result = check_runner.run(root, tree, dict(item, timeout=timeout), description,
                                      on_process=on_process, progress=progress, cancelled=interrupted)
            attempts.append(_snapshot(result, timeout))
            if result["status"] == "passed":
                attempts[-1].pop("output", None)
            if not result.get("timed_out"):
                break
        publish(attempts=attempts)
        return result, key, False

    def drain():
        while not updates.empty():
            index, title, fields = updates.get()
            entry = jobs[index][0]
            entry.update(fields)
            event(title, f"{entry['file']} · {entry['timeout']} 秒")

    # Submit only free slots so a failure cannot start another wave of checks.
    pending = {}
    results = {}
    cursor = 0
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="conflict-test") as pool:
        while pending or (not stop.is_set() and cursor < len(jobs)):
            if cancelled():
                raise RuntimeError("用户已取消执行。")
            while not stop.is_set() and cursor < len(jobs) and len(pending) < 2:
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
                results[entry["file"]] = result
                entry.update(_snapshot(result, entry.get("timeout", item["timeout"])), cached=cached)
                if entry["timed_out"]:
                    entry.update(status="blocked", reason="放宽预算后仍超时，需人工确认。")
                elif result.get("no_tests") and not automatic:
                    entry["status"] = "skipped"
                elif entry["status"] == "passed":
                    entry.pop("output", None)
                    if not cached and key:
                        successes.append((key, result))
                if automatic and entry["status"] != "passed":
                    stop.set()
                event("验证结果复用" if cached else "测试结束", entry["file"] + " · " + entry["reason"])
    for entry, _ in jobs[cursor:]:
        entry.update(status="skipped", reason="前序检查未通过，未启动。")
    if cancelled():
        raise RuntimeError("用户已取消执行。")
    if fingerprint is not None and (successes or any(e.get("cached") for e, _ in jobs)):
        if conflict_cache.fingerprint(root) != fingerprint:
            for entry, _ in jobs:
                if entry["status"] == "passed":
                    entry.update(status="blocked", reason="验证期间依赖或运行时发生变化，需重新验证。")
        else:
            for key, result in successes:
                conflict_cache.put(key, result)
    return results
