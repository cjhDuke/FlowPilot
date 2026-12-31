"""A local repository turn shared by local, batch and remote conflict runs."""
from contextlib import contextmanager
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import git_tree


COLUMNS = {
    "repo_lock_version": "INTEGER NOT NULL DEFAULT 0",
    "repo_lock_remote_version": "INTEGER NOT NULL DEFAULT 0",
    "repo_lock_phase": "TEXT NOT NULL DEFAULT ''",
    "repo_lock_acquired": "TEXT NOT NULL DEFAULT ''",
    "repo_lock_renewed": "TEXT NOT NULL DEFAULT ''",
    "repo_lock_cli_path": "TEXT NOT NULL DEFAULT ''",
}


class LockError(RuntimeError):
    def __init__(self, message, status_code=409):
        super().__init__(message)
        self.status_code = status_code


def row(db, session_id):
    value = db.execute(
        "SELECT * FROM wb_conflict_session WHERE id=?", (session_id,),
    ).fetchone()
    if value is None:
        raise LockError("冲突会话不存在。", 404)
    return dict(value)


def mutex(key):
    return git_tree._repo_lock("conflict-write:" + str(key))


class RepoLease:
    """Fence one repository turn with a process lease and a DB version."""

    def __init__(self, repo_root, session, *, workspace=None):
        self.repo_root = str(repo_root or session.get("repo_root") or ".")
        self.workspace = workspace
        self.sid = session["id"]
        self.version = int(session.get("repo_lock_version") or 0) + 1

    @contextmanager
    def holding(self, db, process_lease, phase):
        # Key by the repository's common Git directory, so linked worktrees
        # from different workspaces still exclude one another.
        repo_key = git_tree._repo_key(self.repo_root)
        key = uuid5(NAMESPACE_URL, str(repo_key).casefold())
        root = Path.home() / ".codex" / "worktrees" / "flowpilot-conflict-leases"
        root.mkdir(parents=True, exist_ok=True)
        with process_lease(root / "repo", str(key)) as acquired:
            if not acquired:
                raise LockError("该仓库已有冲突执行轮次持锁。")
            changed = db.execute(
                """UPDATE wb_conflict_session
                   SET repo_lock_version=?,repo_lock_phase=?,repo_lock_held=1,
                       repo_lock_cli_path='',repo_lock_oid='',
                       repo_lock_remote_version=0,repo_lock_acquired='',
                       repo_lock_renewed=''
                   WHERE id=? AND turn_claimed=1 AND repo_lock_version=?
                     AND status IN ('queued','running','awaiting_acceptance')""",
                (self.version, phase, self.sid, self.version - 1),
            )
            db.commit()
            if not changed.rowcount:
                raise LockError("仓库执行轮次已变化，请重新排队。")
            try:
                self.check(db)
                yield self
            finally:
                db.execute(
                    """UPDATE wb_conflict_session
                       SET repo_lock_held=0,repo_lock_phase='',repo_lock_cli_path=''
                       WHERE id=? AND repo_lock_version=?""",
                    (self.sid, self.version),
                )
                db.commit()

    def check(self, db):
        current = row(db, self.sid)
        if (
            not current.get("turn_claimed")
            or int(current.get("repo_lock_version") or 0) != self.version
            or not current.get("repo_lock_held")
            or current.get("status") in (
                "cancelled", "paused", "cancelling", "terminated",
            )
        ):
            raise LockError("仓库执行轮次已失效，拒绝写入。")
        return current
