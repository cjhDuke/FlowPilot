"""A renewable Git lease. Each worker keeps its original version for its entire lifetime."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import threading
import time
from uuid import uuid4

import conflict_repo_lock as remote
import git_tree
import sqlite_runtime

INTERVAL = 30
TIMEOUT = 120
COLUMNS = {
    "repo_lock_version": "INTEGER NOT NULL DEFAULT 0",
    "repo_lock_phase": "TEXT NOT NULL DEFAULT ''",
    "repo_lock_acquired": "TEXT NOT NULL DEFAULT ''",
    "repo_lock_renewed": "TEXT NOT NULL DEFAULT ''",
    "repo_lock_cli_path": "TEXT NOT NULL DEFAULT ''",
}


def now():
    return datetime.now(timezone.utc).isoformat()


def expired(stamp):
    if not stamp:
        return True
    try:
        return time.time() - datetime.fromisoformat(stamp).timestamp() >= TIMEOUT
    except (ValueError, TypeError):
        raise remote.LockError("无法识别仓库锁续期时间。") from None


def audit(db, sid, title, version, reason, actor="FlowPilot", **extra):
    data = dict(version=version, actor=actor, reason=reason, **extra)
    db.execute(
        "INSERT INTO wb_conflict_event(id,session_id,kind,title,detail,data,created) VALUES(?,?,?,?,?,?,?)",
        (str(uuid4()), sid, "progress", title, f"{actor} · v{version} · {reason}",
         json.dumps(data, ensure_ascii=False), now()),
    )
    db.commit()


def mutex(sid):
    return git_tree._repo_lock("conflict-lease:" + sid)


def row(db, sid):
    return dict(db.execute("SELECT * FROM wb_conflict_session WHERE id=?", (sid,)).fetchone())


def metadata(s):
    return dict(session_id=s["id"], pr=s["pr_number"], phase=s["repo_lock_phase"],
                acquired=s["repo_lock_acquired"], renewed=s["repo_lock_renewed"],
                version=s["repo_lock_version"])


def inspect(workspace):
    oid = remote.current(workspace)
    if not oid:
        return None
    info = remote.describe(workspace, oid)
    return dict(info, oid=oid, lost=expired(info.get("renewed")))


def check(db, workspace, sid, version):
    s = row(db, sid)
    sqlite_runtime.release_write_transaction(db, "校验远端仓库锁")
    if (not s["repo_lock_held"] or s["repo_lock_version"] != version
            or s["status"] == "cancelled" or expired(s["repo_lock_renewed"])
            or remote.current(workspace) != s["repo_lock_oid"]):
        raise remote.LockError("仓库锁已失效，旧会话禁止写入、推送和合并，请重新处理。")
    return s


def invalidate(db, s, reason, *, clear, actor="FlowPilot"):
    sid, version = s["id"], s["repo_lock_version"]
    changed = db.execute(
        """UPDATE wb_conflict_session SET repo_lock_held=0,repo_lock_oid=?,
           repo_lock_version=repo_lock_version+1,repo_lock_cli_path='',
           status=CASE WHEN pr_state='merged' THEN status ELSE 'failed' END,
           last_error=?,updated=? WHERE id=? AND repo_lock_version=?""",
        ("" if clear else s["repo_lock_oid"], reason, now(), sid, version),
    )
    if changed.rowcount:
        audit(db, sid, "仓库锁失效", version + 1, reason, actor, previous_version=version)


def expire_if_needed(db, s):
    if s["repo_lock_held"] and expired(s["repo_lock_renewed"]):
        with mutex(s["id"]):
            current = row(db, s["id"])
            if current["repo_lock_held"] and expired(current["repo_lock_renewed"]):
                invalidate(db, current, "仓库锁超时未续期，已失联，请重新处理。", clear=False)


def release(db, workspace, sid, version, reason):
    with mutex(sid):
        s = row(db, sid)
        oid = s["repo_lock_oid"]
        if not oid or version != s["repo_lock_version"]:
            return
        sqlite_runtime.release_write_transaction(db, "释放远端仓库锁")
        try:
            released = remote.release_after_merge(workspace, oid)
            if not released and s["repo_lock_held"]:
                invalidate(db, s, "远端仓库锁已被释放或接管。", clear=True)
                return
        except (remote.LockError, git_tree.GitError) as exc:
            audit(db, sid, "释放仓库锁失败", version, str(exc))
            if s["pr_state"] == "merged":
                raise remote.LockError(f"PR 已合并，仓库锁释放失败：{exc}", 502) from exc
            raise
        db.execute("""UPDATE wb_conflict_session SET repo_lock_held=0,repo_lock_oid='',
                      repo_lock_cli_path='' WHERE id=? AND repo_lock_version=?""", (sid, version))
        if released:
            audit(db, sid, "已释放仓库锁", version, reason)
        else:
            db.commit()


def manual(db, workspace, sid, action, *, takeover_oid="", version=None):
    if not action.confirm or not action.reason.strip() or not action.actor.strip():
        raise remote.LockError("请填写操作者和原因并二次确认。", 422)
    info = inspect(workspace)
    if not info or action.oid != info["oid"]:
        raise remote.LockError("锁已变化，请刷新后重新确认。")
    holder = info["session_id"]
    with mutex(holder):
        local = db.execute("SELECT * FROM wb_conflict_session WHERE id=? AND repo_lock_oid=?",
                           (holder, action.oid)).fetchone()
        if not info["lost"] and (not local or takeover_oid or info["phase"] != "冲突处理"):
            raise remote.LockError("仅可操作失联锁或手动释放本机冲突处理阶段的锁。")
        title = "手动接管仓库锁" if takeover_oid else "手动释放仓库锁"
        remote.replace(workspace, action.oid, takeover_oid)
        if local and (holder != sid or not takeover_oid):
            invalidate(db, dict(local), title + "，请重新处理。", clear=True, actor=action.actor)
        audit(db, sid, title, version or int(info.get("version", 0)) + 1, action.reason, action.actor,
              previous_session=holder, previous_oid=action.oid)


class Lease:
    def __init__(self, connect, workspace, session, *, version=None):
        self.connect = connect
        self.workspace = workspace
        self.sid = session["id"]
        self.version = version if version is not None else max(
            session["repo_lock_version"] + 1, time.time_ns() // 1_000_000,
        )
        self.acquired = None
        self.stop = threading.Event()

    def acquire(self, db, phase, takeover=None):
        sid = self.sid
        with mutex(sid):
            s = row(db, sid)
            if s["repo_lock_oid"] and (not takeover or takeover.oid != s["repo_lock_oid"]):
                raise remote.LockError("当前会话仍有关联的仓库锁，请先检查并释放。")
            if takeover:
                info = inspect(self.workspace)
                if not info or not info["lost"] or info["oid"] != takeover.oid:
                    raise remote.LockError("仓库锁已变化，请刷新后重新确认。")
                self.version = max(self.version, int(info.get("version", 0)) + 1)
            stamp = self.acquired = now()
            s.update(repo_lock_version=self.version, repo_lock_phase=phase,
                     repo_lock_acquired=stamp, repo_lock_renewed=stamp)
            sqlite_runtime.release_write_transaction(db, "获取远端仓库锁")
            owner = remote.new_owner(self.workspace["path"], sid, s["pr_number"], metadata(s))
            # Keep the candidate for recovery even if the push response is lost.
            db.execute("""UPDATE wb_conflict_session SET repo_lock_repo=?,repo_lock_oid=?,
                          repo_lock_version=?,repo_lock_phase=?,repo_lock_acquired=?,repo_lock_renewed=?
                          WHERE id=?""",
                       (self.workspace["base"]["full_name"].casefold(), owner,
                        self.version, phase, stamp, stamp, sid))
            db.commit()
            if takeover:
                manual(db, self.workspace, sid, takeover, takeover_oid=owner, version=self.version)
            else:
                remote.acquire(self.workspace, owner)
            db.execute("UPDATE wb_conflict_session SET repo_lock_held=1 WHERE id=?", (sid,))
            audit(db, sid, "已取得远端仓库锁", self.version, phase)

    def renew(self, db, phase=None, *, expected_oid=None):
        with mutex(self.sid):
            s = self.check(db)
            if expected_oid and s["repo_lock_oid"] != expected_oid:
                raise remote.LockError("锁引用已变化，请刷新后重试。")
            s.update(repo_lock_renewed=now(), repo_lock_phase=phase or s["repo_lock_phase"])
            sqlite_runtime.release_write_transaction(db, "续期远端仓库锁")
            oid = remote.new_owner(self.workspace["path"], self.sid, s["pr_number"], metadata(s))
            remote.replace(self.workspace, s["repo_lock_oid"], oid)
            db.execute("""UPDATE wb_conflict_session SET repo_lock_oid=?,repo_lock_renewed=?,
                          repo_lock_phase=? WHERE id=? AND repo_lock_version=?""",
                       (oid, s["repo_lock_renewed"], s["repo_lock_phase"], self.sid, self.version))
            db.commit()

    def check(self, db):
        with mutex(self.sid):
            return check(db, self.workspace, self.sid, self.version)

    def heartbeat(self):
        while not self.stop.wait(INTERVAL):
            with self.connect() as db:
                try:
                    self.renew(db)
                except (remote.LockError, git_tree.GitError) as exc:
                    with mutex(self.sid):
                        s = row(db, self.sid)
                        if s["repo_lock_held"] and s["repo_lock_version"] == self.version:
                            invalidate(db, s, f"仓库锁续期失败，已失联：{exc}", clear=False)
                    return

    @contextmanager
    def holding(self, db, phase, takeover=None):
        thread = threading.Thread(target=self.heartbeat, daemon=True)
        try:
            self.acquire(db, phase, takeover)
            thread.start()
            yield self
        finally:
            self.stop.set()
            if thread.ident is not None:
                thread.join()
            # A timed-out local lease is fenced but its old ref may still need cleanup.
            s = row(db, self.sid)
            fenced = not s["repo_lock_held"] and self.acquired == s["repo_lock_acquired"]
            if s["repo_lock_oid"] and (self.version == s["repo_lock_version"] or fenced):
                release(db, self.workspace, self.sid, s["repo_lock_version"], phase + "结束")
