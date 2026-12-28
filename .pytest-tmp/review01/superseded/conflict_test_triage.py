"""Pre-commit test selection and main-branch comparison for conflict sessions."""
from contextlib import nullcontext
import hashlib
import json
import math
from pathlib import Path
import re
import shutil

from fastapi import HTTPException

import check_runner
import git_tree
import kanban
import conflict_checks
import conflict_recovery
import conflict_test_policy as selection
from conflict_test_policy import _test_kind, _git, _paths


SCHEMA = """
CREATE TABLE IF NOT EXISTS wb_conflict_triage (
 session_id TEXT PRIMARY KEY, report TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wb_conflict_followup (
 repo TEXT NOT NULL, fingerprint TEXT NOT NULL, requirement_id TEXT NOT NULL,
 PRIMARY KEY(repo, fingerprint)
);
"""


def prepare(session):
    path = Path(session["worktree_path"])
    branch = session.get("base_branch") or "main"
    remotes = git_tree._remote_names(path)
    requested = session.get("base_remote") or ""
    remote = requested if requested in remotes else ""
    if not remote:
        if ("upstream" in remotes and "origin" in remotes
                and git_tree._remote_url(path, "upstream")
                != git_tree._remote_url(path, "origin")):
            remote = "upstream"
        elif "origin" in remotes:
            remote = "origin"
        else:
            remote = next((name for name in ("upstream", "origin") if name in remotes), "")
    if remote:
        _git(path, "fetch", "--no-tags", "--", remote, f"refs/heads/{branch}")
    base = _git(path, "rev-parse", "FETCH_HEAD" if remote else f"refs/heads/{branch}").strip()
    head = _git(path, "rev-parse", "HEAD").strip()
    result = git_tree._run(path, ["merge", "--no-ff", "--no-commit", base],
                           check=False, timeout=120)
    conflicts = sorted(_paths(path, "diff", "--name-only", "--diff-filter=U", "-z"))
    if result.returncode and not conflicts:
        raise RuntimeError(git_tree._failure_text(result))
    return {"base": base, "head": head, "conflicts": conflicts, "status": "resolving", "tests": []}


def _npm_command(argv):
    # The runner rejects Windows batch wrappers. Invoke npm's Node entry point directly.
    if not argv or Path(argv[0]).stem.casefold() != "npm":
        return argv
    found = [
        path for name in ("npm", "npm.cmd", "npm.bat", "npm.ps1")
        if (path := shutil.which(name))
    ]
    npm = next((
        path for path in found
        if Path(path).suffix.lower() in {".cmd", ".bat", ".ps1"}
    ), found[0] if found else "")
    if npm and Path(npm).suffix.lower() in {"", ".cmd", ".bat", ".ps1"}:
        roots = [Path(npm).parent]
        node = shutil.which("node")
        if node:
            roots.append(Path(node).parent)
        script = next((
            candidate for root in roots
            if (candidate := root / "node_modules/npm/bin/npm-cli.js").is_file()
        ), None)
        if script:
            return ["node", str(script), *argv[1:]]
    return argv


def _npm_test():
    return _npm_command(["npm", "test"])


def _failure_keys(kind, result):
    if result.get("timed_out"):
        tail = result.get("output", "").strip()
        detail = "测试进程未在预算内结束。"
        if tail:
            detail += "\n最后输出：\n" + tail[-1200:]
        return {"测试超时（未完成）": detail}
    output = result["output"].replace("\r\n", "\n")
    if kind == "pytest":
        # Collection/setup failures cannot establish that a test case regressed.
        cases = {line.split(" - ", 1)[0]: line for line in
                 re.findall(r"(?m)^FAILED (.+)$", output)}
        lines = output.splitlines()
        summary = lines[-1] if lines else ""
        count = re.search(r"\b(\d+) failed\b", summary)
        if not count or len(cases) != int(count[1]) or re.search(r"\b\d+ errors?\b", summary):
            return {}
        return cases
    cases = {}
    for match in re.finditer(r"(?m)^( *)not ok \d+ - (.+)$", output):
        indent, name = match.groups()
        rest = output[match.end():]
        end = rest.find(f"\n{indent}  ...")
        details = rest[:end] if end >= 0 else ""
        prefix = f"\n{indent}  "
        if f"{prefix}failureType: 'subtestsFailed'" in details:
            continue
        if f"{prefix}failureType: 'testCodeFailure'" not in details or name in cases:
            return {}
        error = details.partition(f"{prefix}error: ")[2].partition(f"{prefix}stack:")[0].strip()
        if not error:
            return {}
        cases[name] = error
    count = re.search(r"(?m)^# fail (\d+)\s*$", output)
    return cases if count and len(cases) == int(count[1]) else {}


def _skipped_count(kind, output):
    if kind == "pytest":
        return len(re.findall(r"(?m)^.+?::.+?\s+(?:SKIPPED|XFAIL)\b", output))
    if kind == "node":
        return len(re.findall(r"(?m)^\s*(?:ok|not ok)\s+\d+\s+-.+#\s+(?:SKIP|TODO)\b", output))
    return 0


def _case_matches_failure(kind, case, failure_name):
    if case.get("whole_file"):
        return True
    if kind == "pytest":
        selector = case.get("selector") or ""
        return failure_name == selector or failure_name.startswith(selector + "[")
    return failure_name == case.get("selector")


