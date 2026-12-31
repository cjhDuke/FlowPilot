"""Bounded, per-PR validation. Only the caller updates the report and SQLite."""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextvars import copy_context
import json
import math
from pathlib import Path
from queue import SimpleQueue
import re
import time

import check_runner
import conflict_cache


CONFIG = ".flowpilot/conflict-tests.json"
DEFAULTS = {"frontend": 120, "backend": 600, "suite": 1200, "concurrency": 4}
MAX_ATTEMPTS = 10
PYTEST_SHARD_CASES = 100
PYTEST_SHARD_CHARS = 6000
PYTEST_ARGS_CHARS = 16000
PYTEST_CASE_SECONDS = 6


class VerificationInterrupted(RuntimeError):
    """Validation stopped before completion; the caller keeps the checkpoint."""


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
    return {"timeout": timeout, "status": result.get("status", "blocked"),
            "reason": result.get("reason", ""),
            "timed_out": result.get("timed_out", False),
            "abnormal_exit": bool(result.get("abnormal_exit")),
            "interrupted": bool(result.get("interrupted")),
            "elapsed_seconds": result.get("elapsed_seconds", 0),
            "completed_cases": result.get("completed_cases", 0),
            "exit_code": result.get("exit_code"), "runtime": result.get("runtime", {}),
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


def _resume_item(item, passed_cases, max_chars=PYTEST_ARGS_CHARS):
    if not passed_cases:
        return item, 0
    argv = list(item["argv"])
    if _pytest_command(item):
        if item.get("shard_index"):
            # Each selector is a collected node ID. --deselect matches prefixes.
            done = set(passed_cases)
            remaining = [arg for arg in argv if arg not in done]
            if any("::" in arg for arg in remaining):
                return dict(item, argv=remaining), len(argv) - len(remaining)
        used = sum(len(str(arg)) + 3 for arg in argv)
        added = 0
        for case in passed_cases:
            option = f"--deselect={case}"
            if used + len(option) + 3 > max_chars:
                break
            argv.append(option)
            used += len(option) + 3
            added += 1
        return dict(item, argv=argv), added
    elif _node_test_command(item):
        pattern = "^(?:" + "|".join(re.escape(case) for case in passed_cases) + ")$"
        argv.insert(-1, f"--test-skip-pattern={pattern}")
    else:
        return item, 0
    return dict(item, argv=argv), len(passed_cases)


def _checkpoint_passed(checkpoint):
    if not isinstance(checkpoint, dict):
        return []
    return list(dict.fromkeys(
        case for case in (checkpoint.get("passed_cases") or [])
        if isinstance(case, str) and case
    ))


def _valid_checkpoint(checkpoint, tree, fingerprint):
    if not _checkpoint_passed(checkpoint):
        return None
    if checkpoint.get("checkpoint_tree") and checkpoint["checkpoint_tree"] != tree:
        return None
    recorded = checkpoint.get("checkpoint_fingerprint")
    if fingerprint is not None and recorded and recorded != fingerprint:
        return None
    return checkpoint


def _all_selected_cases_done(item, passed_cases):
    if not _pytest_command(item):
        return False
    selected = [
        arg for arg in (item.get("argv") or [])
        if "::" in arg and not str(arg).startswith("-")
    ]
    return bool(selected) and all(
        any(case == selector or case.startswith(selector + "[")
            or case.startswith(selector + "::")
            for case in passed_cases)
        for selector in selected
    )


def _pytest_nodeids(output):
    nodes = []
    seen = set()
    for raw in output.splitlines():
        line = re.sub(r"\x1b\[[0-9;]*m", "", raw).strip()
        if "::" not in line or line.startswith(("FAILED ", "ERROR ", "WARNING ")):
            continue
        match = re.match(r"^(.+?\.py::.+)$", line)
        if not match:
            continue
        node = match.group(1).strip()
        if node not in seen:
            seen.add(node)
            nodes.append(node)
    return nodes


def _shard_timeout(base_timeout, total_cases, shard_count, concurrency):
    parallel = max(1, min(concurrency, shard_count))
    total_budget = max(
        base_timeout,
        math.ceil(total_cases * PYTEST_CASE_SECONDS / parallel),
    )
    return max(120, math.ceil(total_budget * parallel / shard_count))


def _pytest_shards(nodes):
    chunks = []
    current = []
    size = 0
    for node in nodes:
        extra = len(node) + 3
        if current and (
                len(current) >= PYTEST_SHARD_CASES
                or size + extra > PYTEST_SHARD_CHARS):
            chunks.append(current)
            current, size = [], 0
        current.append(node)
        size += extra
    if current:
        chunks.append(current)
    return chunks


def _aggregate_attempts(unit_results):
    count = max((len(result.get("attempts") or []) for result in unit_results), default=0)
    aggregated = []
    for index in range(count):
        attempts = [
            result["attempts"][index]
            for result in unit_results
            if index < len(result.get("attempts") or [])
        ]
        if not attempts:
            continue
        statuses = [attempt.get("status") for attempt in attempts]
        status = ("failed" if "failed" in statuses else
                  "blocked" if "blocked" in statuses else "passed")
        outputs = [
            attempt.get("output", "") for attempt in attempts
            if attempt.get("status") != "passed" and attempt.get("output")
        ]
        nonzero = [
            attempt.get("exit_code") for attempt in attempts
            if attempt.get("exit_code") not in (None, 0)
        ]
        abnormal_codes = [
            attempt.get("exit_code") for attempt in attempts
            if attempt.get("abnormal_exit")
            and attempt.get("exit_code") not in (None, 0)
        ]
        aggregated.append({
            "timeout": max((int(attempt.get("timeout") or 0) for attempt in attempts), default=0),
            "status": status,
            "reason": next((
                attempt.get("reason", "") for attempt in attempts
                if attempt.get("status") != "passed"
            ), "通过"),
            "timed_out": any(attempt.get("timed_out") for attempt in attempts),
            "abnormal_exit": any(attempt.get("abnormal_exit") for attempt in attempts),
            "interrupted": any(attempt.get("interrupted") for attempt in attempts),
            "elapsed_seconds": max((attempt.get("elapsed_seconds", 0) for attempt in attempts), default=0),
            "completed_cases": sum(int(attempt.get("completed_cases") or 0) for attempt in attempts),
            "exit_code": abnormal_codes[0] if abnormal_codes else nonzero[0] if nonzero else next(
                (attempt.get("exit_code") for attempt in attempts), None),
            "output": "\n".join(outputs),
        })
    return aggregated


def _aggregate_result(unit_results, preserve, concurrency, item, tree, fingerprint):
    preserve = list(dict.fromkeys(preserve or []))
    statuses = [result.get("status") for result in unit_results]
    status = ("failed" if "failed" in statuses else
              "passed" if statuses and all(value == "passed" for value in statuses) else
              "blocked")
    passed = list(dict.fromkeys([
        *preserve,
        *(case for result in unit_results for case in (result.get("passed_cases") or [])),
    ]))
    completed = len(preserve) + sum(int(result.get("completed_cases") or 0) for result in unit_results)
    timed_out = any(result.get("timed_out") for result in unit_results)
    abnormal_exit = any(result.get("abnormal_exit") for result in unit_results)
    interrupted = any(result.get("interrupted") for result in unit_results)
    nonzero = [
        result.get("exit_code") for result in unit_results
        if result.get("exit_code") not in (None, 0)
    ]
    abnormal_codes = [
        result.get("exit_code") for result in unit_results
        if result.get("abnormal_exit")
        and result.get("exit_code") not in (None, 0)
    ]
    exit_code = 0 if status == "passed" else (
        abnormal_codes[0] if abnormal_codes else nonzero[0] if nonzero else next(
            (result.get("exit_code") for result in unit_results), None)
    )
    non_passed_output = "\n".join(
        result.get("output", "") for result in unit_results
        if result.get("status") != "passed" and result.get("output")
    )
    output = non_passed_output or (
        unit_results[-1].get("output", "") if unit_results else ""
    )
    if status == "passed":
        reason = f"测试通过 {completed} 个用例。"
        if preserve:
            reason = f"测试通过 {completed} 个用例（续跑复用前次 {len(preserve)} 个）。"
    elif status == "failed":
        reason = next((
            result.get("reason", "") for result in unit_results
            if result.get("status") == "failed"
        ), "检查命令退出码非零。")
    elif abnormal_exit:
        base = next((
            result.get("reason", "") for result in unit_results
            if result.get("abnormal_exit")
        ), "测试进程异常终止。")
        base = base.split(" 已保留", 1)[0]
        reason = f"{base} 已保留 {len(passed)} 个已通过用例，自动续跑后仍异常终止。"
    elif timed_out:
        reason = "放宽预算后仍超时，需人工确认。"
        if passed:
            reason = f"测试超时，已保留 {len(passed)} 个已通过用例，等待继续验证。"
    elif interrupted:
        reason = next((
            result.get("reason", "") for result in unit_results
            if result.get("interrupted") and result.get("reason")
        ), "验证已停止，已保留已通过用例，重启后可继续。")
    else:
        reason = next((
            result.get("reason", "") for result in unit_results
            if result.get("status") != "passed"
        ), "测试受阻。")
    parallel = max(1, min(concurrency, max(1, len(unit_results))))
    elapsed = round(
        sum(float(result.get("elapsed_seconds") or 0) for result in unit_results) / parallel,
        2,
    )
    return {
        "status": status,
        "reason": reason,
        "timed_out": timed_out,
        "abnormal_exit": abnormal_exit,
        "interrupted": interrupted,
        "elapsed_seconds": elapsed,
        "completed_cases": completed,
        "exit_code": exit_code,
        "output": output,
        "failures": [
            failure for result in unit_results
            for failure in (result.get("failures") or [])
        ],
        "no_tests": bool(unit_results) and all(result.get("no_tests") for result in unit_results),
        "passed_cases": passed,
        "skipped_cases": sum(int(result.get("skipped_cases") or 0) for result in unit_results),
        "runtime": next((result.get("runtime") for result in unit_results
                         if result.get("runtime")), {}),
        "attempts": _aggregate_attempts(unit_results),
        "shard_count": len(unit_results),
        "shards": [{
            "index": index + 1,
            "status": result.get("status"),
            "timed_out": bool(result.get("timed_out")),
            "abnormal_exit": bool(result.get("abnormal_exit")),
            "completed_cases": result.get("completed_cases", 0),
            "exit_code": result.get("exit_code"),
        } for index, result in enumerate(unit_results)],
        "checkpoint_tree": tree,
        "checkpoint_fingerprint": fingerprint,
    }


def _expand_full_pytest(root, tree, item, checkpoint, *, on_process, cancelled, concurrency):
    """Collect node ids once and run them in bounded, resumable pytest shards."""
    passed = _checkpoint_passed(checkpoint)
    if cancelled():
        return [], passed, dict(
            item, status="blocked", interrupted=True,
            reason="验证已停止，已保留已通过用例，重启后可继续。",
            passed_cases=list(passed), completed_cases=len(passed),
        )
    base = [arg for arg in item["argv"] if arg != "-v"]
    collect = dict(
        item,
        argv=[*base, "--collect-only", "-q", "--disable-warnings"],
        kind="check",
        timeout=max(60, min(int(item.get("timeout") or 120), 300)),
    )
    collected = check_runner.run(
        root, tree, collect, check_runner.describe(collect),
        on_process=on_process, cancelled=cancelled,
        output_limit=4 * 1024 * 1024,
    )
    if cancelled():
        return [], passed, dict(
            collected, status="blocked", interrupted=True,
            reason="验证已停止，已保留已通过用例，重启后可继续。",
        )
    if collected.get("status") != "passed":
        return [], passed, dict(
            collected, status="blocked", no_tests=False,
            passed_cases=list(passed),
            completed_cases=len(passed),
            reason="收集全量 pytest 用例失败：" + str(collected.get("reason") or "检查未成功。"),
        )
    nodes = _pytest_nodeids(collected.get("output", ""))
    if not nodes:
        return [item], [], None
    known = set(nodes)
    preserve = [case for case in passed if case in known]
    passed_set = set(preserve)
    remaining = [case for case in nodes if case not in passed_set]
    if not remaining:
        return [], preserve, {
            "status": "passed",
            "reason": f"测试通过 {len(preserve)} 个用例（续跑复用前次 {len(preserve)} 个）。",
            "timed_out": False,
            "abnormal_exit": False,
            "interrupted": False,
            "elapsed_seconds": 0,
            "completed_cases": len(preserve),
            "exit_code": 0,
            "output": f"{len(preserve)} passed (resumed)\n",
            "failures": [],
            "no_tests": False,
            "passed_cases": preserve,
            "skipped_cases": 0,
            "runtime": collected.get("runtime", {}),
            "attempts": [],
        }
    chunks = _pytest_shards(remaining)
    timeout = max(
        _shard_timeout(item["timeout"], len(remaining), len(chunks), concurrency),
        max(len(chunk) for chunk in chunks) * PYTEST_CASE_SECONDS,
    )
    shards = [
        dict(
            item,
            argv=[*item["argv"], *chunk],
            timeout=timeout,
            shard_index=index + 1,
            shard_count=len(chunks),
            required_cases=0,
        )
        for index, chunk in enumerate(chunks)
    ]
    return shards, preserve, None


@check_runner.share_export()
def execute(root, tree, jobs, *, event, on_process, cancelled, automatic,
            concurrency=4, resume=None, shutting_down=None):
    if not jobs:
        return {}
    if type(concurrency) is not int or not 1 <= concurrency <= 8:
        raise ValueError("测试并发上限必须是 1–8 的整数。")
    fingerprint = conflict_cache.fingerprint(root)
    resume = resume or {}
    updates = SimpleQueue()
    successes = []
    results = {}
    job_states = []
    unit_list = []

    def stop_reason_text():
        if shutting_down and shutting_down():
            return "验证因服务关闭中断，已保存断点，重启后可继续。"
        return "用户已取消执行。"

    def publish(job_index, unit_index, title="", **fields):
        updates.put((job_index, unit_index, title, fields))

    def run_unit(unit):
        job_index, unit_index = unit["job_index"], unit["unit_index"]
        if unit.get("cached") is not None:
            return dict(unit["cached"]), unit.get("key"), True
        if unit.get("preset") is not None:
            return dict(unit["preset"]), None, False
        item = unit["item"]
        description = unit["description"]
        checkpoint = unit.get("checkpoint")
        passed_cases = _checkpoint_passed(checkpoint)
        attempts = []
        environment_retry = ""

        def interrupted_result(reason):
            return {
                "status": "blocked", "reason": reason, "timed_out": False,
                "abnormal_exit": False, "interrupted": True,
                "elapsed_seconds": 0, "completed_cases": len(passed_cases),
                "exit_code": None, "output": "", "failures": [],
                "no_tests": False, "passed_cases": list(passed_cases),
                "skipped_cases": 0, "runtime": {},
                "checkpoint_tree": tree,
                "checkpoint_fingerprint": fingerprint,
            }

        for attempt in range(1, MAX_ATTEMPTS + 1):
            if cancelled() or stopping:
                return interrupted_result(
                    stop_reason or stop_reason_text()
                ), unit.get("key"), False
            timeout = item["timeout"] * (
                1 if environment_retry else min(attempt, 4)
            )
            attempt_item, preserved = _resume_item(item, passed_cases)
            start = time.monotonic()
            publish(job_index, unit_index, "运行测试" if attempt == 1 else
                    f"{environment_retry}，重建隔离副本并复测" if environment_retry else
                    "超时，放宽预算续跑未完成用例",
                    attempt=attempt, attempts=list(attempts), timeout=timeout,
                    elapsed_seconds=0, completed_cases=preserved,
                    passed_cases=list(passed_cases), output="", status="running",
                    checkpoint_tree=tree, checkpoint_fingerprint=fingerprint)
            live_cases = list(passed_cases)

            def progress(count, output):
                publish(
                    job_index, unit_index,
                    elapsed_seconds=round(time.monotonic() - start, 1),
                    completed_cases=preserved + count,
                    output=output[-4000:],
                    passed_cases=list(dict.fromkeys([*passed_cases, *live_cases])),
                    checkpoint_tree=tree, checkpoint_fingerprint=fingerprint,
                )

            def case_progress(cases):
                nonlocal live_cases
                live_cases = list(dict.fromkeys([*passed_cases, *cases]))
                publish(
                    job_index, unit_index,
                    passed_cases=live_cases,
                    checkpoint_tree=tree, checkpoint_fingerprint=fingerprint,
                )

            result = check_runner.run(root, tree, dict(attempt_item, timeout=timeout), description,
                                      on_process=tracked_process, progress=progress,
                                      case_progress=case_progress, cancelled=cancelled)
            result = dict(result)
            new_cases = list(result.get("passed_cases") or [])
            previous_cases = set(passed_cases)
            result["completed_cases"] = preserved + int(result.get("completed_cases") or 0)
            result["passed_cases"] = list(dict.fromkeys([*passed_cases, *new_cases]))
            result["checkpoint_tree"] = tree
            result["checkpoint_fingerprint"] = fingerprint
            progress_made = any(case not in previous_cases for case in new_cases)
            if (result.get("status") == "blocked" and result.get("exit_code") == 5
                    and preserved and _all_selected_cases_done(item, result["passed_cases"])):
                # Every explicit selector was already verified in an earlier attempt.
                result.update(
                    status="passed", no_tests=False,
                    reason=(
                        f"测试通过 {max(result['completed_cases'], len(result['passed_cases']))} 个用例"
                        f"（续跑复用前次 {preserved} 个）。"
                    ),
                )
                result["completed_cases"] = max(
                    result["completed_cases"], len(result["passed_cases"])
                )
            if preserved and result.get("status") == "passed":
                result["reason"] = (
                    f"测试通过 {result['completed_cases']} 个用例"
                    f"（续跑复用前次 {preserved} 个）。"
                )
            attempts.append(_snapshot(result, timeout))
            if result["status"] == "passed":
                attempts[-1].pop("output", None)
                passed_cases = result["passed_cases"]
                break
            if stopping or cancelled():
                result.update(
                    status="blocked", interrupted=True, abnormal_exit=False,
                    reason=stop_reason or stop_reason_text(),
                )
                passed_cases = result["passed_cases"]
                break
            passed_cases = result["passed_cases"]
            if (attempt == 1 and result["status"] == "blocked"
                    and not result.get("timed_out")
                    and not result.get("abnormal_exit")
                    and not result.get("interrupted")):
                environment_retry = check_runner.environment_problem(
                    result.get("output", "") + "\n" + result.get("reason", ""))
                if environment_retry:
                    # A fresh export re-links shared dependencies and re-allocates temporary resources.
                    continue
            resumable = (
                result.get("timed_out") or result.get("abnormal_exit")
                or result.get("interrupted")
            )
            if not resumable or result.get("skipped_cases"):
                break
            if (item.get("required_cases") and result.get("timed_out")
                    and not result.get("passed_cases")
                    and not result.get("completed_cases")
                    and timeout >= 120):
                break
            if attempt >= MAX_ATTEMPTS or (attempt >= 2 and not progress_made):
                break
        if result.get("status") != "passed":
            reason = str(result.get("reason") or "").strip()
            if result.get("abnormal_exit") and "已保留" not in reason:
                result["reason"] = (
                    f"{reason or '测试进程异常终止。'} 已保留 {len(passed_cases)} 个已通过用例，"
                    "自动续跑后仍异常终止。"
                )
            elif result.get("timed_out") and passed_cases and "已保留" not in reason:
                result["reason"] = (
                    f"{reason or '检查超时。'} 已保留 {len(passed_cases)} 个已通过用例，"
                    "自动续跑后仍超时。"
                )
            elif result.get("interrupted") and "已保留" not in reason:
                result["reason"] = (
                    f"{reason or '验证已中断。'} 已保留 {len(passed_cases)} 个已通过用例，"
                    "重启后可继续。"
                )
        publish(
            job_index, unit_index, attempts=attempts,
            passed_cases=list(dict.fromkeys(passed_cases)),
            checkpoint_tree=tree, checkpoint_fingerprint=fingerprint,
        )
        result["attempts"] = attempts
        return result, unit.get("key"), False

    active_processes = []

    def tracked_process(proc):
        if proc is not None:
            active_processes.append(proc)
        if on_process:
            on_process(proc)

    def terminate_active():
        for proc in list(active_processes):
            try:
                if hasattr(proc, "poll") and proc.poll() is None:
                    proc.terminate()
            except Exception:
                pass

    for index, (entry, item) in enumerate(jobs):
        description = check_runner.describe(item)
        key = conflict_cache.key(root, tree, item, description, fingerprint)
        cached = conflict_cache.get(key) if key else None
        state = {
            "index": index, "entry": entry, "item": item,
            "description": description, "key": key, "cached": bool(cached),
            "units": {}, "unit_results": {}, "sharded": False,
            "preserve": [], "checkpoint_passed": [], "finalized": False,
        }
        job_states.append(state)
        if cached:
            state["units"][0] = {"status": "queued", "passed_cases": []}
            unit_list.append({
                "job_index": index, "unit_index": 0, "item": item,
                "description": description, "key": key, "cached": cached,
            })
            continue
        checkpoint = _valid_checkpoint(
            resume.get(entry.get("file")), tree, fingerprint,
        )
        if item.get("full_suite") and _pytest_command(item):
            event(
                "收集全量 pytest 用例",
                f"{entry['file']} · 并发 {concurrency}",
            )
            shards, preserve, preset = _expand_full_pytest(
                root, tree, item, checkpoint,
                on_process=tracked_process, cancelled=cancelled, concurrency=concurrency,
            )
            state["sharded"] = True
            state["preserve"] = [] if preset is not None else preserve
            state["checkpoint_passed"] = preserve if preset is not None else []
            if preset is not None:
                state["units"][0] = {"status": "queued", "passed_cases": []}
                unit_list.append({
                    "job_index": index, "unit_index": 0, "item": item,
                    "description": description, "key": None, "preset": preset,
                })
            elif shards:
                for unit_index, shard in enumerate(shards):
                    state["units"][unit_index] = {
                        "status": "queued", "passed_cases": [],
                    }
                    unit_list.append({
                        "job_index": index, "unit_index": unit_index,
                        "item": shard, "description": description,
                        "key": None, "checkpoint": None,
                    })
                event(
                    "全量 pytest 分片",
                    f"{entry['file']} · {len(shards)} 个分片 · 每片时限 {shards[0]['timeout']} 秒",
                )
        else:
            state["checkpoint_passed"] = _checkpoint_passed(checkpoint)
            state["units"][0] = {"status": "queued", "passed_cases": []}
            unit_list.append({
                "job_index": index, "unit_index": 0, "item": item,
                "description": description, "key": key, "checkpoint": checkpoint,
            })

    def refresh_sharded(state):
        preserve = state["preserve"]
        passed = list(preserve)
        completed = len(preserve)
        done = 0
        for unit_index in sorted(state["units"]):
            current = state["units"][unit_index]
            if current.get("status") not in (None, "queued", "running"):
                done += 1
            completed += int(current.get("completed_cases") or 0)
            passed.extend(current.get("passed_cases") or [])
        entry = state["entry"]
        entry.update(
            status="running", completed_cases=completed,
            passed_cases=list(dict.fromkeys(passed)),
            checkpoint_tree=tree, checkpoint_fingerprint=fingerprint,
            shard_count=len(state["units"]), shards_completed=done,
        )
        return done, completed

    def drain():
        while not updates.empty():
            job_index, unit_index, title, fields = updates.get()
            state = job_states[job_index]
            entry = state["entry"]
            if not state["sharded"]:
                entry.update(fields)
                event(title, f"{entry['file']} · {entry['timeout']} 秒")
                continue
            state["units"][unit_index].update(fields)
            done, completed = refresh_sharded(state)
            if fields.get("output"):
                entry["output"] = check_runner._redact(fields["output"])[-4000:]
            progress_key = (done, completed, len(entry["passed_cases"]))
            if not title and state.get("last_progress") == progress_key:
                continue
            state["last_progress"] = progress_key
            event(
                title or "运行 pytest 分片",
                f"{entry['file']} · {done}/{len(state['units'])} 分片 · 已完成 {completed} 个用例",
            )

    def finalize(state, result, key, cached):
        entry, item = state["entry"], state["item"]
        cache_key = key or (state.get("key") if state["sharded"] else None)
        if state["sharded"]:
            unit_results = [
                state["unit_results"][unit_index]
                for unit_index in sorted(state["units"])
                if unit_index in state["unit_results"]
            ]
            result = _aggregate_result(
                unit_results, state["preserve"], concurrency, item, tree, fingerprint,
            )
            entry.update(_snapshot(result, entry.get("timeout", item["timeout"])))
            entry["attempts"] = result.get("attempts") or []
            entry["shards"] = result.get("shards") or []
            entry["shard_count"] = result.get("shard_count", len(unit_results))
            entry["shards_completed"] = len(state["unit_results"])
            cached = False
        else:
            entry.update(
                _snapshot(result, entry.get("timeout", item["timeout"])),
                cached=cached,
            )
        if result.get("checkpoint_tree"):
            entry["checkpoint_tree"] = result["checkpoint_tree"]
        if result.get("checkpoint_fingerprint"):
            entry["checkpoint_fingerprint"] = result["checkpoint_fingerprint"]
        entry["command"] = entry.get("command") or item.get("argv")
        if result.get("status") == "passed":
            entry.pop("output", None)
            if not cached and cache_key:
                successes.append((cache_key, result))
        if result.get("passed_cases"):
            entry["passed_cases"] = list(dict.fromkeys(result["passed_cases"]))
        if result.get("no_tests") or result.get("skipped_cases"):
            entry["status"] = "blocked"
        if result.get("timed_out"):
            reason = "放宽预算后仍超时，需人工确认。"
            if state["sharded"] and result.get("passed_cases"):
                reason = (
                    f"测试超时，已保留 {len(result['passed_cases'])} 个已通过用例，"
                    "等待继续验证。"
                )
            elif item.get("required_cases"):
                reason = "测试超时，已保留执行记录，等待对照基线并排查。"
            entry.update(status="blocked", reason=reason)
        results[entry["file"]] = result
        state["finalized"] = True
        event(
            "验证结果复用" if cached else "测试结束",
            entry["file"] + " · " + entry["reason"],
        )

    # Submit only free slots while preserving all selected checks in the plan.
    pending = {}
    cursor = 0
    stopping = False
    stop_reason = ""

    with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="conflict-test") as pool:
        while pending or (cursor < len(unit_list) and not stopping):
            if cancelled() and not stopping:
                stopping = True
                stop_reason = stop_reason_text()
            while not stopping and cursor < len(unit_list) and len(pending) < concurrency:
                unit = unit_list[cursor]
                try:
                    future = pool.submit(copy_context().run, run_unit, unit)
                except RuntimeError as exc:
                    if "cannot schedule new futures after interpreter shutdown" in str(exc):
                        stopping = True
                        stop_reason = "验证因服务关闭中断，已保存断点，重启后可继续。"
                        terminate_active()
                        break
                    raise
                pending[future] = unit
                cursor += 1
            if pending:
                done, _ = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
            else:
                done = set()
                time.sleep(0.05)
            drain()
            for future in done:
                unit = pending.pop(future)
                state = job_states[unit["job_index"]]
                try:
                    result, key, cached = future.result()
                except Exception as exc:
                    if not (stopping or cancelled()):
                        raise
                    result = {
                        "status": "blocked", "reason": stop_reason or str(exc),
                        "timed_out": False, "abnormal_exit": False,
                        "interrupted": True, "elapsed_seconds": 0,
                        "completed_cases": 0, "exit_code": None,
                        "output": "", "failures": [], "no_tests": False,
                        "passed_cases": [], "skipped_cases": 0, "runtime": {},
                    }
                    key, cached = unit.get("key"), False
                state["unit_results"][unit["unit_index"]] = result
                if not state["sharded"]:
                    finalize(state, result, key, cached)
                    continue
                current = state["units"][unit["unit_index"]]
                current.update({
                    "status": result.get("status"),
                    "completed_cases": result.get("completed_cases", 0),
                    "passed_cases": result.get("passed_cases") or [],
                    "timed_out": bool(result.get("timed_out")),
                    "abnormal_exit": bool(result.get("abnormal_exit")),
                    "interrupted": bool(result.get("interrupted")),
                    "output": check_runner._redact(result.get("output", ""))[-4000:],
                })
                if len(state["unit_results"]) == len(state["units"]):
                    finalize(state, None, None, False)
                else:
                    done_count, completed = refresh_sharded(state)
                    event(
                        "运行 pytest 分片",
                        f"{state['entry']['file']} · {done_count}/{len(state['units'])} 分片"
                        f" · 已完成 {completed} 个用例",
                    )
    for state in job_states:
        if state["finalized"]:
            continue
        for unit_index, unit_state in state["units"].items():
            if unit_index in state["unit_results"]:
                continue
            passed = list(unit_state.get("passed_cases") or [])
            if not passed:
                passed = list(state.get("checkpoint_passed") or [])
            state["unit_results"][unit_index] = {
                "status": "blocked",
                "reason": stop_reason or "验证已中断，已保存断点，重启后可继续。",
                "timed_out": False, "abnormal_exit": False,
                "interrupted": True, "elapsed_seconds": 0,
                "completed_cases": len(passed), "exit_code": None,
                "output": "", "failures": [], "no_tests": False,
                "passed_cases": passed, "skipped_cases": 0, "runtime": {},
            }
        if state["sharded"]:
            finalize(state, None, None, False)
        else:
            finalize(
                state, state["unit_results"].get(0), state.get("key"), False,
            )
    if stopping or cancelled():
        raise VerificationInterrupted(stop_reason or stop_reason_text())
    if fingerprint is not None and (
            successes or any(state["entry"].get("cached") for state in job_states)):
        if conflict_cache.fingerprint(root) != fingerprint:
            for state in job_states:
                entry = state["entry"]
                if entry["status"] == "passed":
                    entry.update(status="blocked", reason="验证期间依赖或运行时发生变化，需重新验证。")
                    results[entry["file"]] = dict(results[entry["file"]], status="blocked", reason=entry["reason"])
        else:
            for key, result in successes:
                conflict_cache.put(key, result)
    return results
