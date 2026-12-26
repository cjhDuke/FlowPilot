"""Unique integration worktrees for sequential remote pull request merges."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re

import git_tree
import sqlite_runtime

SCHEMA = """
CREATE TABLE IF NOT EXISTS wb_pr_integration (
    repo_root TEXT NOT NULL,
    base_branch TEXT NOT NULL,
    branch TEXT NOT NULL,
    worktree_path TEXT NOT NULL,
    head_sha TEXT NOT NULL DEFAULT '',
    last_pr_number INTEGER NOT NULL DEFAULT 0,
    last_session_id TEXT NOT NULL DEFAULT '',
    created TEXT NOT NULL,
    updated TEXT NOT NULL,
    UNIQUE(repo_root, base_branch)
);
"""

_PUBLIC_FIELDS = (
    "repo_root",
    "base_branch",
    "branch",
    "worktree_path",
    "head_sha",
    "last_pr_number",
    "last_session_id",
    "created",
    "updated",
)
_SHA_PATTERN = re.compile(r"^[0-9a-fA-F]{4,64}$")
_ACTIVE_SESSION_STATUSES = {"queued", "running", "cancelling", "processing"}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _as_dict(value):
    if value is None:
        return {}
    if isinstance(value, dict):
        return dict(value)
    if hasattr(value, "model_dump"):
        return dict(value.model_dump())
    try:
        return dict(value)
    except (TypeError, ValueError) as error:
        raise RuntimeError("无法读取记录数据。") from error


def _coerce_int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _path_key(value):
    raw = str(value or "").strip()
    if not raw:
        return ""
    path = Path(raw).expanduser()
    try:
        path = path.resolve()
    except OSError:
        path = path.absolute()
    return os.path.normcase(os.path.normpath(str(path)))


def _repo_path(repo_root):
    base = git_tree._repo(repo_root)
    key = Path(git_tree._repo_key(base))
    try:
        key = key.resolve()
    except OSError:
        key = key.absolute()
    return base, key


def _repo_match_key(value):
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        path = Path(raw).expanduser()
        if path.exists():
            return _path_key(git_tree._repo_key(git_tree._repo(path)))
    except (OSError, git_tree.GitError):
        pass
    return _path_key(raw)


def _base_branch(repo_path, value):
    raw = str("main" if value is None else value).strip()
    if not raw:
        raise RuntimeError("目标分支不能为空。")
    return git_tree._branch_name(repo_path, raw)


def _safe_component(value, fallback):
    text = re.sub(r"[^0-9A-Za-z._-]+", "-", str(value or "")).strip("-._")
    text = re.sub(r"-{2,}", "-", text)
    return text or fallback


def _integration_branch(base_branch):
    safe = _safe_component(base_branch, "target")[:120]
    return f"flowpilot/integration-{safe}"


def _home_dir():
    return Path.home()


def _integration_worktree_path(repo_key):
    repo_name = _safe_component(repo_key.name, "repo")[:60]
    normalized = os.path.normcase(os.path.normpath(str(repo_key)))
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:8]
    path = (
        _home_dir()
        / ".codex"
        / "worktrees"
        / "flowpilot-integration"
        / f"{repo_name}-{digest}"
    )
    try:
        return path.resolve()
    except OSError:
        return path.absolute()


def _remote_name(repo_path, value):
    remote = str(value or "").strip()
    if not remote:
        raise RuntimeError("必须指定远端仓库。")
    if remote not in git_tree._remote_names(repo_path):
        raise RuntimeError(f"仓库未配置远端 {remote}。")
    return remote


def _fetch_dicts(conn, sql, params=()):
    cursor = conn.execute(sql, params)
    names = [item[0] for item in (cursor.description or ())]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _ensure_schema(conn):
    conn.execute(SCHEMA)


def _end_transaction(conn, operation):
    if conn is None or not getattr(conn, "in_transaction", False):
        return False
    try:
        return sqlite_runtime.release_write_transaction(conn, operation)
    except BaseException:
        try:
            conn.rollback()
        except Exception:
            pass
        raise


def _find_binding(conn, repo_key, base_branch):
    _ensure_schema(conn)
    wanted = _path_key(repo_key)
    rows = _fetch_dicts(
        conn,
        "SELECT rowid AS _rowid, * FROM wb_pr_integration WHERE base_branch=?",
        (base_branch,),
    )
    matches = [
        row for row in rows
        if _path_key(row.get("repo_root")) == wanted
    ]
    if len(matches) > 1:
        raise RuntimeError("检测到多个相同的集成工作树绑定，拒绝继续。")
    return matches[0] if matches else None


def _head_sha(path):
    result = git_tree._run(
        path, ["rev-parse", "--verify", "HEAD^{commit}"], check=False,
    )
    sha = git_tree._text(result).strip()
    if result.returncode or not sha:
        raise RuntimeError(f"无法读取集成工作树 HEAD：{path}")
    return sha


def _branch_at(path):
    return git_tree._text(git_tree._run(
        path, ["symbolic-ref", "--short", "-q", "HEAD"], check=False,
    )).strip()


def _resolve_commit(path, value, label):
    raw = str(value or "").strip()
    if not _SHA_PATTERN.fullmatch(raw):
        raise RuntimeError(f"{label}不是有效的提交编号。")
    result = git_tree._run(
        path, ["rev-parse", "--verify", f"{raw}^{{commit}}"], check=False,
    )
    sha = git_tree._text(result).strip()
    if result.returncode or not sha:
        raise RuntimeError(f"找不到{label}对应的提交：{raw}")
    return sha


def _resolve_tree(path, commit, label):
    result = git_tree._run(
        path, ["rev-parse", "--verify", f"{commit}^{{tree}}"], check=False,
    )
    tree = git_tree._text(result).strip()
    if result.returncode or not tree:
        raise RuntimeError(f"找不到{label}对应的目录树。")
    return tree


def _fetch_target(cwd, remote, base_branch):
    refspec = (
        f"+refs/heads/{base_branch}:"
        f"refs/remotes/{remote}/{base_branch}"
    )
    result = git_tree._run(
        cwd,
        [
            "fetch",
            "--no-tags",
            "--no-write-fetch-head",
            remote,
            refspec,
        ],
        check=False,
        timeout=180,
    )
    if result.returncode:
        raise RuntimeError(
            f"Fetch 目标分支 {remote}/{base_branch} 失败："
            f"{git_tree._failure_text(result)}"
        )
    target_ref = f"refs/remotes/{remote}/{base_branch}"
    target_sha = git_tree._text(git_tree._run(
        cwd,
        ["rev-parse", "--verify", f"{target_ref}^{{commit}}"],
        check=False,
    )).strip()
    if not target_sha:
        raise RuntimeError(f"远端 {remote} 不存在目标分支 {base_branch}。")
    return target_ref, target_sha


def _registered_worktree(repo_path, binding, expected_branch):
    path = str(binding.get("worktree_path") or "").strip()
    if not path:
        raise RuntimeError("集成工作树绑定缺少工作树路径。")
    if binding.get("branch") != expected_branch:
        raise RuntimeError("集成工作树绑定的分支与固定集成分支不一致。")
    try:
        target, worktree = git_tree._worktree_at(repo_path, path)
    except git_tree.GitError as error:
        raise RuntimeError(f"集成工作树绑定无效：{error}") from error
    if worktree.get("bare"):
        raise RuntimeError("集成工作树不能是裸仓库。")
    if worktree.get("branch") != expected_branch:
        raise RuntimeError(
            "集成工作树当前检出的分支与绑定不一致："
            f"{worktree.get('branch') or '分离 HEAD'}"
        )
    if _branch_at(target) != expected_branch:
        raise RuntimeError("集成工作树当前不在绑定的集成分支上。")
    return target, worktree


def _assert_worktree_ready(repo_path, target, worktree, role):
    if worktree.get("bare"):
        raise RuntimeError(f"{role}不能是裸仓库。")
    if worktree.get("locked"):
        raise RuntimeError(f"{role}已锁定，不能继续。")
    dirty = git_tree._status(repo_path, str(target))
    if dirty is None:
        raise RuntimeError(f"{role}状态不可用：{target}")
    if dirty:
        raise RuntimeError(f"{role}存在 {dirty} 个未保存改动，不能继续。")
    blocker = git_tree._operation_blocker(target)
    if blocker:
        raise RuntimeError(f"{role}存在未完成的 Git 操作（{blocker}），不能继续。")


def _save_binding(conn, repo_key, base_branch, branch, worktree_path,
                  head_sha, existing):
    now = _now()
    with sqlite_runtime.short_transaction(conn, "保存集成工作树绑定"):
        if existing:
            conn.execute(
                """
                UPDATE wb_pr_integration
                SET repo_root=?, base_branch=?, branch=?, worktree_path=?,
                    head_sha=?, updated=?
                WHERE rowid=?
                """,
                (
                    str(repo_key),
                    base_branch,
                    branch,
                    str(worktree_path),
                    head_sha,
                    now,
                    existing["_rowid"],
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO wb_pr_integration(
                    repo_root, base_branch, branch, worktree_path, head_sha,
                    last_pr_number, last_session_id, created, updated
                ) VALUES(?,?,?,?,?,0,'',?,?)
                """,
                (
                    str(repo_key),
                    base_branch,
                    branch,
                    str(worktree_path),
                    head_sha,
                    now,
                    now,
                ),
            )
    return _find_binding(conn, repo_key, base_branch)