def _case_covered(kind, case, result, count_covered):
    if not count_covered:
        return False
    if case.get("whole_file"):
        return True
    passed_cases = result.get("passed_cases") or []
    return any(
        _case_matches_failure(kind, case, name)
        for name in passed_cases
    )


def duration_history(conn, repo):
    """Recent uncached file timings only influence dispatch order, never test evidence."""
    rows = conn.execute("""
        SELECT t.report FROM wb_conflict_session s JOIN wb_conflict_triage t ON t.session_id=s.id
        WHERE s.repo_root=? ORDER BY s.updated DESC LIMIT 20
    """, (repo,))
    history = {}
    for row in rows:
        for test in json.loads(row[0]).get("tests") or []:
            elapsed = test.get("elapsed_seconds")
            if (test.get("file") and not test.get("cached") and test.get("status") == "passed"
                    and isinstance(elapsed, (float, int)) and elapsed > 0):
                history.setdefault(test["file"], elapsed)
    return history


def prioritize_tests(jobs, history):
    # Stable ties retain plan order. Keep supplemental commands in their original slots.
    ordered = iter(sorted((job for job in jobs if job[1]["kind"] == "test"),
                          key=lambda job: -history.get(job[0]["file"], 0)))
    return [next(ordered) if job[1]["kind"] == "test" else job for job in jobs]


def _pytest_shard_files(path, tree, concurrency):
    if concurrency < 2:
        return []
    files = sorted(
        name for name in _paths(path, "ls-tree", "-r", "--name-only", "-z", tree)
        if _test_kind(name) == "pytest"
        and not name.startswith((".venv/", "node_modules/", "build/", "dist/"))
    )
    if len(files) < 2:
        return []
    count = min(concurrency, len(files))
    return [files[index::count] for index in range(count) if files[index::count]]


def _checkpoint_matches(prior, tree, command):
    return bool(
        prior
        and prior.get("tree") == tree
        and (not prior.get("command") or prior.get("command") == command)
    )


