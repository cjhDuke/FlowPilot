"""Keep CLI writes in a per-run clone with no push remote until the lease is checked."""
from contextlib import contextmanager, nullcontext
import filecmp
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from time import sleep

import check_runner
import git_tree
import conflict_lease
import worktree_env
from conflict_test_triage import _git, _paths


class CorrectableEdit(RuntimeError):
    """An incomplete edit in the isolated copy. No real worktree changes yet."""


def _snapshot(path):
    return (_git(path, "rev-parse", "HEAD"), _git(path, "ls-files", "-s", "-z"),
            git_tree._run(path, ["diff", "--binary", "--no-ext-diff", "--no-textconv"],
                          timeout=120).stdout)


def _populate(path, clone, branch, extra_refs=None):
    _git(path, "clone", "-c", "core.longpaths=true", "--shared", "--no-tags", "--single-branch", "-b", branch,
         "--", str(path), str(clone))
    for name, value in (extra_refs or {}).items():
        if not name or not value:
            continue
        if git_tree._run(
                clone, ["cat-file", "-e", f"{value}^{{commit}}"], check=False,
        ).returncode:
            git_tree._run(
                clone,
                ["fetch", "--no-tags", "--no-write-fetch-head", "origin",
                 f"+{name}:{name}"],
                check=False,
                timeout=120,
            )
        if git_tree._run(
                clone, ["cat-file", "-e", f"{value}^{{commit}}"], check=False,
        ).returncode:
            raise RuntimeError("隔离目录缺少批次引用：" + name)
        _git(clone, "update-ref", name, value)
    _git(clone, "remote", "remove", "origin")
    # Preserve the unmerged stages and prior retry edits even if they match HEAD.
    index = path / _git(path, "rev-parse", "--git-path", "index").strip()
    shutil.copyfile(index, clone / ".git" / "index")
    unresolved = _paths(path, "diff", "--name-only", "--diff-filter=U", "-z")
    changed = _paths(path, "diff", "--no-renames", "--name-only", "-z", "HEAD")
    for name in changed | unresolved:
        src, target = path / name, clone / name
        if target.is_file() or target.is_symlink():
            target.unlink()
        if src.is_file() or src.is_symlink():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target, follow_symlinks=False)
    return unresolved


def _ensure_commit_identity(clone):
    name = git_tree._run(clone, ["config", "--get", "user.name"], check=False)
    email = git_tree._run(clone, ["config", "--get", "user.email"], check=False)
    if not git_tree._text(name).strip():
        _git(clone, "config", "user.name", "FlowPilot")
    if not git_tree._text(email).strip():
        _git(clone, "config", "user.email", "flowpilot@localhost")


@contextmanager
def isolated(db, lease, session, report):
    path = Path(session["worktree_path"])
    batch_mode = session.get("source_kind") == "batch"
    if not batch_mode:
        before = _snapshot(path)
    else:
        if _paths(path, "status", "--porcelain", "-z"):
            raise CorrectableEdit(
                "集成工作树存在未提交改动，已保留现场；请先核对并提交后再请求交付。"
            )
        before = (
            _git(path, "rev-parse", "HEAD").strip(),
            _git(path, "rev-parse", "HEAD^{tree}").strip(),
            "",
        )
    extra_refs = {
        item["ref"]: item.get("head_sha")
        for item in ((report.get("batch_context") or {}).get("items") or [])
        if item.get("ref") and item.get("head_sha")
    }
    context = report.get("batch_context") or {}
    if batch_mode and context.get("target_ref"):
        extra_refs[context["target_ref"]] = context["target_sha"]
    # A stopped batch may have MERGE_HEAD, staged resolutions or an unfinished edit.
    # Keep its private, remote-free checkout at a stable path for the next CLI turn.
    draft = path.parent.parent / ("edit-" + lease.sid[:16]) if batch_mode else None
    directory = nullcontext(draft) if batch_mode else TemporaryDirectory(prefix="fp-conflict-")
    with directory as directory_path:
        clone = Path(directory_path).resolve()
        if batch_mode and draft.exists():
            if (draft.is_symlink() or clone.parent != path.resolve().parent.parent
                    or not (clone / ".git").is_dir()
                    or _git(clone, "remote").strip()
                    or _git(clone, "symbolic-ref", "--short", "HEAD").strip() != session["branch"]
                    or not git_tree._is_ancestor(clone, before[0], "HEAD")):
                raise RuntimeError("保留的编辑目录与批次历史不一致，拒绝覆盖。")
            for name, value in extra_refs.items():
                _git(clone, "update-ref", name, value)
            unresolved = set()
        else:
            unresolved = _populate(path, clone, session["branch"], extra_refs)
        if batch_mode:
            _ensure_commit_identity(clone)
        worktree_env.link_shared_env(path, clone)
        try:
            with conflict_lease.mutex(lease.sid):
                lease.check(db)
                db.execute("UPDATE wb_conflict_session SET repo_lock_cli_path=? WHERE id=?",
                           (str(clone), lease.sid))
                db.commit()
            if batch_mode:
                yield clone, lambda: _apply_batch(db, lease, path, clone, session, before)
            else:
                yield clone, lambda: _apply(db, lease, path, clone, report, before, unresolved)
        finally:
            worktree_env.unlink_shared_env(clone)


