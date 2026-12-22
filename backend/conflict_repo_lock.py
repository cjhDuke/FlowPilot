"""A single remote Git reference serializes conflict sessions across clones."""
from uuid import uuid4

import git_tree


REF = "refs/tags/flowpilot/conflict-agent-lock"
_GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"}


class LockError(Exception):
    def __init__(self, message, status_code=409):
        super().__init__(message)
        self.status_code = status_code


class LockNotAcquired(LockError):
    """The remote ref was checked and did not contain our ownership value."""


def new_owner(path, session_id, pr_number):
    tree = git_tree._text(git_tree._run(
        path, ["hash-object", "-w", "-t", "tree", "--stdin"],
    )).strip()
    return git_tree._text(git_tree._run(path, [
        "-c", "user.name=FlowPilot", "-c", "user.email=flowpilot@localhost",
        "-c", "commit.gpgsign=false", "commit-tree", tree,
        "-m", f"FlowPilot conflict lock {uuid4()}",
        "-m", f"Session: {session_id}\nOriginal PR: {pr_number or 'unassigned'}",
    ])).strip()


def current(workspace):
    result = git_tree._run(
        workspace["path"], ["ls-remote", "--refs", workspace["base"]["git_url"], REF],
        timeout=25, env=_GIT_ENV,
    )
    return git_tree._text(result).partition("\t")[0].strip()


def _push(workspace, expected, source):
    return git_tree._run(workspace["path"], [
        "push", "--no-follow-tags", "--recurse-submodules=no",
        f"--force-with-lease={REF}:{expected}", workspace["base"]["git_url"], f"{source}:{REF}",
    ], check=False, timeout=25, env=_GIT_ENV)


def acquire(workspace, owner, *, previously_acquired=False):
    existing = current(workspace)
    if existing == owner:
        return
    if previously_acquired:
        raise LockError("当前会话的仓库锁已变化。请核对远端 PR 和锁状态后再继续。")
    if existing:
        raise LockNotAcquired("该仓库已有冲突处理会话持锁，请等待对方完成并合并后重试。")
    result = _push(workspace, "", owner)
    actual = current(workspace)
    if actual == owner:
        return
    if actual:
        raise LockNotAcquired("该仓库已有冲突处理会话持锁，请等待对方完成并合并后重试。")
    detail = _failure(workspace, result) if result.returncode else "远端未确认锁引用，请检查 Git 远端配置。"
    raise LockNotAcquired(f"无法取得远端仓库锁：{detail}", 502)


def release_after_merge(workspace, owner):
    # A retry may observe a successor after our previous deletion succeeded.
    if current(workspace) != owner:
        return
    result = _push(workspace, owner, "")
    if current(workspace) == owner:
        detail = _failure(workspace, result) if result.returncode else "远端仍保留当前锁引用。"
        raise LockError(f"删除远端锁引用失败：{detail}", 502)


def _failure(workspace, result):
    base = workspace["base"]
    return git_tree._failure_text(result).replace(base["git_url"], base["full_name"])