@selection.selection_reads()
def verify(session, report, *, select_optional, event, on_process, cancelled, automatic=False,
           prefer_repair=False, repair_attempts=0, selection_agent=None,
           fixed_gate=False, compare_baseline=True, timeout_scale=1.0):
    path = Path(session["worktree_path"])
    base, head = report["base"], report["head"]
    if _git(path, "rev-parse", "HEAD").strip() != head:
        raise RuntimeError("Agent 改变了 HEAD，无法验证未提交的合并结果。")
    if _paths(path, "diff", "--name-only", "--diff-filter=U", "-z"):
        raise RuntimeError("仍有未解决的冲突，请检查冲突内容后重新处理，FlowPilot 将统一暂存。")
    if git_tree._operation_blocker(path) not in ("", "合并"):
        raise RuntimeError("工作树存在其他未结束的 Git 操作。")
    ancestor = git_tree._is_ancestor(path, base, head)
    if not ancestor and _git(path, "rev-parse", "MERGE_HEAD").strip() != base:
        raise RuntimeError("合并目标与固定的基线不一致。")

    if _paths(path, "diff", "--name-only", "-z"):
        raise RuntimeError("有未暂存的已跟踪文件，请检查改动并仅暂存与本次冲突处理有关的文件。")
    diff_error = git_tree._run(path, ["diff", "--cached", "--check"], check=False)
    if diff_error.returncode:
        raise RuntimeError("合并结果存在冲突标记或空白错误。\n" + git_tree._text(diff_error))
    tree = _git(path, "write-tree").strip()
    previous_tests = {}
    if report.get("tree") == tree:
        previous_tests = {
            str(entry.get("file") or ""): entry
            for entry in (report.get("tests") or [])
            if entry.get("file")
            and entry.get("tree") == tree
            and (
                entry.get("passed_cases")
                or entry.get("status") in ("passed", "failed", "blocked", "manual")
            )
        }
    # Older failed sessions kept the conflict resolver's reply but lost its draft.
    if (report.get("tree") == tree and report.get("selection_error")
            and not report.get("selection_draft") and not report.get("agent_selection")
            and not report.get("required_case_ids") and session.get("last_output")):
        try:
            selection.capture_selection(report, session["last_output"])
        except ValueError as exc:
            report["selection_error"] = str(exc)
    report.pop("summary", None)
    report.update(tree=tree, status="testing")
    recheck_logic = bool(report.get("logic_issue") and report.get("logic_issue_tree") != tree)
    failed_browser_tree = report.get("failed_browser_tree")
    review_browser = bool(failed_browser_tree and failed_browser_tree != tree)
    review = []
    if recheck_logic:
        review.append("请复核修复后的调用链，若仍有问题继续填写 logic_issue。原问题：" + report["logic_issue"])
    if review_browser:
        review.append(
            "只读复核冒烟修复。对照目标基线和候选源码，确认原命令仍运行全部有效场景，"
            "核对原断言与迁移后等价检查的对应关系，在 summary 说明依据。"
            "若发现跳过步骤、削弱断言、掩盖产品回归或伪造成功，请填写 logic_issue。"
        )
    review_request = "\n".join(review)
    planned = None
    selection_problem = ""
    plan_args = (path, tree, base, report["conflicts"], select_optional, report)
    try:
        if review_request:
            raise ValueError(review_request)
        if (report.get("selection_error") and report.get("selection_asked")
                and report.get("required_case_ids") and not report.get("selection_draft")):
            raise ValueError(report["selection_error"])
        planned = (
            selection.build_plan(*plan_args, fixed_gate=True)
            if fixed_gate else selection.build_plan(*plan_args)
        )
    except ValueError as exc:
        selection_problem = str(exc)
        if not report.get("selection_draft") and not report.get("agent_selection") and report.get("selection_error"):
            selection_problem = report["selection_error"]
    execution_failed = False
    partial = report.get("agent_selection") if report.get("missing_coverage") else None
    if planned is None:
        # A conflict-resolution turn does not consume the read-only retry budget.
        allowed_attempts = 2
        for _attempt in range(allowed_attempts):
            if selection_agent is None or cancelled():
                break
            validated = partial or report.get("validated_selection")
            if validated is not None:
                report["agent_selection"] = json.loads(json.dumps(validated))
            elif not report.get("required_case_ids"):
                report.pop("agent_selection", None)
            report["selection_attempts"] = int(report.get("selection_attempts") or 0) + 1
            report.update(status="selecting", selection_source="selecting")
            report.pop("selection_error", None)
            report.pop("summary", None)
            event("Agent 只读选测", selection_problem if _attempt or report.get("selection_asked") else "正在分析改动和依赖。")
            request = selection_problem
            if review_request and not request.startswith(review_request):
                request = review_request + "\n" + request
            text = selection_agent(request, tree)
            execution_failed = text is None
            if text is None:
                selection_problem = (
                    report.get("selection_error")
                    or "只读选测 Agent 未返回有效结果。"
                )
                if cancelled() or not re.search(
                    r"超时|timed?\s*out|timeout|\b(?:429|50[234])\b|connection reset|连接中断",
                    selection_problem, re.I,
                ):
                    break
            else:
                try:
                    try:
                        selection.capture_selection(report, text, required=True)
                    except ValueError:
                        if not report.get("selection_draft"):
                            raise
                    planned = (
                        selection.build_plan(*plan_args, fixed_gate=True)
                        if fixed_gate else selection.build_plan(*plan_args)
                    )
                    break
                except ValueError as exc:
                    selection_problem = str(exc)
                    if isinstance(exc, selection.MissingCoverage) and report.get("missing_coverage"):
                        partial = report["agent_selection"]
                    elif partial:
                        report["agent_selection"] = partial
            if _attempt + 1 < allowed_attempts:
                event("只读选测自动重试" if execution_failed else "测试选测待补充", selection_problem)
    if planned is None:
        report.update(
            status="failed",
            tree=tree,
            summary="选测失败：" + selection_problem,
            selection_error=selection_problem,
            selection_source="selection_failed",
            selection_scope=(report.get("agent_selection") or {}).get("scope"),
            selection_summary=(report.get("agent_selection") or {}).get("summary") or selection_problem,
            selection_limitations=(report.get("agent_selection") or {}).get("limitations") or [],
            selection_coverage=(report.get("agent_selection") or {}).get("coverage") or [],
        )
        event("测试选测失败", selection_problem)
        prefix = "只读选测执行失败：" if execution_failed else "测试选测清单未通过规则校验："
        raise RuntimeError(prefix + selection_problem)
    for correction in report.pop("selection_corrections", []):
        event("已自动校正选测清单", correction)
    report.pop("selection_draft", None)
    report.pop("selection_error", None)
    report.pop("summary", None)
    report["status"] = "testing"
    report.pop("failed_browser_tree", None)
    report.pop("agent_reviewed_failures", None)
    issue = (report.get("agent_selection") or {}).pop("logic_issue", "")
    if issue:
        report.update(logic_issue=issue, logic_issue_tree=tree)
    elif recheck_logic:
        report.pop("logic_issue", None)
        report.pop("logic_issue_tree", None)
    if report.get("agent_selection"):
        report["validated_selection"] = json.loads(json.dumps(
            report["agent_selection"], ensure_ascii=False,
        ))
    else:
        report.pop("validated_selection", None)
    report.update(
        selection_scope=planned["scope"],
        selection_summary=planned["summary"],
        selection_limitations=planned["limitations"],
        selection_coverage=planned["coverage"],
        selection_preserved=planned.get("preserved") or [],
        selection_source=planned.get("selection_source") or "agent",
    )
    if report.get("selection_source") == "user_full":
        event("用户明确要求全量测试", planned["summary"])
    if planned.get("skip"):
        reason = (
            planned.get("skip_reason")
            or planned["summary"]
            or "按规则跳过功能测试。"
        )
        if report.get("required_case_ids"):
            raise RuntimeError("已有必跑项，不能跳过验证。")
        report.pop("agent_selection", None)
        report.pop("validated_selection", None)
        report.update(
            tests=[], planned=0, planned_cases=0,
            required_case_ids=[], status="skipped",
            summary=reason,
            skip_reason=reason,
            selection_summary=planned["summary"] or reason,
            selection_source=planned.get("selection_source") or "rule_skip",
        )
        event(
            "按规则跳过功能测试"
            if report.get("selection_source") == "rule_skip"
            else "Agent 判断跳过功能测试",
            reason,
        )
        return tree
    changed = planned["changed"]
    original = planned["original"]
    candidate = planned["candidate"]
    required = planned["required"]
    selected = planned["selected"]
    suites = planned["suites"]
    failed_first = {entry["file"] for entry in report.get("tests", [])
                    if entry.get("status") in ("blocked", "failed")}
    previous_required = set() if fixed_gate else set(report.get("required_case_ids") or [])
    selected_ids = set(planned["required_cases"])
    required_case_ids = previous_required | selected_ids
    report.update(
        tests=[],
        planned=len(planned["files"]) + len(planned.get("commands") or []),
        planned_cases=len(required_case_ids),
        required_case_ids=sorted(required_case_ids),
    )
    try:
        config = conflict_checks.CONFIG
        limits = conflict_checks.budgets(_git(path, "show", f"{base}:{config}") if config in original else "{}")
    except ValueError as exc:
        report.update(status="blocked", summary=f"项目测试配置无效：{exc}")
        raise RuntimeError(report["summary"]) from exc
    concurrency = limits["concurrency"]
    scale = 1.0
    if timeout_scale is not None:
        requested = float(timeout_scale)
        if math.isfinite(requested) and requested > 0:
            scale = min(12.0, max(0.5, requested))
        if scale != 1.0:
            for key in ("frontend", "backend", "suite"):
                limits[key] = min(86400, max(1, int(round(limits[key] * scale))))
    report["test_concurrency_limit"] = concurrency
    report["timeout_scale"] = round(scale, 2)
    pytest_shards = (
        _pytest_shard_files(path, tree, concurrency)
        if fixed_gate else []
    )

    jobs = []
    seen_case_ids = {
        case["id"] for group in planned["files"] for case in group["cases"]
    }
    seen_case_ids.update(item["id"] for item in planned.get("commands") or [])
    groups = {group["file"]: group for group in planned["files"]}
    for case_id in sorted(previous_required - seen_case_ids):
        if case_id.startswith("command::"):
            report["tests"].append({
                "file": case_id,
                "required": True,
                "failures": [],
                "status": "blocked",
                "reason": "此前必跑补充检查已从 Agent 清单中消失。",
                "selection_reason": "此前必跑清单",
                "cases": [{
                    "id": case_id, "name": case_id, "selector": "",
                    "whole_file": True, "required": True,
                    "reason": "此前必跑清单", "status": "blocked",
                    "runnable": False,
                }],
            })
            continue
        if case_id.startswith("suite::"):
            file = case_id.split("::", 1)[1]
            kind = "pytest" if file == "pytest" else "node"
        else:
            file = case_id.split("::", 1)[0]
            kind = _test_kind(file) or "suite"
        group = groups.setdefault(file, {
            "file": file,
            "kind": kind,
            "required": True,
            "selection_reason": "此前必跑清单",
            "cases": [],
        })
        selector = case_id if kind == "pytest" else case_id.split("::", 1)[-1]
        group["cases"].append({
            "id": case_id,
            "name": case_id.split("::", 1)[-1],
            "selector": selector,
            "whole_file": False,
            "required": True,
            "reason": "此前必跑清单",
            "status": "blocked",
            "runnable": False,
        })

    for name, group in sorted(groups.items()):
        kind = group["kind"]
        cases = group["cases"]
        runnable = [case for case in cases if case.get("runnable", True)]
        whole_file = any(case.get("whole_file") for case in runnable)
        if name in suites:
            args = (
                _npm_test() if kind == "node"
                else ["python", "-m", "pytest", "-v", "-r", "fE", "--color=no"]
            )
        elif kind == "pytest":
            args = ["python", "-m", "pytest", "-v", "-r", "fE", "--color=no"]
            if whole_file or not runnable:
                args.append("./" + name)
            else:
                args.extend(case["selector"] for case in runnable)
        elif kind == "node":
            if whole_file:
                args = ["node", "--test", "--test-reporter=tap", "./" + name]
            else:
                names = [case["selector"] for case in runnable]
                pattern = "^(?:" + "|".join(
                    re.escape(item) for item in names
                ) + ")$"
                args = [
                    "node", "--test", "--test-reporter=tap",
                    f"--test-name-pattern={pattern}", "./" + name,
                ]
        else:
            args = ["node", "--test"]
        timeout = limits["suite" if name in suites else "backend" if kind == "pytest" else "frontend"]
        entry = {
            "file": name, "required": True, "failures": [], "status": "pending",
            "selection_reason": group["selection_reason"], "timeout": timeout,
            "cases": cases, "case_mode": kind, "whole_file": whole_file,
            "tree": tree, "command": args,
        }
        prior = previous_tests.get(name)
        if _checkpoint_matches(prior, tree, args):
            prior_passed = {
                str(case) for case in (prior.get("passed_cases") or []) if case
            }
            if (prior.get("status") == "passed"
                    and not prior.get("timed_out")
                    and not prior.get("skipped_cases")):
                entry.update({
                    key: prior.get(key)
                    for key in (
                        "status", "reason", "exit_code", "elapsed_seconds",
                        "completed_cases", "passed_cases", "attempts",
                        "remaining_cases", "cached", "exit_kind", "shards",
                        "skipped_cases",
                    )
                    if key in prior
                })
                entry["status"] = "passed"
                entry["remaining_cases"] = []
                for case in cases:
                    if (case.get("runnable", True)
                            and (case.get("id") in prior_passed
                                 or case.get("name") in prior_passed
                                 or not prior_passed
                                 or case.get("whole_file"))):
                        case["status"] = "passed"
                report["tests"].append(entry)
                continue
            if prior_passed:
                entry["passed_cases"] = sorted(prior_passed)
                entry["completed_cases"] = len(prior_passed)
                entry["elapsed_seconds"] = prior.get("elapsed_seconds") or 0
                for case in cases:
                    if case.get("id") in prior_passed or case.get("name") in prior_passed:
                        case["status"] = "passed"
        report["tests"].append(entry)
        if not runnable or any(not case.get("runnable", True) for case in cases):
            entry.update(
                status="blocked",
                reason="必跑清单包含已删除或无法执行的测试用例。",
            )
        if runnable:
            item = {
                "argv": args, "kind": "test", "timeout": timeout,
                "required_cases": len(runnable),
            }
            if name in suites and kind == "pytest" and len(pytest_shards) > 1:
                item["shard_files"] = pytest_shards
            jobs.append((entry, item))
    for check in planned.get("commands") or []:
        label = f"{check['purpose']} · {check['label']}"
        if any(entry["file"] == label for entry in report["tests"]):
            label += " · " + check["id"]
        entry = {
            "file": label,
            "required": True,
            "failures": [],
            "status": "pending",
            "selection_reason": check["reason"],
            "timeout": limits["suite"],
            "case_mode": "command",
            "purpose": check["purpose"],
            "command_id": check["id"],
            "limitation": check.get("limitation", ""),
            "cases": [{
                "id": check["id"],
                "name": check["label"],
                "selector": "",
                "whole_file": True,
                "required": True,
                "reason": check["reason"],
                "status": "pending",
                "runnable": True,
                "check_id": check["id"],
            }],
            "tree": tree,
            "command": check["argv"],
        }
        prior = previous_tests.get(label)
        if (_checkpoint_matches(prior, tree, check["argv"])
                and prior.get("status") == "passed"):
            entry.update({
                key: prior.get(key)
                for key in (
                    "status", "reason", "exit_code", "elapsed_seconds",
                    "completed_cases", "passed_cases", "attempts", "cached",
                    "exit_kind", "shards", "skipped_cases",
                )
                if key in prior
            })
            entry["status"] = "passed"
            entry["cases"][0]["status"] = "passed"
            if prior.get("reason"):
                entry["reason"] = prior["reason"]
            report["tests"].append(entry)
            continue
        report["tests"].append(entry)
        argv = check["argv"]
        if len(argv) == 3 and argv[:2] == ["npm", "run"]:
            scripts = planned.get("package_scripts", {})
            bindings = report.setdefault("npm_check_bindings", {})
            if argv[2] in scripts or check["id"] in bindings:
                digest = hashlib.sha256(json.dumps([
                    scripts.get(prefix + argv[2]) for prefix in ("pre", "", "post")
                ], ensure_ascii=False).encode()).hexdigest()
                if bindings.setdefault(check["id"], digest) != digest:
                    reason = "修复期间必跑 npm 脚本入口发生变化，请恢复原命令及其前后置脚本。"
                    entry.update(status="blocked", reason=reason, blocked_kind="command_changed")
                    entry["cases"][0].update(status="blocked", reason=reason)
                    continue
        jobs.append((entry, {
            "argv": _npm_command(check["argv"]),
            "kind": "check",
            "timeout": limits["suite"],
            "required_cases": 1,
        }))
    event(
        "测试计划",
        f"必跑 {len(required_case_ids)} 项，分布在 {len(report['tests'])} 个测试、套件或补充检查。",
    )
    scheduled = prioritize_tests(jobs, session.get("_duration_history") or {})
    scheduled = sorted(scheduled, key=lambda pair: pair[0]["file"] not in failed_first)
    results = conflict_checks.execute(str(path), tree, scheduled, event=event, on_process=on_process,
                                      cancelled=cancelled, automatic=automatic,
                                      concurrency=concurrency)
    # Compare only eligible failures, using the same bounded pool as the candidate.
    comparisons = []
    if compare_baseline:
        for entry, item in scheduled:
            name = entry["file"]
            result = results[name]
            if result["status"] == "passed":
                continue
            if entry.get("command_id"):
                if result["status"] == "blocked" or result.get("timed_out"):
                    continue
            elif (result.get("no_tests") or (name not in original and name not in suites)
                  or (result["status"] == "blocked" and not result.get("timed_out"))):
                continue
            entry["comparison"] = {"file": name, "timeout": item["timeout"], "status": "pending"}
            comparisons.append((entry["comparison"], item))
    baselines = {}
    if comparisons:
        if cancelled():
            raise RuntimeError("用户已取消执行。")
        event("对照目标分支", f"{base[:12]} · {len(comparisons)} 项")
        baselines = conflict_checks.execute(
            str(path), base, comparisons, event=event, on_process=on_process,
            cancelled=cancelled, automatic=False, concurrency=concurrency,
        )
    for entry, item in jobs:
        name = entry["file"]
        kind = entry.get("case_mode") or suites.get(name) or _test_kind(name)
        result = results[name]
        cases = entry.get("cases") or []
        runnable_cases = [case for case in cases if case.get("runnable", True)]
        entry.setdefault("command", item["argv"])
        if result.get("status") != "passed":
            entry.update(output=check_runner._redact(result.get("output", ""))[-4000:],
                         exit_code=result.get("exit_code"), runtime=result.get("runtime", {}),
                         exit_kind=result.get("exit_kind") or "unknown")
        if entry.get("command_id") and (result["status"] == "blocked" or result.get("timed_out")):
            entry.update(status="blocked", reason=result.get("reason") or "检查未能完成",
                         blocked_kind="timeout" if result.get("timed_out") else "environment")
            for case in cases:
                case.update(status="blocked", reason=entry["reason"])
            continue
        if entry.get("command_id"):
            case = runnable_cases[0]
            if result.get("status") == "passed":
                case["status"] = "passed"
                entry["status"] = "passed"
            else:
                if not compare_baseline:
                    detail = check_runner._redact(result.get("output") or "").strip()
                    failure_id = hashlib.sha256(
                        f"{entry['command_id']}\0{detail}".encode("utf-8"),
                    ).hexdigest()
                    entry["baseline"] = "not_run"
                    entry["failures"].append({
                        "id": failure_id,
                        "case": entry["command_id"],
                        "kind": "new",
                        "detail": detail[-2000:] or result.get("reason") or "检查未通过。",
                    })
                    case["status"] = "failed"
                    case["failure_ids"] = [failure_id]
                    entry["status"] = "failed"
                    entry["reason"] = result.get("reason") or "补充检查未通过。"
                    continue
                # Never infer a known failure from two generic nonzero exit codes.
                baseline = baselines[name]
                entry["baseline"] = baseline["status"]
                current_error = check_runner._redact(result.get("output", "")).strip()
                location = conflict_recovery.browser_failure(current_error)
                if entry["purpose"] == "smoke" or location:
                    entry["browser_failure"] = location or entry["command_id"]
                    report["failed_browser_tree"] = tree
                if baseline.get("timed_out") or baseline["status"] != "passed" or not current_error:
                    if baseline.get("timed_out"):
                        entry.update(blocked_kind="timeout", timed_out=True, reason="基线检查超时，无法对照。")
                    elif baseline["status"] == "failed" and result["status"] == "failed":
                        other = conflict_recovery.browser_failure(baseline.get("output"))
                        reason = "候选和基线均失败，尚无法确认是否同一原因。"
                        if location:
                            reason = ("候选与基线在同一步受阻，需修复后复测 · " if location == other
                                      else "候选失败位置与基线未匹配，优先排查回归 · ") + location
                        entry.update(blocked_kind="dual_failure", reason=reason)
                    elif baseline["status"] == "blocked":
                        entry.update(blocked_kind="environment", reason="基线检查受阻，请排查验证环境。")
                    else:
                        entry["reason"] = "补充检查缺少可靠对照证据。"
                    entry["status"] = "blocked"
                    case.update(status="blocked", reason=entry["reason"])
                    continue
                detail = conflict_recovery.evidence(entry)
                failure_id = hashlib.sha256(
                    f"{entry['command_id']}\0{conflict_recovery.signature(detail)}".encode("utf-8"),
                ).hexdigest()
                entry["failures"].append({
                    "id": failure_id,
                    "case": entry["command_id"],
                    "kind": "new",
                    "detail": check_runner._redact(detail)[:2000],
                })
                case["status"] = "failed"
                case["failure_ids"] = [failure_id]
                entry["status"] = "failed"
                entry["reason"] = result.get("reason") or "补充检查未通过。"
            continue
        exit_kind = str(result.get("exit_kind") or entry.get("exit_kind") or "")
        resumable_exit = bool(fixed_gate) and (
            bool(result.get("timed_out"))
            or exit_kind in conflict_checks.INCOMPLETE_EXIT_KINDS
        )
        if resumable_exit:
            passed = set(entry.get("passed_cases") or [])
            for case in cases:
                if (case.get("id") in passed or case.get("name") in passed
                        or case.get("status") == "passed"):
                    case["status"] = "passed"
                elif case.get("runnable", True):
                    case["status"] = "pending"
                    case["reason"] = result.get("reason") or "验证进程未完成，等待续跑。"
            entry.update(
                status="blocked",
                timed_out=bool(result.get("timed_out") or exit_kind == "timeout"),
                exit_kind=exit_kind or "timeout",
                blocked_kind=exit_kind or "timeout",
                reason=result.get("reason") or "验证进程未完成，等待续跑。",
                output=check_runner._redact(result.get("output") or "")[-4000:],
            )
            continue
        if result.get("no_tests"):
            entry.update(status="blocked", reason=result.get("reason") or "未发现测试用例。")
            for case in cases:
                case["status"] = "blocked"
            continue
        output = result.get("output", "")
        skipped = result.get("skipped_cases") or _skipped_count(kind, output)
        covered = (
            bool(runnable_cases)
            and not result.get("no_tests")
            and int(result.get("completed_cases") or 0) >= len(runnable_cases)
            and skipped == 0
        )
        if result.get("status") == "passed":
            for case in cases:
                case["status"] = (
                    "passed"
                    if case.get("runnable", True)
                    and _case_covered(kind, case, result, covered)
                    else "blocked"
                )
                if case["status"] == "blocked":
                    case["reason"] = "必跑用例未全部执行或被跳过。"
            entry["status"] = (
                "passed"
                if all(case.get("status") == "passed" for case in cases)
                else "blocked"
            )
            if entry["status"] != "passed":
                entry["reason"] = "必跑清单未全部执行，不能判定通过。"
            continue
        if result.get("status") == "blocked" and not result.get("timed_out"):
            reason = result.get("reason") or "验证程序或执行环境不可用。"
            entry.update(
                status="blocked",
                reason="验证受阻：" + reason,
                blocked_kind="environment",
                output=result.get("output", "")[-4000:],
            )
            for case in cases:
                case["status"] = "blocked"
                case["reason"] = entry["reason"]
            continue
        if cancelled():
            raise RuntimeError("用户已取消执行。")
        baseline = None
        if compare_baseline and (name in original or name in suites):
            comparison = entry["comparison"]
            baseline = baselines[name]
            if comparison["status"] == "blocked":
                baseline = comparison
            if comparison.get("timed_out"):
                entry.update(status="blocked", timed_out=True, baseline="timeout",
                             reason="基线测试重试仍超时，无法可靠对照当前失败。")
                for case in cases:
                    case.update(status="blocked", reason=entry["reason"])
                continue
        entry["baseline"] = (
            baseline["status"] if baseline else
            "not_run" if not compare_baseline else "missing"
        )
        current = _failure_keys(kind, result)
        old = _failure_keys(kind, baseline) if baseline and baseline["status"] == "failed" else {}
        if not current or (baseline and (baseline["status"] == "blocked"
                                        or (baseline["status"] == "failed" and not old))):
            entry.update(status="blocked", reason="无法可靠对照失败用例。", output=result["output"][-4000:])
            for case in cases:
                case["status"] = "blocked"
                case["reason"] = entry["reason"]
            continue
        for case, signature in current.items():
            classification = "new"
            if old.get(case) == signature:
                # A changed test file or conflict-associated test may need a fix here.
                classification = "related" if name in required or name in changed else "unrelated"
            key = hashlib.sha256(f"{name}\0{case}\0{signature}".encode()).hexdigest()
            entry["failures"].append({"id": key, "case": case, "kind": classification,
                                      "detail": check_runner._redact(signature)[:2000]})
        for case in cases:
            if not case.get("runnable", True):
                case["status"] = "blocked"
                continue
            matched = [
                failure for failure in entry["failures"]
                if _case_matches_failure(kind, case, failure["case"])
            ]
            if matched:
                case["failure_ids"] = [failure["id"] for failure in matched]
                if any(failure["kind"] == "new" for failure in matched):
                    case["status"] = "failed"
                else:
                    case["status"] = "deferred"
            elif _case_covered(kind, case, result, covered):
                case["status"] = "passed"
            else:
                case["status"] = "blocked"
                case["reason"] = "必跑用例未在本次执行结果中完成。"
        case_states = {case.get("status") for case in cases}
        if "failed" in case_states:
            entry["status"] = "failed"
        elif "blocked" in case_states or (
                not covered and entry.get("timed_out")):
            entry["status"] = "blocked"
            entry.setdefault("reason", "必跑清单未全部执行，不能判定通过。")
        elif entry["failures"]:
            entry["status"] = "deferred"
        else:
            entry["status"] = "passed"
        reviewed = set((report.get("recovery") or {}).get("reviewed", []))
        if prefer_repair and entry["failures"] and (
                not repair_attempts or ("recovery" in report and any(
                    f["id"] not in reviewed for f in entry["failures"]))):
            entry["status"] = "failed"
    for test in report["tests"]:
        if test.get("status") == "passed" and not test.get("timed_out"):
            for case in test.get("cases") or []:
                if case.get("runnable", True) and case.get("status") != "deferred":
                    case["status"] = "passed"
        test["remaining_cases"] = conflict_checks.remaining_cases(test)
    report["updated"] = check_runner._now()
    blocked = [t["file"] for t in report["tests"] if t["status"] in ("failed", "blocked")]
    report["status"] = "failed" if blocked else "passed"
    failures = [f for test in report["tests"] for f in test["failures"]]
    environment_blocked = sum(
        test.get("blocked_kind") == "environment"
        for test in report["tests"]
    )
    environment = (
        f"其中 {environment_blocked} 项验证环境受阻，"
        if environment_blocked else ""
    )
    report["summary"] = (
        f"{len(blocked)} 项阻断，"
        + environment
        + f"{sum(f['kind'] == 'related' for f in failures)} 项既有相关失败，"
        + f"{sum(f['kind'] == 'unrelated' for f in failures)} 项既有无关失败。"
    )
    if any(
            t.get("timed_out") and (
                t.get("status") in ("blocked", "deferred")
                or t.get("baseline") in ("missing", "timeout")
            )
            for t in report["tests"]):
        if prefer_repair:
            report.update(status="failed", summary="测试超时，验证受阻。" + report["summary"])
        else:
            report.update(status="manual", summary="测试重试仍超时，需人工确认。" + report["summary"])
    if not report["tests"]:
        report.update(status="blocked", summary="缺少实际执行的必跑项。")
        raise RuntimeError(report["summary"])
    if repair_attempts and any(
            t.get("status") == "deferred"
            and t.get("baseline") == "failed"
            and t.get("failures")
            for t in report["tests"]):
        report["agent_reviewed_failures"] = True
    if report.get("logic_issue"):
        report.update(status="failed", summary="合并逻辑不兼容：" + report["logic_issue"])
        event("合并逻辑检查未通过", report["summary"])
        raise RuntimeError(report["summary"])
    event("测试归属判定完成", report["summary"])
    if blocked:
        raise RuntimeError("提交前测试未通过，请修复或停止。\n" + "\n".join(blocked))
    return tree