def to_public(row):
    """Return a stable public dictionary for a binding row or plain dict."""
    source = _as_dict(row)
    public = {name: source.get(name, "") for name in _PUBLIC_FIELDS}
    public["last_pr_number"] = _coerce_int(public.get("last_pr_number"))
    for name in _PUBLIC_FIELDS:
        if name != "last_pr_number":
            value = public.get(name)
            public[name] = "" if value is None else str(value)
    return public


def ensure_worktree(conn, repo_root, base_branch="main", remote="upstream"):
    """Create, reuse, or claim the sole integration worktree for a target branch."""
    _end_transaction(conn, "准备集成工作树")
    repo_path, repo_key = _repo_path(repo_root)
    base = _base_branch(repo_path, base_branch)
    branch = _integration_branch(base)
    fixed_path = _integration_worktree_path(repo_key)

    with git_tree._repo_lock(str(repo_key)):
        existing = _find_binding(conn, repo_key, base)
        _end_transaction(conn, "读取集成工作树绑定后结束事务")
        worktrees = git_tree._worktrees(repo_path)
        matching = [
            item for item in worktrees
            if not item.get("bare") and item.get("branch") == branch
        ]
        if len(matching) > 1:
            locations = "、".join(
                str(item.get("path") or "未知路径") for item in matching
            )
            raise RuntimeError(
                f"检测到多个工作树检出集成分支 {branch}：{locations}。"
                "请先人工确认并处理重复工作树。"
            )

        if matching:
            target = Path(str(matching[0].get("path") or "")).expanduser()
            try:
                target = target.resolve()
            except OSError as error:
                raise RuntimeError("无法解析已有集成工作树路径。") from error
            if not target.is_dir():
                raise RuntimeError(f"已有集成工作树目录不存在：{target}")
        else:
            occupied = next(
                (
                    item for item in worktrees
                    if not item.get("bare")
                    and item.get("path")
                    and _path_key(item["path"]) == _path_key(fixed_path)
                ),
                None,
            )
            if occupied:
                raise RuntimeError(
                    "集成工作树固定路径已被其他分支占用："
                    f"{occupied.get('branch') or '分离 HEAD'}"
                )

            try:
                _, local_tip = git_tree._branch_tip(repo_path, branch)
            except git_tree.GitError:
                local_tip = ""

            if local_tip:
                create_mode = "existing"
                create_flag = False
                start = local_tip
                base_ref = ""
            else:
                remote_name = _remote_name(repo_path, remote)
                base_ref, remote_sha = _fetch_target(
                    repo_path, remote_name, base,
                )
                create_mode = "branch"
                create_flag = True
                start = remote_sha

            try:
                fixed_path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as error:
                raise RuntimeError(
                    f"无法创建集成工作树父目录：{fixed_path.parent}"
                ) from error
            git_tree.create_worktree(
                repo=str(repo_path),
                path=str(fixed_path),
                branch=branch,
                create=create_flag,
                start=start,
                mode=create_mode,
                base=base_ref,
                conn=conn,
            )
            _end_transaction(conn, "保存工作树基线")
            target = fixed_path

        binding = _save_binding(
            conn,
            repo_key,
            base,
            branch,
            target,
            _head_sha(target),
            existing,
        )
        return to_public(binding)