@contextmanager
def isolated_readonly(session):
    path = Path(session["worktree_path"])
    with TemporaryDirectory(prefix="fp-selection-") as directory:
        clone = Path(directory).resolve()
        _populate(path, clone, session["branch"])
        yield clone


def staging_error(stderr, attempts):
    # Git's last line ("fatal: updating files failed") omits the rejected path.
    detail = re.sub(r"(?i)(https?://)[^/\s]+@", r"\1[已隐藏]@", stderr)
    lines = [line.strip() for line in check_runner._redact(detail).splitlines() if line.strip()]
    if len(lines) > 1 and lines[-1].lower() == "fatal: updating files failed":
        lines.pop()
    reason = "\n".join(lines[-6:])[:1400] or "Git 未返回具体原因。"
    return (f"隔离副本暂存失败（git add，共尝试 {attempts} 次），未写回 PR 工作树。"
            f"请检查文件占用和读写权限。\n{reason}")


def _stage_edits(clone, edits, env, guard):
    args = ["--literal-pathspecs", "add", "--", *sorted(edits)]
    for attempt, delay in enumerate((0, 0.25, 0.75, 1.5), 1):
        if delay:
            sleep(delay)
            guard()
        result = git_tree._run(clone, args, check=False, timeout=120, env=env)
        if not result.returncode:
            return
        stderr = result.stderr.decode("utf-8", "replace")
        if not re.search(r"permission denied|access is denied|sharing violation|"
                         r"resource (?:temporarily unavailable|busy)|used by another process|"
                         r"拒绝访问|另一个程序正在使用", stderr, re.I):
            break
    raise RuntimeError(staging_error(stderr, attempt))


def _checked_tree(clone, edits, guard):
    # Keep the CLI index intact for a possible correction in this same directory.
    with TemporaryDirectory(prefix="fp-index-") as directory:
        env = {}
        if edits:
            index = Path(directory) / "index"
            shutil.copyfile(clone / ".git" / "index", index)
            env["GIT_INDEX_FILE"] = str(index)
            _stage_edits(clone, edits, env, guard)
        checked = git_tree._run(clone, ["diff", "--cached", "--check"], check=False, env=env)
        if checked.returncode == 2:
            raise CorrectableEdit("冲突标记或空白错误：" + git_tree._text(checked)[:1600])
        if checked.returncode:
            raise RuntimeError("无法安全检查隔离副本差异。")
        if edits:
            return git_tree._text(git_tree._run(clone, ["write-tree"], timeout=120, env=env)).strip()


def _check_edit_scope(clone, report, before, edits):
    if _git(clone, "rev-parse", "HEAD").strip() != report["head"]:
        raise RuntimeError("Agent 改变了 HEAD，拒绝写回。")
    if _git(clone, "ls-files", "-s", "-z") != before[1]:
        raise RuntimeError("Agent 改变了暂存区，拒绝写回。")
    for name in edits:
        dst = clone / name
        if dst.is_symlink() or not dst.is_file() or dst.resolve() != dst:
            raise CorrectableEdit(f"{name} 已删除或不是隔离目录内的普通文件，无法写回。")