def commit(session, tree, auto_push):
    path = Path(session["worktree_path"])
    if _git(path, "write-tree").strip() != tree or _git(path, "diff", "--name-only").strip():
        raise RuntimeError("测试后工作树发生变化，请重新验证。")
    pending = git_tree._operation_blocker(path) == "合并"
    if pending or _git(path, "rev-parse", "HEAD^{tree}").strip() != tree:
        _git(path, "commit", "-m", "Resolve merge conflicts")
    if _git(path, "rev-parse", "HEAD^{tree}").strip() != tree:
        raise RuntimeError("提交内容与通过验证的目录树不一致。")
    if auto_push and session.get("source_kind") != "github_pr" and git_tree._remote_names(path):
        target = session.get("pr_head_ref") or session["branch"]
        _git(path, "push", "origin", f"HEAD:refs/heads/{target}")


def save(conn, sid, report):
    conn.execute("INSERT OR REPLACE INTO wb_conflict_triage VALUES(?,?)",
                 (sid, json.dumps(report, ensure_ascii=False)))
    conn.commit()


def load(conn, sid, repo):
    row = conn.execute("SELECT report FROM wb_conflict_triage WHERE session_id=?", (sid,)).fetchone()
    if not row:
        return None
    report = json.loads(row[0])
    existing = dict(conn.execute(
        "SELECT fingerprint, requirement_id FROM wb_conflict_followup WHERE repo=?", (repo,),
    ).fetchall())
    for test in report["tests"]:
        for failure in test["failures"]:
            failure["requirement_id"] = existing.get(failure["id"], "")
    return report