def sync_target(conn, repo_root, base_branch="main", remote="upstream"):
    """Fetch the remote target branch and fast-forward the integration worktree only."""
    _end_transaction(conn, "准备同步集成工作树")
    repo_path, repo_key = _repo_path(repo_root)
    base = _base_branch(repo_path, base_branch)
    remote_name = _remote_name(repo_path, remote)
    expected_branch = _integration_branch(base)

    with git_tree._repo_lock(str(repo_key)):
        binding = _find_binding(conn, repo_key, base)
        if not binding:
            raise RuntimeError("当前仓库和目标分支没有集成工作树绑定。")
        _end_transaction(conn, "同步目标分支前结束事务")
        target, worktree = _registered_worktree(
            repo_path, binding, expected_branch,
        )
        _assert_worktree_ready(repo_path, target, worktree, "集成工作树")
        before = _head_sha(target)
        target_ref, remote_sha = _fetch_target(target, remote_name, base)

        if before == remote_sha:
            after = before
            action = "none"
            status = "up-to-date"
            message = "集成工作树已经位于目标分支最新提交。"
        elif git_tree._is_ancestor(target, before, remote_sha):
            merged = git_tree._run(
                target,
                ["merge", "--ff-only", remote_sha],
                check=False,
                timeout=180,
            )
            if merged.returncode:
                raise RuntimeError(
                    "目标分支无法快进，未执行 reset、普通 merge、rebase 或强推："
                    f"{git_tree._failure_text(merged)}"
                )
            after = _head_sha(target)
            if after != remote_sha:
                raise RuntimeError(
                    "快进后的集成工作树 HEAD 与远端目标分支不一致。"
                )
            action = "fast-forward"
            status = "updated"
            message = (
                f"集成工作树已快进到 {remote_name}/{base} "
                f"（{before[:7]} → {after[:7]}）。"
            )
        elif git_tree._is_ancestor(target, remote_sha, before):
            raise RuntimeError(
                "集成工作树包含远端目标分支尚未包含的提交。"
                "它只能接收已验证并顺序合入的 PR，拒绝继续使用。"
            )
        else:
            raise RuntimeError(
                "集成工作树与远端目标分支已经分叉，拒绝 reset、普通 merge、"
                "rebase 或强推。"
            )

        binding = _save_binding(
            conn,
            repo_key,
            base,
            expected_branch,
            target,
            after,
            binding,
        )
        return {
            "repo_root": str(repo_key),
            "base_branch": base,
            "branch": expected_branch,
            "worktree_path": str(target),
            "remote": remote_name,
            "target_ref": target_ref,
            "before": before,
            "after": after,
            "action": action,
            "status": status,
            "head_sha": after,
            "binding": to_public(binding),
            "message": message,
        }