def _apply(db, lease, path, clone, report, before, unresolved):
    # Relative to the copied index, not HEAD. Already staged merge changes stay untouched.
    edits = unresolved | _paths(clone, "diff", "--no-renames", "--name-only", "-z")

    def guard():
        lease.check(db)
        _check_edit_scope(clone, report, before, edits)

    guard()
    for name in unresolved:
        src, dst = path / name, clone / name
        if src.is_symlink() or not src.is_file() or filecmp.cmp(src, dst, shallow=False):
            raise CorrectableEdit(f"{name} 未标记为已解决，无法确认冲突处理结果。")
    tree = _checked_tree(clone, edits, guard)
    if not tree:
        return
    with conflict_lease.mutex(lease.sid):
        lease.check(db)
        if before != _snapshot(path):
            raise RuntimeError("CLI 执行期间工作树发生变化，拒绝写回。")
        _git(path, "fetch", "--no-tags", "--no-write-fetch-head", "--", str(clone), tree)
        lease.check(db)
        _git(path, "--literal-pathspecs", "restore", "--source", tree, "--staged",
             "--worktree", "--", *sorted(edits))


def _apply_batch(db, lease, path, clone, session, before):
    branch = str(session.get("branch") or "")
    before_head, before_tree, _ = before

    def guard():
        lease.check(db)
        if (_git(path, "symbolic-ref", "--short", "HEAD").strip() != branch
                or _git(path, "rev-parse", "HEAD").strip() != before_head
                or _git(path, "rev-parse", "HEAD^{tree}").strip() != before_tree
                or _paths(path, "status", "--porcelain", "-z")):
            raise RuntimeError("Agent 执行期间集成工作树发生变化，拒绝写回。")

    guard()
    current_branch = git_tree._text(git_tree._run(
        clone, ["symbolic-ref", "--short", "-q", "HEAD"], check=False,
    )).strip()
    if current_branch != branch:
        raise RuntimeError("Agent 切换了集成分支或进入分离 HEAD，拒绝写回。")
    clone_head = _git(clone, "rev-parse", "HEAD").strip()
    if (git_tree._run(clone, ["merge-base", "--is-ancestor", before_head, clone_head],
                      check=False).returncode):
        raise RuntimeError("Agent 改写了已有集成分支历史，拒绝写回。")
    unresolved = _paths(clone, "diff", "--name-only", "--diff-filter=U", "-z")
    if unresolved:
        raise CorrectableEdit(
            "集成分支仍有未解决的冲突：" + "、".join(sorted(unresolved))[:800]
        )
    if _paths(clone, "status", "--porcelain", "-z"):
        raise CorrectableEdit("仍有未提交的文件。请核对范围并自行提交本批次改动，勿纳入临时文件。")
    if clone_head == before_head:
        return {"applied": False, "head": before_head, "tree": before_tree}
    tree = _git(clone, "rev-parse", "HEAD^{tree}").strip()
    guard()
    _git(path, "fetch", "--no-tags", "--no-write-fetch-head", "--", str(clone), clone_head)
    guard()
    if not git_tree._is_ancestor(path, before_head, clone_head):
        raise RuntimeError("导入的历史与当前集成分支不符。")
    checked = git_tree._run(path, ["diff", "--check", before_head, clone_head], check=False)
    if checked.returncode:
        raise CorrectableEdit("集成提交包含冲突标记或空白错误：" + git_tree._text(checked)[:1200])
    with conflict_lease.mutex(lease.sid):
        guard()
        _git(path, "merge", "--ff-only", "--no-overwrite-ignore", clone_head)
    if _git(path, "rev-parse", "HEAD").strip() != clone_head:
        raise RuntimeError("写回后的集成分支 HEAD 与 Agent 提交不一致。")
    return {"applied": True, "head": clone_head, "tree": tree}
