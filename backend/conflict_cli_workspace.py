"""Keep CLI Git work in a per-run clone with no configured remote."""
from contextlib import contextmanager
from pathlib import Path
import shutil

import conflict_lease
import git_tree
import worktree_env

_git = git_tree.output
_paths = git_tree.paths


class CorrectableEdit(RuntimeError):
    """The isolated checkout still needs the Agent to finish or clean it."""


def _populate(path, clone, branch, extra_refs=None):
    _git(path, "clone", "-c", "core.longpaths=true", "--shared", "--no-tags",
         "--single-branch", "-b", branch, "--", str(path), str(clone))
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
    # Preserve the unmerged index and any tracked edits for a retry.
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


def _ensure_commit_identity(clone):
    name = git_tree._run(clone, ["config", "--get", "user.name"], check=False)
    email = git_tree._run(clone, ["config", "--get", "user.email"], check=False)
    if not git_tree._text(name).strip():
        _git(clone, "config", "user.name", "FlowPilot")
    if not git_tree._text(email).strip():
        _git(clone, "config", "user.email", "flowpilot@localhost")


def _assert_remote_free(clone):
    remotes = _git(clone, "remote").strip()
    config = git_tree._run(
        clone, ["config", "--local", "--get-regexp", r"^remote\."], check=False,
    )
    configured = git_tree._text(config).strip()
    if remotes or configured or config.returncode not in (0, 1):
        raise RuntimeError(
            "隔离编辑目录出现了远端配置，已拒绝写回；候选工作树、分支和提交均已保留。"
        )


@contextmanager
def isolated(db, lease, session, report):
    path = Path(session["worktree_path"])
    batch_mode = session.get("source_kind") == "batch"
    local_mode = session.get("source_kind") == "local_worktree"
    if _paths(path, "status", "--porcelain", "-z"):
        raise CorrectableEdit(
            ("候选工作树" if local_mode else "集成工作树")
            + "存在未提交改动，已保留现场；请先核对并提交后再请求交付。"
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
    if local_mode:
        extra_refs.update({
            "refs/flowpilot/local-source": session.get("local_head") or "",
            "refs/flowpilot/local-target": session.get("local_base") or "",
        })
    extra_refs.update({
        str(name): str(value)
        for name, value in (report.get("agent_refs") or {}).items()
        if name and value
    })
    draft_parent = path.resolve().parent
    draft = draft_parent / ("edit-" + lease.sid[:16])
    clone = draft.resolve()
    if draft.exists():
        if (
            draft.is_symlink() or clone.parent != draft_parent
            or not (clone / ".git").is_dir()
            or _git(clone, "symbolic-ref", "--short", "HEAD").strip() != session["branch"]
            or not git_tree._is_ancestor(clone, before[0], "HEAD")
        ):
            raise RuntimeError("保留的编辑目录与候选历史不一致，拒绝覆盖。")
        _assert_remote_free(clone)
        for name, value in extra_refs.items():
            _git(clone, "update-ref", name, value)
    else:
        _populate(path, clone, session["branch"], extra_refs)
    _ensure_commit_identity(clone)
    worktree_env.link_shared_env(path, clone)
    try:
        with conflict_lease.mutex(lease.sid):
            lease.check(db)
            db.execute(
                "UPDATE wb_conflict_session SET repo_lock_cli_path=? WHERE id=?",
                (str(clone), lease.sid),
            )
            db.commit()
        yield clone, lambda: _apply_batch(db, lease, path, clone, session, before)
    finally:
        worktree_env.unlink_shared_env(clone)


def _apply_batch(db, lease, path, clone, session, before):
    branch = str(session.get("branch") or "")
    before_head, before_tree, _ = before

    def guard():
        lease.check(db)
        _assert_remote_free(clone)
        if (
            _git(path, "symbolic-ref", "--short", "HEAD").strip() != branch
            or _git(path, "rev-parse", "HEAD").strip() != before_head
            or _git(path, "rev-parse", "HEAD^{tree}").strip() != before_tree
            or _paths(path, "status", "--porcelain", "-z")
        ):
            raise RuntimeError("Agent 执行期间集成工作树发生变化，拒绝写回。")

    guard()
    current_branch = git_tree._text(git_tree._run(
        clone, ["symbolic-ref", "--short", "-q", "HEAD"], check=False,
    )).strip()
    if current_branch != branch:
        raise RuntimeError("Agent 切换了候选分支或进入分离 HEAD，拒绝写回。")
    clone_head = _git(clone, "rev-parse", "HEAD").strip()
    if git_tree._run(
        clone, ["merge-base", "--is-ancestor", before_head, clone_head], check=False,
    ).returncode:
        raise RuntimeError("Agent 改写了已有候选历史，拒绝写回。")
    unresolved = _paths(clone, "diff", "--name-only", "--diff-filter=U", "-z")
    if unresolved:
        raise CorrectableEdit(
            "候选分支仍有未解决的冲突：" + "、".join(sorted(unresolved))[:800]
        )
    if _paths(clone, "status", "--porcelain", "-z"):
        raise CorrectableEdit("仍有未提交的文件。请核对范围并自行提交候选改动，勿纳入临时文件。")
    if clone_head == before_head:
        return {"applied": False, "head": before_head, "tree": before_tree}
    tree = _git(clone, "rev-parse", "HEAD^{tree}").strip()
    guard()
    _git(path, "fetch", "--no-tags", "--no-write-fetch-head", "--", str(clone), clone_head)
    guard()
    if not git_tree._is_ancestor(path, before_head, clone_head):
        raise RuntimeError("导入的历史与当前候选分支不符。")
    checked = git_tree._run(path, ["diff", "--check", before_head, clone_head], check=False)
    if checked.returncode:
        raise CorrectableEdit("候选提交包含冲突标记或空白错误：" + git_tree._text(checked)[:1200])
    with conflict_lease.mutex(lease.sid):
        guard()
        _git(path, "merge", "--ff-only", "--no-overwrite-ignore", clone_head)
    if _git(path, "rev-parse", "HEAD").strip() != clone_head:
        raise RuntimeError("写回后的候选分支 HEAD 与 Agent 提交不一致。")
    return {"applied": True, "head": clone_head, "tree": tree}
