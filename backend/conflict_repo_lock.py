"""A single remote Git reference serializes conflict sessions across clones."""
import json
import time

import conflict_recovery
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


def new_owner(path, session_id, pr_number, metadata=None):
    tree = git_tree._text(git_tree._run(
        path, ["hash-object", "-w", "-t", "tree", "--stdin"],
    )).strip()
    return git_tree._text(git_tree._run(path, [
        "-c", "user.name=FlowPilot", "-c", "user.email=flowpilot@localhost",
        "-c", "commit.gpgsign=false", "commit-tree", tree,
        "-m", f"FlowPilot conflict lock {uuid4()}",
        "-m", json.dumps(metadata or {"session_id": session_id, "pr": pr_number}),
    ])).strip()


def remote_refs(workspace, *refs):
    for attempt in range(2):
        try:
            result = git_tree._run(
                workspace["path"], ["ls-remote", "--refs", workspace["base"]["git_url"], *refs],
                timeout=25, env=_GIT_ENV,
            )
            break
        except git_tree.GitError as exc:
            if attempt or not (getattr(exc, "timed_out", False) or conflict_recovery.transient(exc)):
                raise
            time.sleep(1)
    return {name: oid for oid, name in (line.split("\t", 1) for line in git_tree._text(result).splitlines())}


def current(workspace, ref=REF):
    return remote_refs(workspace, ref).get(ref, "")


def inspect(workspace, ref=REF):
    oid = current(workspace, ref)
    if not oid:
        return None
    return dict(describe(workspace, oid), oid=oid)


def _push(workspace, expected, source):
    return git_tree._run(workspace["path"], [
        "push", "--no-follow-tags", "--recurse-submodules=no",
        f"--force-with-lease={REF}:{expected}", workspace["base"]["git_url"], f"{source}:{REF}",
    ], check=False, timeout=25, env=_GIT_ENV)


def acquire(workspace, owner, *, previously_acquired=False):
    if previously_acquired:
        if current(workspace) == owner:
            return
        raise LockError("当前会话的仓库锁已变化。请核对远端 PR 和锁状态后再继续。")
    # The empty expected oid makes creation atomic even when another client races us.
    result = _push(workspace, "", owner)
    if not result.returncode:
        return
    actual = current(workspace)
    if actual == owner:
        return
    if actual:
        raise LockNotAcquired("该仓库已有冲突处理会话持锁，请等待处理或合并阶段结束后重试。")
    detail = _failure(workspace, result)
    raise LockNotAcquired(f"无法取得远端仓库锁：{detail}", 502)


def describe(workspace, oid):
    path = workspace["path"]
    args = ["show", "-s", "--format=%b", oid]
    result = git_tree._run(path, args, check=False)
    if result.returncode:
        git_tree._run(path, ["fetch", "--no-tags", "--no-write-fetch-head", "--",
                             workspace["base"]["git_url"], REF], timeout=25, env=_GIT_ENV)
        result = git_tree._run(path, args)
    message = git_tree._text(result)
    if message.startswith("Session: "):  # Pre-lease FlowPilot lock
        return {"session_id": message.splitlines()[0][9:], "phase": "旧版锁"}
    try:
        data = json.loads(message)
    except ValueError as exc:
        raise LockError("无法识别远端锁记录。") from exc
    if not isinstance(data, dict) or not isinstance(data.get("session_id"), str):
        raise LockError("无效的远端锁记录。")
    return data


def replace(workspace, expected, source):
    for attempt in range(2):
        try:
            result = _push(workspace, expected, source)
            if not result.returncode:
                return
            detail = _failure(workspace, result)
            retry = conflict_recovery.transient(detail)
        except git_tree.GitError as exc:
            detail = str(exc)
            retry = getattr(exc, "timed_out", False) or conflict_recovery.transient(detail)
        actual = current(workspace)
        if actual == source:
            return
        if attempt or actual != expected or not retry:
            raise LockError("仓库锁已变化或更新失败：" + detail)
        time.sleep(1)


def release_after_merge(workspace, owner):
    # A retry may observe a successor after our previous deletion succeeded.
    if current(workspace) != owner:
        return False
    result = _push(workspace, owner, "")
    if result.returncode:
        if current(workspace) != owner:
            return False
        detail = _failure(workspace, result)
        raise LockError(f"删除远端锁引用失败：{detail}", 502)
    return True


def release_if_owned(workspace, session_id, version, *, attempts=2):
    """Delete the remote lock only when its owner identity still matches.

    The commit OID changes on every renewal, so ownership is checked against the
    metadata (session_id and version) stored in the lock commit. The delete uses
    the OID observed immediately before `_push` so a concurrent successor is
    never removed.
    """
    expected_version = int(version or 0)
    last = None
    for _ in range(max(1, int(attempts))):
        info = inspect(workspace)
        if not info:
            return {"status": "missing", "oid": "", "owner": None}
        if (info.get("session_id") != session_id
                or int(info.get("version") or 0) != expected_version):
            return {"status": "foreign", "oid": info["oid"], "owner": info}
        observed = info["oid"]
        result = _push(workspace, observed, "")
        if not result.returncode:
            return {"status": "released", "oid": observed, "owner": info}
        last = result
        latest = inspect(workspace)
        if not latest:
            # The previous delete may have succeeded even though its response failed.
            return {"status": "released", "oid": observed, "owner": info}
        if (latest.get("session_id") != session_id
                or int(latest.get("version") or 0) != expected_version):
            return {"status": "foreign", "oid": latest["oid"], "owner": latest}
    detail = _failure(workspace, last)
    raise LockError(f"删除远端锁引用失败：{detail}", 502)


def _failure(workspace, result):
    base = workspace["base"]
    return git_tree._failure_text(result).replace(base["git_url"], base["full_name"])