def validate_for_merge(conn, session, report):
    """Validate that a PR report was verified against the current integration HEAD."""
    _end_transaction(conn, "校验集成工作树前结束事务")
    session_data = _as_dict(session)
    report_data = _as_dict(report)
    if session_data.get("source_kind") != "github_pr":
        raise RuntimeError("只有远端 GitHub PR 会话可以进入最终集成。")
    if session_data.get("status") != "awaiting_acceptance":
        raise RuntimeError("只有待验收状态的 PR 会话可以进入最终集成。")

    repo_raw = str(session_data.get("repo_root") or "").strip()
    if not repo_raw:
        raise RuntimeError("PR 会话缺少仓库路径。")
    repo_path, repo_key = _repo_path(repo_raw)
    base = _base_branch(repo_path, session_data.get("base_branch") or "main")
    expected_branch = _integration_branch(base)

    pr_head_sha = str(session_data.get("pr_head_sha") or "").strip()
    if not _SHA_PATTERN.fullmatch(pr_head_sha):
        raise RuntimeError("PR 会话缺少有效的 pr_head_sha。")
    report_base = str(report_data.get("base") or "").strip()
    if not _SHA_PATTERN.fullmatch(report_base):
        raise RuntimeError("验证报告缺少有效的 base 提交。")
    report_tree = str(report_data.get("tree") or "").strip()
    if not _SHA_PATTERN.fullmatch(report_tree):
        raise RuntimeError("验证报告缺少有效的目录树记录。")

    with git_tree._repo_lock(str(repo_key)):
        binding = _find_binding(conn, repo_key, base)
        if not binding:
            raise RuntimeError("当前仓库和目标分支没有有效的集成工作树绑定。")
        _end_transaction(conn, "校验集成工作树前结束事务")
        target, worktree = _registered_worktree(
            repo_path, binding, expected_branch,
        )
        _assert_worktree_ready(repo_path, target, worktree, "集成工作树")
        head = _head_sha(target)
        bound_head = str(binding.get("head_sha") or "").strip()
        if not bound_head or bound_head.lower() != head.lower():
            raise RuntimeError(
                "集成工作树绑定已过期，请先同步目标分支并重新验证。"
            )
        resolved_base = _resolve_commit(repo_path, report_base, "验证报告基线")
        if resolved_base.lower() != head.lower():
            raise RuntimeError(
                "验证报告的基线不是当前集成工作树 HEAD，请同步目标分支后重新验证。"
            )
        resolved_pr_head = _resolve_commit(
            repo_path, pr_head_sha, "PR 头提交",
        )
        pr_tree = _resolve_tree(repo_path, resolved_pr_head, "PR 头提交")
        if pr_tree.lower() != report_tree.lower():
            raise RuntimeError(
                "验证报告的目录树与 PR 头提交不一致，请重新验证。"
            )

        public = to_public(binding)
        return {
            "valid": True,
            "ok": True,
            "repo_root": str(repo_key),
            "base_branch": base,
            "branch": expected_branch,
            "worktree_path": str(target),
            "base": head,
            "head_sha": head,
            "tree": pr_tree,
            "pr_head_sha": resolved_pr_head,
            "pr_number": _coerce_int(session_data.get("pr_number")),
            "session_id": str(
                session_data.get("id") or session_data.get("session_id") or ""
            ),
            "binding": public,
        }