def accept_reviewed_baseline(report):
    if (report.get("logic_issue") or (report.get("agent_selection") or {}).get("logic_issue")
            or (report.get("user_requested_full") and report.get("selection_scope") != "full")):
        return False
    reviewed = False
    for test in report.get("tests") or []:
        failures = test.get("failures") or []
        if (test.get("status") == "failed" and failures
                and test.get("baseline") == "failed" and not test.get("timed_out")
                and all(failure.get("kind") in ("related", "unrelated")
                        for failure in failures)):
            test["status"] = "deferred"
            matched_ids = {
                failure.get("id") for failure in failures
                if failure.get("kind") in ("related", "unrelated")
            }
            for case in test.get("cases") or []:
                if set(case.get("failure_ids") or []) & matched_ids:
                    case["status"] = "deferred"
            reviewed = True
    if any(
            test.get("status") in ("failed", "blocked")
            or any(case.get("status") in ("failed", "blocked", "pending", "running")
                   for case in test.get("cases") or [])
            for test in report.get("tests") or []):
        return False
    if not reviewed and not report.get("agent_reviewed_failures"):
        return False
    failures = [
        failure for test in report.get("tests") or []
        for failure in test.get("failures") or []
    ]
    report.update(
        status="passed",
        agent_reviewed_failures=True,
        summary=(
            "0 项阻断，"
            f"{sum(failure.get('kind') == 'related' for failure in failures)} 项既有相关失败，"
            f"{sum(failure.get('kind') == 'unrelated' for failure in failures)} 项既有无关失败。"
        ),
    )
    return True


