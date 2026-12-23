"""Pre-commit test selection and main-branch comparison for conflict sessions."""
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import re
import shutil

from fastapi import HTTPException

import check_runner
import git_tree
import kanban
import conflict_checks
from conflict_selection import plan, _test_kind, _git, _paths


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
    remote = session.get("base_remote") or next(
        (name for name in ("upstream", "origin") if name in remotes), "",
    )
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


def _npm_test():
    # The runner rejects Windows batch wrappers. Invoke npm's Node entry point directly.
    npm = shutil.which("npm")
    if npm and Path(npm).suffix.lower() == ".cmd":
        script = Path(npm).parent / "node_modules/npm/bin/npm-cli.js"
        if script.is_file():
            return ["node", str(script), "test"]
    return ["npm", "test"]


def _failure_keys(kind, result):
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


def verify(session, report, *, select_optional, event, on_process, cancelled, automatic=False):
    path = Path(session["worktree_path"])
    base, head = report["base"], report["head"]
    if _git(path, "rev-parse", "HEAD").strip() != head:
        raise RuntimeError("Agent 改变了 HEAD，无法验证未提交的合并结果。")
    if _paths(path, "diff", "--name-only", "--diff-filter=U", "-z"):
        raise RuntimeError("仍有 Git 冲突未标记为已解决，请逐个检查并使用 git add -- 暂存。")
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
    report.pop("summary", None)
    report.update(tree=tree, status="testing")
    changed, original, candidate, required, selected, suites, reasons = plan(
        path, tree, base, head, report["conflicts"], select_optional)
    report.update(tests=[], planned=len(selected))
    try:
        config = conflict_checks.CONFIG
        limits = conflict_checks.budgets(_git(path, "show", f"{base}:{config}") if config in original else "{}")
    except ValueError as exc:
        report.update(status="blocked", summary=f"项目测试配置无效：{exc}")
        raise RuntimeError(report["summary"]) from exc

    jobs = []
    for name in sorted(selected, key=lambda item: (item not in required, item)):
        kind = suites.get(name) or _test_kind(name)
        if kind == "pytest":
            args = ["python", "-m", "pytest", "-v", "-r", "fE", "--color=no"]
            if name not in suites:
                args.append("./" + name)
        else:
            args = _npm_test() if name in suites else ["node", "--test", "--test-reporter=tap", "./" + name]
        timeout = limits["suite" if name in suites else "backend" if kind == "pytest" else "frontend"]
        entry = {"file": name, "required": name in required, "failures": [], "status": "pending",
                 "selection_reason": reasons[name], "timeout": timeout}
        report["tests"].append(entry)
        if name not in suites and name not in candidate:
            entry.update(status="blocked", reason="测试文件在合并结果中已移除。")
            continue
        jobs.append((entry, {"argv": args, "kind": "test", "timeout": timeout}))
    event("测试计划", f"必跑 {len(required)} 项，按改动选测 {len(selected - required)} 项。")
    results = conflict_checks.execute(str(path), tree, jobs, event=event, on_process=on_process,
                                      cancelled=cancelled, automatic=automatic)
    for entry, item in jobs:
        if automatic or entry["status"] != "failed":
            continue
        name = entry["file"]
        kind = suites.get(name) or _test_kind(name)
        result = results[name]
        event("对照目标分支", f"{name} · {base[:12]}")
        if cancelled():
            raise RuntimeError("用户已取消执行。")
        baseline = None
        if name in original or name in suites:
            comparison = {"file": name, "timeout": item["timeout"], "status": "pending"}
            entry["comparison"] = comparison
            baseline = conflict_checks.execute(
                str(path), base, [(comparison, item)], event=event, on_process=on_process,
                cancelled=cancelled, automatic=False,
            )[name]
            if comparison["status"] == "blocked":
                baseline = comparison
            if comparison.get("timed_out"):
                entry.update(status="blocked", timed_out=True, reason="基线测试重试仍超时，需人工确认。")
                continue
        entry["baseline"] = baseline["status"] if baseline else "missing"
        current = _failure_keys(kind, result)
        old = _failure_keys(kind, baseline) if baseline and baseline["status"] == "failed" else {}
        if not current or (baseline and (baseline["status"] == "blocked"
                                         or (baseline["status"] == "failed" and not old))):
            entry.update(status="blocked", reason="无法可靠对照失败用例。", output=result["output"][-4000:])
            continue
        for case, signature in current.items():
            classification = "new"
            if old.get(case) == signature:
                # A changed test file or conflict-associated test may need a fix here.
                classification = "related" if name in required or name in changed else "unrelated"
            key = hashlib.sha256(f"{name}\0{case}\0{signature}".encode()).hexdigest()
            entry["failures"].append({"id": key, "case": case, "kind": classification,
                                      "detail": check_runner._redact(signature)[:2000]})
        entry["status"] = "failed" if any(f["kind"] == "new" for f in entry["failures"]) else "deferred"
    blocked = [t["file"] for t in report["tests"] if t["status"] in ("failed", "blocked")]
    report["status"] = "failed" if blocked else "passed"
    failures = [f for test in report["tests"] for f in test["failures"]]
    report["summary"] = (
        f"{len(blocked)} 项阻断，"
        f"{sum(f['kind'] == 'related' for f in failures)} 项既有相关失败，"
        f"{sum(f['kind'] == 'unrelated' for f in failures)} 项既有无关失败。"
    )
    if any(t.get("timed_out") for t in report["tests"]):
        report.update(status="manual", summary="测试重试仍超时，需人工确认。" + report["summary"])
    if all(t["status"] == "skipped" for t in report["tests"]):
        report.update(status="manual", summary="无关联自动化测试，需人工确认")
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


def create_followup(conn, session, fingerprint):
    conn.execute("BEGIN IMMEDIATE")
    repo = session["repo_root"]
    report = load(conn, session["id"], repo)
    for result in (report or {}).get("tests", []):
        for failure in result["failures"]:
            if failure["id"] != fingerprint or failure["kind"] != "unrelated":
                continue
            if failure["requirement_id"]:
                return failure["requirement_id"]
            number = session.get("pr_number")
            card = kanban.create_card_record(lambda: nullcontext(conn), kanban.CardCreate(
                title=f"修复既有测试失败 · {failure['case']}"[:200],
                detail=(f"来源：冲突处理会话 {session['id']} · PR #{number or '—'}\n"
                        f"{session.get('pr_url', '')}\n"
                        f"目标分支基线：{report['base']}\n测试文件：{result['file']}\n"
                        f"用例：{failure['case']}\n失败：{failure['detail']}")[:5000],
                project_repo=repo, tags=["测试缺陷"],
            ))
            conn.execute("INSERT INTO wb_conflict_followup VALUES(?,?,?)",
                         (repo, fingerprint, card["id"]))
            return card["id"]
    raise HTTPException(404, "找不到可转待办的既有无关失败。")