def _merged_pr_number(session_data, merge_data):
    nested = merge_data.get("result")
    nested_data = _as_dict(nested) if isinstance(nested, dict) else {}
    for value in (
        merge_data.get("pr_number"),
        merge_data.get("number"),
        nested_data.get("pr_number"),
        nested_data.get("number"),
        session_data.get("delivery_pr_number"),
        session_data.get("pr_number"),
    ):
        number = _coerce_int(value)
        if number > 0:
            return number
    return 0


def record_merge(conn, session, merge_result):
    """Persist a confirmed PR merge, then try to synchronize the target branch."""
    _end_transaction(conn, "记录已合并 PR 前结束事务")
    session_data = _as_dict(session)
    merge_data = _as_dict(merge_result)
    if "merged" in merge_data and not merge_data.get("merged"):
        raise RuntimeError("PR 尚未确认合并，不能记录为已合入。")

    repo_raw = str(
        session_data.get("repo_root") or merge_data.get("repo_root") or ""
    ).strip()
    if not repo_raw:
        raise RuntimeError("已合并 PR 缺少仓库路径。")
    repo_path, repo_key = _repo_path(repo_raw)
    base = _base_branch(repo_path, session_data.get("base_branch") or "main")
    remote_name = str(
        session_data.get("base_remote") or merge_data.get("remote") or "upstream",
    ).strip() or "upstream"
    pr_number = _merged_pr_number(session_data, merge_data)
    session_id = str(
        session_data.get("id")
        or session_data.get("session_id")
        or merge_data.get("session_id")
        or ""
    )

    with git_tree._repo_lock(str(repo_key)):
        binding = _find_binding(conn, repo_key, base)
        if not binding:
            raise RuntimeError("当前仓库和目标分支没有集成工作树绑定，无法记录合入。")
        _end_transaction(conn, "记录已合并 PR 前结束事务")
        with sqlite_runtime.short_transaction(conn, "记录已合并 PR"):
            conn.execute(
                """
                UPDATE wb_pr_integration
                SET last_pr_number=?, last_session_id=?, updated=?
                WHERE rowid=?
                """,
                (pr_number, session_id, _now(), binding["_rowid"]),
            )
        saved = _find_binding(conn, repo_key, base)
        public = to_public(saved)

        try:
            synced = sync_target(
                conn, str(repo_key), base_branch=base, remote=remote_name,
            )
        except Exception as error:
            _end_transaction(conn, "结束合并记录事务")
            message = str(error)
            return {
                "recorded": True,
                "merged": True,
                "repo_root": str(repo_key),
                "base_branch": base,
                "last_pr_number": pr_number,
                "last_session_id": session_id,
                "binding": public,
                "sync_ok": False,
                "sync_status": "failed",
                "sync": {"status": "failed", "message": message, "error": message},
                "message": f"PR 已记录为合入，但同步目标分支失败：{message}",
            }

        _end_transaction(conn, "结束目标分支同步事务")
        latest = _find_binding(conn, repo_key, base)
        sync_info = dict(synced)
        target_status = sync_info.pop("status", "")
        sync_info.update({
            "status": "success",
            "target_status": target_status,
        })
        return {
            "recorded": True,
            "merged": True,
            "repo_root": str(repo_key),
            "base_branch": base,
            "last_pr_number": pr_number,
            "last_session_id": session_id,
            "binding": to_public(latest),
            "sync_ok": True,
            "sync_status": "success",
            "sync": sync_info,
            "message": f"PR #{pr_number} 已记录为合入，并已完成目标分支同步。",
        }


