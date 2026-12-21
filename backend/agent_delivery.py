"""主 Agent 冲突处理快照与结果对比辅助。"""
import difflib
import json
from pathlib import Path

import git_tree
from harness.sandbox import resolve_workspace_path


def _unmerged(path):
    result = git_tree._run(path, ["diff", "--name-only", "--diff-filter=U", "-z"])
    return [name for name in git_tree._text(result).split("\0") if name]


def _source(path, name):
    target = resolve_workspace_path(path, name, allow_missing=True)
    if not target.exists():
        return []
    if not target.is_file() or target.stat().st_size > 256_000:
        raise ValueError("非普通文件或文件超过 256 KB")
    text = target.read_text(encoding="utf-8")
    if "\0" in text:
        raise ValueError("二进制文件")
    return text.splitlines()


def conflict_snapshot(path):
    try:
        names = _unmerged(path)
    except git_tree.GitError as exc:
        return {"error": str(exc)}
    files = {}
    for name in names[:10]:
        try:
            files[name] = _source(path, name)
        except (OSError, ValueError) as exc:
            files[name] = str(exc)
    return {"count": len(names), "files": files}


def integration_report(conn, message_id, path, before):
    """把这一轮的 Git 结果和最后一次测试留在会话中，避免后续修改覆盖历史。"""
    row = conn.execute("""
        SELECT data FROM wb_main_agent_event
        WHERE turn_message_id=? AND kind='command'
          AND CASE WHEN json_valid(data) THEN json_type(data, '$.tests') END = 'object'
        ORDER BY rowid DESC LIMIT 1
    """, (message_id,)).fetchone()
    report = {"test": json.loads(row[0]) if row else None, "changes": [], "initial": before.get("count")}
    if "error" in before:
        return {**report, "error": before["error"]}
    try:
        report["remaining"] = _unmerged(path)
    except git_tree.GitError as exc:
        return {**report, "error": str(exc)}
    for name, original in before["files"].items():
        change = {"path": name}
        report["changes"].append(change)
        if isinstance(original, str):
            change["error"] = original
            continue
        try:
            current = _source(path, name)
        except (OSError, ValueError) as exc:
            change["error"] = str(exc)
            continue
        lines = difflib.unified_diff(original, current, lineterm="")
        next(lines, None)
        next(lines, None)
        diff = "\n".join(lines)
        change["diff"] = diff[:6000]
        change["truncated"] = len(diff) > 6000
    return report