def ensure_followups(conn, session, report, *, include_blocking=False):
    save(conn, session["id"], report)
    created = []
    for test in report.get("tests") or []:
        if test.get("blocked_kind") or test.get("timed_out") or test.get("status") == "blocked":
            continue
        for failure in test.get("failures") or []:
            eligible = failure.get("kind") in ("related", "unrelated")
            if not eligible and not (include_blocking and failure.get("kind") == "new"):
                continue
            if failure.get("requirement_id"):
                continue
            requirement_id = create_followup(conn, session, failure["id"])
            failure["requirement_id"] = requirement_id
            created.append(requirement_id)
    if created:
        save(conn, session["id"], report)
    return created


def create_followup(conn, session, fingerprint):
    conn.execute("BEGIN IMMEDIATE")
    repo = session["repo_root"]
    report = load(conn, session["id"], repo)
    for result in (report or {}).get("tests", []):
        for failure in result["failures"]:
            if failure["id"] != fingerprint:
                continue
            if failure["requirement_id"]:
                conn.commit()
                return failure["requirement_id"]
            number = session.get("pr_number")
            card = kanban.create_card_record(lambda: nullcontext(conn), kanban.CardCreate(
                title=f"修复测试失败 · {failure['case']}"[:200],
                detail=(f"来源：冲突处理会话 {session['id']} · PR #{number or '—'}\n"
                        f"{session.get('pr_url', '')}\n"
                        f"目标分支基线：{report['base']}\n测试文件：{result['file']}\n"
                        f"用例：{failure['case']}\n分类：{failure['kind']}\n"
                        f"失败：{failure['detail']}")[:5000],
                project_repo=repo, tags=["测试缺陷"],
            ))
            conn.execute("INSERT INTO wb_conflict_followup VALUES(?,?,?)",
                         (repo, fingerprint, card["id"]))
            conn.commit()
            return card["id"]
    raise HTTPException(404, "找不到可转待办的测试失败。")
