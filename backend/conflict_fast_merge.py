"""Server-side sequential merging, quick verification and publish helpers."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import time

import conflict_test_policy as policy
import git_tree


QUICK_VERIFY_TIMEOUT = 600
FRONTEND_SUFFIXES = {
    ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".css", ".html", ".vue", ".svelte",
}
PYTHON_SUFFIXES = {".py"}
CONFIG_NAMES = {
    "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "package.json",
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "tsconfig.json",
    "vite.config.js", "vite.config.ts", "webpack.config.js", "pytest.ini",
    "tox.ini", "noxfile.py",
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _text(result):
    return git_tree._text(result).strip()


def _rev(path, value):
    result = git_tree._run(
        path, ["rev-parse", "--verify", f"{value}^{{commit}}"], check=False, timeout=60,
    )
    return _text(result) if result.returncode == 0 else ""


def _tree(path, value):
    result = git_tree._run(
        path, ["rev-parse", "--verify", f"{value}^{{tree}}"], check=False, timeout=60,
    )
    return _text(result) if result.returncode == 0 else ""


def _status(path):
    result = git_tree._run(path, ["status", "--porcelain"], check=False, timeout=60)
    return _text(result)


def _unmerged(path):
    result = git_tree._run(
        path, ["diff", "--name-only", "--diff-filter=U", "-z"], check=False, timeout=60,
    )
    return sorted(item for item in git_tree._text(result).split("\0") if item)


def _identity_args(path):
    email = git_tree._run(path, ["config", "--get", "user.email"], check=False, timeout=30)
    name = git_tree._run(path, ["config", "--get", "user.name"], check=False, timeout=30)
    extra = []
    if email.returncode != 0 or not _text(email):
        extra.extend(["-c", "user.email=flowpilot@local"])
    if name.returncode != 0 or not _text(name):
        extra.extend(["-c", "user.name=FlowPilot"])
    return extra


def _run_merge(path, ref, message):
    return git_tree._run(
        path,
        [*_identity_args(path), "merge", "--no-ff", "--no-edit", "-m", message, ref],
        check=False,
        timeout=300,
    )


def _recovery_snapshot(path, before_head, before_tree, merged):
    head = _rev(path, "HEAD")
    tree = _tree(path, head) if head else ""
    clean = not _status(path)
    operation = git_tree._operation_blocker(path)
    kept = all(
        entry.get("merge_commit")
        and git_tree._is_ancestor(path, entry["merge_commit"], head or "HEAD")
        for entry in merged
    )
    recovered = bool(
        head == before_head
        and tree == before_tree
        and clean
        and not operation
        and kept
    )
    return {
        "head": head,
        "tree": tree,
        "clean": clean,
        "operation": operation,
        "kept_previous_merges": kept,
        "recovered": recovered,
    }


def merge_pulls(path, base, items, refs, *, message_prefix="Merge PR"):
    """Sequentially merge PR refs with --no-ff.

    A failed merge is aborted after evidence is captured. Recovery is verified
    before returning; when recovery fails the caller must stop.
    """
    path = Path(path)
    items = list(items or [])
    refs = refs or {}
    if _status(path):
        return {
            "status": "blocked",
            "error": "集成工作树存在未提交改动，拒绝自动合并。",
            "merged": [],
        }
    blocker = git_tree._operation_blocker(path)
    if blocker:
        return {
            "status": "blocked",
            "error": f"集成工作树存在未结束的 Git 操作：{blocker}",
            "merged": [],
        }
    head = _rev(path, "HEAD")
    if not head or (base and not git_tree._is_ancestor(path, base, head)):
        return {
            "status": "blocked",
            "error": "当前集成分支不包含已批准的目标基线，拒绝自动合并。",
            "merged": [],
        }
    merged = []
    for index, item in enumerate(items):
        number = int(item.get("pr_number") or 0)
        ref_info = refs.get(number) or {}
        ref = str(ref_info.get("ref") or f"refs/pull/{number}/head")
        pr_head = str(item.get("pr_head_sha") or ref_info.get("sha") or "")
        if not pr_head or not _rev(path, ref):
            return {
                "status": "merge_failed",
                "error": f"PR #{number} 缺少可合并的固定头提交。",
                "merged": merged,
                "failed_pr": number,
            }
        if git_tree._is_ancestor(path, pr_head, "HEAD"):
            merged.append({
                "pr_number": number,
                "status": "already_merged",
                "merge_commit": pr_head,
                "pr_head": pr_head,
            })
            continue
        before_head = _rev(path, "HEAD")
        before_tree = _tree(path, before_head)
        title = str(item.get("title") or item.get("pr_title") or "").strip()
        message = f"{message_prefix} #{number}" + (f": {title}" if title else "")
        result = _run_merge(path, ref, message)
        if result.returncode == 0:
            after_head = _rev(path, "HEAD")
            merged.append({
                "pr_number": number,
                "status": "merged",
                "merge_commit": after_head,
                "pr_head": pr_head,
                "tree": _tree(path, after_head),
            })
            continue
        merge_head = _rev(path, "MERGE_HEAD")
        conflict_files = _unmerged(path)
        output = git_tree._failure_text(result)
        abort = git_tree._run(path, ["merge", "--abort"], check=False, timeout=120)
        snapshot = _recovery_snapshot(path, before_head, before_tree, merged)
        evidence = {
            "pr_number": number,
            "ref": ref,
            "pr_head": pr_head,
            "merge_head": merge_head,
            "conflict_files": conflict_files,
            "output": output[-6000:],
            "exit_code": result.returncode,
            "before_head": before_head,
            "before_tree": before_tree,
            "abort_exit_code": abort.returncode,
            "abort_output": git_tree._failure_text(abort)[-2000:] if abort.returncode else "",
            "remaining": [
                int(entry.get("pr_number") or 0) for entry in items[index:]
            ],
            **snapshot,
            "at": _now(),
        }
        is_conflict = bool(conflict_files) or "conflict" in output.casefold()
        if not snapshot["recovered"]:
            return {
                "status": "recovery_failed",
                "error": (
                    f"PR #{number} 合并失败后恢复校验未通过，已停止："
                    f"工作树干净={snapshot['clean']}，"
                    f"HEAD 恢复={snapshot['head'] == before_head}，"
                    f"此前合并保留={snapshot['kept_previous_merges']}，"
                    f"未结束操作={snapshot['operation'] or '无'}"
                ),
                "merged": merged,
                "failed_pr": number,
                "evidence": evidence,
                "head": snapshot["head"],
                "tree": snapshot["tree"],
            }
        return {
            "status": "conflict" if is_conflict else "merge_failed",
            "error": (
                f"PR #{number} 发生冲突，已中止当前合并并保留此前成功的合并。"
                if is_conflict
                else f"PR #{number} 合并异常，已中止当前操作并保留此前成功的合并。"
            ),
            "merged": merged,
            "failed_pr": number,
            "evidence": evidence,
            "head": snapshot["head"],
            "tree": snapshot["tree"],
        }
    head = _rev(path, "HEAD")
    tree = _tree(path, head)
    return {
        "status": "merged",
        "merged": merged,
        "head": head,
        "tree": tree,
        "clean": not _status(path),
    }


def _agents_md(path):
    for name in ("AGENTS.md",):
        file = Path(path) / name
        if file.is_file() and not file.is_symlink():
            try:
                return file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return ""
    return ""


def _declared_commands(text):
    commands = []
    seen = set()

    def add(line):
        line = re.sub(r"\s+#.*$", "", str(line or "").strip())
        if not line or any(op in line for op in ("|", "&&", ";", ">")):
            return
        tokens = [
            token[1:-1] if len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"')
            else token
            for token in re.findall(r'"[^"]*"|\'[^\']*\'|[^\s]+', line)
        ]
        if not tokens:
            return
        first = PurePosixPath(tokens[0].replace("\\", "/")).name.casefold()
        if not (
            first in {"python", "python.exe", "python3", "pytest", "npm", "node"}
            or first.endswith((".exe", ".cmd", ".bat", ".ps1"))
        ):
            return
        key = tuple(tokens)
        if key not in seen:
            seen.add(key)
            commands.append(tokens)

    fenced = False
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if line.startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            if line and not line.startswith(("#", "//", ">")):
                add(line)
            continue
        for match in re.finditer(r"`([^`\n]+)`", line):
            add(match.group(1))
    return commands


def _command_kind(argv):
    tokens = [str(token).replace("\\", "/").casefold() for token in argv]
    if not tokens:
        return ""
    first = PurePosixPath(tokens[0]).name
    if "pytest" in tokens and (
        first.startswith("python") or first in {"pytest", "py.test"}
    ):
        return "pytest"
    if first == "node" and "--test" in tokens:
        return "node"
    if first == "npm" and len(tokens) > 1 and tokens[1] == "test":
        return "npm_test"
    if "build" in " ".join(tokens) or "compileall" in tokens:
        return "build"
    return ""


def _is_generic_pytest(argv):
    for token in argv:
        low = str(token).casefold()
        if low.endswith(".py") or "::" in low or low == "-k" or low.startswith("-k"):
            return False
    return True


def _tracked_files(path):
    result = git_tree._run(path, ["ls-files", "-z"], check=False, timeout=60)
    return [item for item in git_tree._text(result).split("\0") if item]


def _changed_files(path, base, head):
    result = git_tree._run(
        path,
        ["diff", "--no-renames", "--name-only", "-z", f"{base}..{head}"],
        check=False,
        timeout=60,
    )
    return sorted(item for item in git_tree._text(result).split("\0") if item)


def plan_quick_verification(path, base, head, *, user_requested_full=False):
    """Return a small server-side verification plan or fall back to full gate."""
    path = Path(path)
    if user_requested_full:
        return {
            "tier": "full",
            "reason": "用户要求完整验证，回退固定门禁。",
            "commands": [],
            "changed_files": [],
        }
    changed = _changed_files(path, base, head)
    required = sorted(name for name in changed if not policy._document(name))
    if not required:
        return {
            "tier": "skipped",
            "reason": "仅文档改动，跳过验证。",
            "commands": [],
            "changed_files": changed,
        }
    if any(PurePosixPath(name).name.casefold() in CONFIG_NAMES
           or PurePosixPath(name).suffix.casefold() in {".yml", ".yaml", ".toml", ".ini", ".cfg"}
           for name in required):
        return {
            "tier": "full",
            "reason": "改动包含构建或配置文件，无法可靠缩小范围，回退完整验证。",
            "commands": [],
            "changed_files": changed,
        }
    python_files = [
        name for name in required
        if PurePosixPath(name).suffix.casefold() in PYTHON_SUFFIXES
    ]
    frontend_files = [
        name for name in required
        if PurePosixPath(name).suffix.casefold() in FRONTEND_SUFFIXES
    ]
    unknown = [
        name for name in required
        if name not in python_files and name not in frontend_files
    ]
    if unknown or (python_files and frontend_files):
        return {
            "tier": "full",
            "reason": "改动跨模块或无法可靠归类，回退完整验证。",
            "commands": [],
            "changed_files": changed,
        }
    declared = _declared_commands(_agents_md(path))
    tracked = _tracked_files(path)
    commands = []
    if python_files:
        pytest_commands = [
            argv for argv in declared
            if _command_kind(argv) == "pytest" and _is_generic_pytest(argv)
        ]
        if not pytest_commands:
            return {
                "tier": "full",
                "reason": "项目未声明通用 pytest 命令，回退完整验证。",
                "commands": [],
                "changed_files": changed,
            }
        tests = set()
        for name in python_files:
            if policy._test_kind(name) == "pytest":
                tests.add(name)
                continue
            source = PurePosixPath(name)
            stems = {f"test_{source.stem}", f"{source.stem}_test"}
            matched = [
                item for item in tracked
                if policy._test_kind(item) == "pytest"
                and PurePosixPath(item).stem in stems
                and PurePosixPath(item).parent == source.parent
            ]
            if not matched:
                return {
                    "tier": "full",
                    "reason": f"无法为 {name} 可靠定位相关测试，回退完整验证。",
                    "commands": [],
                    "changed_files": changed,
                }
            tests.update(matched)
        base_cmd = list(pytest_commands[0])
        first = PurePosixPath(base_cmd[0].replace("\\", "/")).name.casefold()
        if first == "pytest" or first == "py.test":
            argv = [
                sys.executable, "-m", "pytest", *base_cmd[1:],
                "-p", "no:cacheprovider", *sorted(tests),
            ]
        else:
            argv = [
                sys.executable, *base_cmd[1:],
                "-p", "no:cacheprovider", *sorted(tests),
            ]
        commands.append({
            "label": "pytest:" + ",".join(sorted(tests)),
            "argv": argv,
            "kind": "pytest",
            "scope": sorted(set(python_files) | tests),
        })
    if frontend_files:
        node_commands = [argv for argv in declared if _command_kind(argv) == "node"]
        if not node_commands:
            return {
                "tier": "full",
                "reason": "项目未声明可定向执行的 node --test 命令，回退完整验证。",
                "commands": [],
                "changed_files": changed,
            }
        tests = set()
        for name in frontend_files:
            if policy._test_kind(name) == "node":
                tests.add(name)
                continue
            source = PurePosixPath(name)
            candidates = [
                item for item in tracked
                if policy._test_kind(item) == "node"
                and PurePosixPath(item).parent == source.parent
                and re.match(
                    re.escape(source.stem) + r"\.(?:test|spec)\.[cm]?[jt]s$",
                    PurePosixPath(item).name,
                )
            ]
            if not candidates:
                return {
                    "tier": "full",
                    "reason": f"无法为 {name} 可靠定位相关测试，回退完整验证。",
                    "commands": [],
                    "changed_files": changed,
                }
            tests.update(candidates)
        base_cmd = list(node_commands[0])
        node_bin = next(
            (token for token in base_cmd if PurePosixPath(token.replace("\\", "/")).name.casefold() == "node"),
            "node",
        )
        argv = [node_bin, "--test", *sorted(tests)]
        commands.append({
            "label": "node:" + ",".join(sorted(tests)),
            "argv": argv,
            "kind": "node",
            "scope": sorted(set(frontend_files) | tests),
        })
    if not commands:
        return {
            "tier": "full",
            "reason": "没有可执行的快速验证命令，回退完整验证。",
            "commands": [],
            "changed_files": changed,
        }
    return {
        "tier": "quick",
        "reason": "按累计改动执行相关测试。",
        "commands": commands,
        "changed_files": changed,
    }


def execution_command(argv):
    try:
        import conflict_test_triage as triage
        return triage._npm_command(list(argv))
    except Exception:
        return list(argv)


def execute_commands(path, commands, *, timeout=QUICK_VERIFY_TIMEOUT,
                     on_process=None, cancelled=None):
    results = []
    for command in commands:
        if cancelled and cancelled():
            raise RuntimeError("快速验证已取消。")
        argv = execution_command(command.get("argv") or [])
        started = time.monotonic()
        proc = subprocess.Popen(
            argv,
            cwd=str(path),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        if on_process:
            try:
                on_process(proc)
            except Exception:
                pass
        timed_out = False
        try:
            output, _ = proc.communicate(timeout=timeout)
            exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                proc.kill()
            except Exception:
                pass
            output, _ = proc.communicate()
            exit_code = -1
        results.append({
            "label": str(command.get("label") or ""),
            "kind": str(command.get("kind") or "command"),
            "argv": list(argv),
            "command": subprocess.list2cmdline(argv),
            "scope": list(command.get("scope") or []),
            "exit_code": exit_code,
            "timed_out": timed_out,
            "status": "passed" if exit_code == 0 and not timed_out else "failed",
            "output": (output or "")[-6000:],
            "elapsed_seconds": round(time.monotonic() - started, 3),
        })
        if results[-1]["status"] != "passed":
            break
    return results


def quick_report_fields(plan, results):
    tests = []
    commands = []
    for item in results:
        passed = item["status"] == "passed"
        commands.append({
            "command": item["command"],
            "exit_code": item["exit_code"],
            "scope": item["scope"],
            "kind": item["kind"],
            "status": item["status"],
        })
        tests.append({
            "file": item["label"] or item["command"],
            "status": item["status"],
            "command": item["argv"],
            "exit_code": item["exit_code"],
            "timed_out": bool(item["timed_out"]),
            "elapsed_seconds": item["elapsed_seconds"],
            "failures": [] if passed else [{
                "id": "quick::" + (item["label"] or item["command"]),
                "case": item["label"] or item["command"],
                "kind": "new",
                "detail": (item.get("output") or "")[-2000:] or f"退出码 {item['exit_code']}",
            }],
            "reason": "快速验证通过" if passed else "快速验证失败",
            "cases": [{
                "id": "quick::" + (item["label"] or item["command"]),
                "name": item["label"] or item["command"],
                "status": item["status"],
                "required": True,
                "runnable": True,
            }],
            "scope": item["scope"],
        })
    passed = bool(tests) and all(test["status"] == "passed" for test in tests)
    return {
        "status": "passed" if passed else "failed",
        "planned": len(tests),
        "planned_cases": sum(len(test["cases"]) for test in tests),
        "required_case_ids": [case["id"] for test in tests for case in test["cases"]],
        "tests": tests,
        "verification_tier": "quick",
        "verification_state": "quick_passed" if passed else "failed",
        "verification_commands": commands,
        "verification_scope": sorted({
            path for item in results for path in item.get("scope") or []
        }),
        "summary": (
            f"快速验证通过：{len(tests)} 项，退出码均为 0。"
            if passed else "快速验证失败，等待修复或回退完整验证。"
        ),
    }


def verification_fingerprint(head, tree, tier, commands):
    payload = json.dumps(
        {
            "head": head,
            "tree": tree,
            "tier": tier,
            "commands": [item.get("command") for item in commands],
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def reusable_verification(dedup, head, tree, tier, commands, tests):
    """True when the same effective version already passed the same commands."""
    if not tests or not isinstance(dedup, dict):
        return False
    key = verification_fingerprint(head, tree, tier, commands)
    return bool(dedup.get("key") == key and dedup.get("status") == "passed")