def _active_sessions(conn, repo_key, base_branch):
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='wb_conflict_session'",
    ).fetchone()
    if not exists:
        return []
    columns = {
        row[1] for row in conn.execute("PRAGMA table_info(wb_conflict_session)")
    }
    if "status" not in columns or "repo_root" not in columns:
        return []
    rows = _fetch_dicts(conn, "SELECT * FROM wb_conflict_session")
    wanted = _path_key(repo_key)
    active = []
    for row in rows:
        status = str(row.get("status") or "").strip().casefold()
        if status not in _ACTIVE_SESSION_STATUSES:
            continue
        if _repo_match_key(row.get("repo_root")) != wanted:
            continue
        row_base = str(row.get("base_branch") or "").strip()
        if row_base and row_base != base_branch:
            continue
        active.append(row)
    return active


def remove_for_project(conn, repo_root, base_branch="main", confirm=False):
    """Remove the integration worktree while retaining branches and sessions."""
    if not confirm:
        raise RuntimeError("移除集成工作树需要明确确认（confirm=True）。")
    _end_transaction(conn, "准备移除集成工作树")
    repo_path, repo_key = _repo_path(repo_root)
    base = _base_branch(repo_path, base_branch)
    expected_branch = _integration_branch(base)

    with git_tree._repo_lock(str(repo_key)):
        binding = _find_binding(conn, repo_key, base)
        if not binding:
            return {
                "removed": False,
                "status": "not_found",
                "repo_root": str(repo_key),
                "base_branch": base,
                "branch": "",
                "worktree_path": "",
                "binding": None,
                "branch_retained": False,
                "sessions_preserved": True,
                "cleanup": None,
            }

        active = _active_sessions(conn, repo_key, base)
        if active:
            identifiers = "、".join(
                str(row.get("id") or row.get("session_id") or "未知会话")
                for row in active[:5]
            )
            raise RuntimeError(
                f"仍有运行中的会话（{identifiers}），不能移除集成工作树。"
            )

        target, worktree = _registered_worktree(
            repo_path, binding, expected_branch,
        )
        _assert_worktree_ready(repo_path, target, worktree, "集成工作树")
        _end_transaction(conn, "移除集成工作树前结束事务")
        cleanup = git_tree.delete_worktree(
            repo=str(repo_path), path=str(target),
        )
        branch_result = git_tree._run(
            repo_path,
            ["show-ref", "--verify", f"refs/heads/{expected_branch}"],
            check=False,
        )
        with sqlite_runtime.short_transaction(conn, "删除集成工作树绑定"):
            conn.execute(
                "DELETE FROM wb_pr_integration WHERE rowid=?",
                (binding["_rowid"],),
            )
        public = to_public(binding)
        return {
            "removed": True,
            "status": "removed",
            "repo_root": str(repo_key),
            "base_branch": base,
            "branch": expected_branch,
            "worktree_path": str(target),
            "binding": public,
            "branch_retained": branch_result.returncode == 0,
            "sessions_preserved": True,
            "cleanup": cleanup,
        }
