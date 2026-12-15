"""Local change requests with separate approval for single-range external edits."""
import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field, StrictBool

import change_files
import change_git
import change_agent
import aliyun_adapter
import codex_adapter
from repositories import _git

SCHEMA = """
CREATE TABLE IF NOT EXISTS wb_change(
    id TEXT PRIMARY KEY, repository_id TEXT NOT NULL, status TEXT NOT NULL, data TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS wb_change_writer ON wb_change(repository_id)
    WHERE status IN ('running','cancelling','delivering','discarding');
CREATE TABLE IF NOT EXISTS wb_change_event(
    seq INTEGER PRIMARY KEY, task TEXT, created TEXT, status TEXT, digest TEXT,
    request_id TEXT UNIQUE, action TEXT, detail TEXT);
"""
ACTIVE = ('running', 'cancelling', 'delivering', 'discarding')


class Edit(BaseModel, extra="forbid"):
    kind: Literal["add", "modify", "delete", "rename"]
    path: str = Field(min_length=1, max_length=512)
    to: str | None = Field(default=None, max_length=512)
    content: str | None = Field(default=None, max_length=200000)


class Selection(BaseModel, extra="forbid"):
    path: str = Field(min_length=1, max_length=512)
    start: int = Field(strict=True, ge=1)
    end: int = Field(strict=True, ge=1)


class Plan(BaseModel, extra="forbid"):
    repository_id: str
    goal: str = Field(min_length=1, max_length=2000, pattern=r"\S")
    acceptance: str = Field(default="", max_length=2000)
    target: str = Field(default="", max_length=160)
    executor: Literal["offline", "aliyun", "codex"] = "offline"
    selection: Selection | None = None
    ops: list[Edit] = Field(default_factory=list, max_length=40)


class Decision(BaseModel, extra="forbid"):
    request_id: UUID
    digest: str = Field(pattern="^[0-9a-f]{64}$")
    confirmed: StrictBool
    allow_external: StrictBool = False
    approval: str = Field(default="", max_length=64)


class Revision(BaseModel, extra="forbid"):
    request_id: UUID
    digest: str = Field(pattern="^[0-9a-f]{64}$")
    confirmed: StrictBool
    feedback: str = Field(min_length=1, max_length=2000, pattern=r"\S")
    ops: list[Edit] = Field(default_factory=list, max_length=40)


def workspace_id(t):
    return t.get("workspace_id", t["id"])


def digest(task):
    # Include task identity, source, scope, candidate and target in every decision.
    body = {k: v for k, v in task.items() if k not in ("digest", "error", "extras")}
    if task["status"] == "running":
        body.pop("workspace", None)  # Cancellation remains valid while checkout completes.
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def load(conn, key):
    row = conn.execute("SELECT data FROM wb_change WHERE id=?", (key,)).fetchone()
    if not row:
        raise HTTPException(404, "修改任务不存在")
    return json.loads(row[0])


def save(conn, task, status, action=None, decision=None):
    task["status"] = status
    task["digest"] = digest(task)
    conn.execute("""INSERT INTO wb_change VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                    status=excluded.status,data=excluded.data""",
                 (task["id"], task["repository_id"], status, json.dumps(task)))
    conn.execute("""INSERT INTO wb_change_event(task,created,status,digest,request_id,action,detail)
                    VALUES(?,?,?,?,?,?,?)""",
                 (task["id"], datetime.now(timezone.utc).isoformat(), status,
                  decision.digest if decision else task["digest"],
                  str(decision.request_id) if decision else None, action, task["error"]))


def root_for(conn, key):
    row = conn.execute("SELECT root FROM wb_repo WHERE id=?", (key,)).fetchone()
    if not row:
        raise HTTPException(409, "仓库绑定已失效")
    return row[0]


def inspect_again(t):
    info = change_git.inspect(t["root"], t["target"])
    if any(info[k] != t[k] for k in ("head", "branch", "target_old")):
        raise ValueError("起点或目标分支已变化，请重新预览。")


def extra_files(path):
    # Include ignored files. Their presence also prevents cleanup.
    return [s.decode("utf-8", "replace") for s in
            _git(path, "ls-files", "--others", "-z").split(b"\0") if s]


def verify_candidate(t):
    change_git.verify(t["root"], t["workspace"], t["head"], workspace_id(t))
    change_files.check(t["workspace"], t["head"], t["candidate"])
    files = change_files.diff(t["root"], t["head"], t["candidate"])
    if not files or any(item["binary"] or not item["patch"] for item in files):
        raise ValueError("候选为空或包含无法审阅的内容，已停止交付。")


def cleanup(t):
    if not t["workspace"]:
        return
    args = (t["root"], t["workspace"], t["head"], workspace_id(t))
    if t["candidate"]:
        change_git.verify(t["root"], t["workspace"], t["head"], workspace_id(t))
        change_files.check(t["workspace"], t["head"], t["candidate"])
        change_git.clean_candidate(*args, t["candidate"])
    else:
        change_git.remove(*args)
    t["workspace"] = ""


def recover(conn, database, lease):
    for row in conn.execute("SELECT data FROM wb_change WHERE status IN (?,?,?,?)", ACTIVE).fetchall():
        t = json.loads(row[0])
        with lease(database, t.get("operation_id", t["id"])) as acquired:
            if not acquired:
                continue
            status = "interrupted"
            t["error"] = "执行已中断，未自动清理。请核对工作区。"
            if not t["workspace"] and t["status"] in ("running", "cancelling"):
                expected = change_git.location(Path(t["root"]), workspace_id(t))
                if expected.exists():
                    t["workspace"] = str(expected)
            if t["status"] == "delivering":
                status = "uncertain"
                t["error"] = "交付中断，请核对目标引用。不会自动重试。"
                try:
                    if change_git.tip(t["root"], t["destination"]) == t["candidate"]:
                        t["delivered"] = t["destination"]
                        status = "kept" if t["action"] == "keep" else "accepted"
                        t["verified"] = status == "accepted" and bool(t.get("review"))
                        t["error"] = "已核对目标提交。请检查是否仍有工作区需要清理。"
                except (OSError, ValueError):
                    pass
            elif t["status"] == "discarding":
                status = "uncertain"
                t["error"] = "清理中断，请核对 Git 工作树和磁盘，未再次删除。"
            save(conn, t, status)


def perform_revise(connect, key, decision: Revision, *, next_executor: str = "", review_id: str = ""):
    import verification
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        old = load(conn, key)
        prior = conn.execute("SELECT task,action,digest FROM wb_change_event WHERE request_id=?",
                             (str(decision.request_id),)).fetchone()
        if prior:
            if tuple(prior) == (key, "revise", decision.digest):
                return old
            raise HTTPException(409, "请求编号已被使用。")
        if (old["status"] != "produced" or old["digest"] != decision.digest
                or digest(old) != decision.digest or root_for(conn, old["repository_id"]) != old["root"]):
            raise HTTPException(409, "候选或任务状态已变化。")
        verification.ensure_idle(conn, old["repository_id"])
        executor = next_executor if next_executor in ("offline", "codex", "aliyun") else old.get("executor", "offline")
        t = dict(old, feedback=decision.feedback.strip(), previous_candidate=old["candidate"],
                 workspace_id=str(uuid4()), workspace="", candidate="", summary="", extras=[],
                 verified=False, error="", attempt=old.get("attempt", 1) + 1, executor=executor)
        if review_id:
            t["source_review_id"] = review_id
        for name in ("usage", "review", "previous", "action", "destination", "operation_id"):
            t.pop(name, None)
        try:
            inspect_again(old)
            verify_candidate(old)
            if t["executor"] == "offline":
                t["ops"] = change_files.validate(old["root"], old["head"],
                    [op.model_dump(exclude_none=True) for op in decision.ops])
            elif decision.ops:
                raise ValueError("Agent 修正不能携带离线操作。")
            elif t["executor"] == "codex":
                t["agent"] = change_agent.prepare_codex(t)
            else:
                t["agent"] = change_agent.prepare(conn, t)
        except (ValueError, OSError) as exc:
            raise HTTPException(409, str(exc)) from None
        conn.execute("INSERT INTO wb_candidate_history VALUES(?,?,?)",
                     (key, old.get("attempt", 1), json.dumps(old)))
        save(conn, t, "draft", "revise", decision)
    try:
        cleanup(old)
    except (ValueError, OSError):
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = load(conn, key)
            if current["digest"] == t["digest"]:
                t["error"] = "旧工作区未清理，请核对：" + old["workspace"]
                save(conn, t, "draft")
    return t


def register(router, connect, database, lease, workers):
    import verification
    enabled = os.environ.get("FLOWPILOT_CHANGES", "1") != "0"
    with connect() as conn:
        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        recover(conn, database, lease)

    def require_enabled():
        if not enabled:
            raise HTTPException(403, "修改任务已停用，历史仍可查看。")

    @router.get("/changes")
    def history():
        with connect() as conn:
            agent = aliyun_adapter.probe(conn)
            agent.pop("fingerprint", None)
            codex = codex_adapter.probe()
            rows = conn.execute("SELECT data FROM wb_change ORDER BY rowid DESC")
            items = [{k: t.get(k) for k in ("id", "repository_id", "goal", "status", "executor", "usage", "summary")}
                     for t in (json.loads(row[0]) for row in rows)]
        return {"enabled": enabled, "items": items, "agent": agent, "codex": codex}

    @router.post("/changes/preview")
    def preview(plan: Plan):
        require_enabled()
        if not plan.acceptance.strip():
            plan.acceptance = "确认差异符合目标，且不破坏现有功能"
        if not plan.target.strip():
            plan.target = f"flowpilot/change-{uuid4().hex[:8]}"
        with connect() as conn:
            root = root_for(conn, plan.repository_id)
        t = plan.model_dump(exclude_none=True)
        try:
            info = change_git.inspect(root, plan.target)
            t.update({k: info[k] for k in ("head", "branch", "changes", "target_old")})
            t["root"] = root
            if plan.executor == "aliyun":
                if plan.ops or not plan.selection:
                    raise ValueError("代码 Agent 只接受一个文件的连续行，不能混用手工操作。")
                change_files._path(plan.selection.path)
                with connect() as conn:
                    t["agent"] = change_agent.prepare(conn, t)
            elif plan.executor == "codex":
                if plan.ops or plan.selection:
                    raise ValueError("本机 Codex Agent 模式由 Agent 自主修改文件，无需指定手工操作或行号。")
                t["agent"] = change_agent.prepare_codex(t)
            else:
                if plan.selection or not plan.ops:
                    raise ValueError("离线任务只接受明确的文件操作。")
                t["ops"] = change_files.validate(root, t["head"], t["ops"])
        except (ValueError, OSError) as exc:
            raise HTTPException(409, str(exc)) from None
        t.update(id=str(uuid4()), root=root, candidate="", workspace="", delivered="", extras=[],
                 error="", verified=False, summary="")
        with connect() as conn:
            save(conn, t, "draft")
        return t

    @router.get("/changes/{key}")
    def detail(key: str):
        with connect() as conn:
            t = load(conn, key)
        if t["workspace"] and t["status"] in ("produced", "failed", "interrupted", "cancelled"):
            try:
                change_git.verify(t["root"], t["workspace"], t["head"], workspace_id(t))
                t["extras"] = extra_files(t["workspace"])
            except (ValueError, OSError):
                t["error"] = "工作区归属无法核对，已阻止交付。"
        return t

    @router.get("/changes/{key}/diff")
    def diff(key: str):
        with connect() as conn:
            t = load(conn, key)
        if not t["candidate"]:
            raise HTTPException(409, "尚未生成候选版本")
        try:
            return {"files": change_files.diff(t["root"], t["head"], t["candidate"])}
        except (ValueError, OSError) as exc:
            raise HTTPException(409, str(exc)) from None

    def execute(key):
        with lease(database, key) as acquired:
            if not acquired:
                return
            with connect() as conn:
                t = load(conn, key)
            if t["status"] not in ("running", "cancelling"):
                return
            error = ""
            try:
                if t["status"] == "running":
                    inspect_again(t)
                    t["workspace"] = change_git.create(t["root"], t["head"], workspace_id(t))
                    with connect() as conn:
                        conn.execute("BEGIN IMMEDIATE")
                        save(conn, t, load(conn, key)["status"])
                    if t["status"] == "running":
                        change_git.verify(t["root"], t["workspace"], t["head"], workspace_id(t))
                        ops = t["ops"]
                        if t["executor"] == "aliyun":
                            with connect() as conn:
                                if load(conn, key)["status"] != "running":
                                    raise ValueError("已取消，未提交。")
                                edits, t["usage"] = change_agent.execute(conn, t)
                            with connect() as conn:
                                if load(conn, key)["status"] != "running":
                                    raise ValueError("已取消，已发出的请求仍可能计费。")
                            ops = change_files.validate(t["root"], t["head"], edits)
                            t["candidate"] = change_files.apply(t["workspace"], t["head"], ops)
                        elif t["executor"] == "codex":
                            with connect() as conn:
                                if load(conn, key)["status"] != "running":
                                    raise ValueError("已取消，未执行。")
                            if t.get("previous_candidate"):
                                _git(t["workspace"], "read-tree", "-m", "-u", t["previous_candidate"])
                            t["summary"] = change_agent.execute_codex(t["workspace"], t)
                            with connect() as conn:
                                if load(conn, key)["status"] != "running":
                                    raise ValueError("已取消，未提交候选变更。")
                            t["candidate"] = change_files.commit_worktree(t["workspace"], t["head"])
                        else:
                            t["candidate"] = change_files.apply(t["workspace"], t["head"], ops)
                        verify_candidate(t)
                        # Pin the otherwise unreachable commit while a decision is pending.
                        _git(t["root"], "update-ref", "refs/flowpilot/" + workspace_id(t), t["candidate"],
                             "0" * len(t["candidate"]))
            except Exception as exc:
                error = str(exc) if isinstance(exc, (ValueError, aliyun_adapter.AliyunError)) else "生成候选失败，请检查工作区。"
            with connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                cancelled = load(conn, key)["status"] == "cancelling"
                t["error"] = error
                save(conn, t, "cancelled" if cancelled else "failed" if error else "produced")

    def complete(t, action):
        key = t["id"]
        status = t["previous"]
        try:
            if action != "discard":
                verify_candidate(t)
                if action == "accept":
                    verification.recheck_delivery(t)
                change_git.deliver(t["root"], t["head"], t["branch"], t["destination"],
                                   t["target_old"] if action == "accept" else "", t["candidate"])
                t["delivered"] = t["destination"]
                status = "accepted" if action == "accept" else "kept"
                t["verified"] = action == "accept"
            cleanup(t)
            if action == "discard":
                status = "discarded"
            if t["candidate"]:
                _git(t["root"], "update-ref", "-d", "refs/flowpilot/" + workspace_id(t), t["candidate"])
        except Exception as exc:
            t["error"] = str(exc) if isinstance(exc, ValueError) else "操作异常，请核对工作区和目标引用。"
            if t["delivered"]:
                t["error"] = "已交付，清理未完成。" + t["error"]
            elif action != "discard":
                # An interrupted Git command may have committed its update already.
                try:
                    if change_git.tip(t["root"], t["destination"]) == t["candidate"]:
                        status = "uncertain"
                except (ValueError, OSError):
                    status = "uncertain"
        with connect() as conn:
            save(conn, t, status)
        if status == t["previous"] or status == "uncertain":
            raise HTTPException(409, t["error"])
        return t

    @router.post("/changes/{key}/revise")
    def revise(key: str, decision: Revision):
        require_enabled()
        if not decision.confirmed:
            raise HTTPException(409, "请先确认退回。")
        return perform_revise(connect, key, decision)

    @router.post("/changes/{key}/{action}")
    def decide(key: str, action: Literal["attempts", "cancel", "keep", "accept", "discard"],
               decision: Decision):
        require_enabled()
        if not decision.confirmed:
            raise HTTPException(409, "请先确认本次操作")
        allowed = {"attempts": ("draft",), "cancel": ("running",), "keep": ("produced",),
                   "accept": ("produced",),
                   "discard": ("draft", "produced", "failed", "cancelled", "interrupted")}
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            t = load(conn, key)
            prior = conn.execute("SELECT task,action,digest FROM wb_change_event WHERE request_id=?",
                                 (str(decision.request_id),)).fetchone()
            if prior:
                if tuple(prior) == (key, action, decision.digest):
                    return t
                raise HTTPException(409, "请求编号已用于其他操作")
            if t["digest"] != decision.digest or digest(t) != decision.digest or t["status"] not in allowed[action]:
                raise HTTPException(409, "任务版本或状态已变化，请重新查看。")
            if action == "cancel":
                save(conn, t, "cancelling", action, decision)
                return t
            if root_for(conn, t["repository_id"]) != t["root"]:
                raise HTTPException(409, "仓库绑定已变化")
            verification.ensure_idle(conn, t["repository_id"])
            if action == "accept":
                t["review"] = verification.authorize(conn, t, decision.approval)
            if action == "attempts":
                if (t["executor"] in ("aliyun", "codex")) != decision.allow_external:
                    raise HTTPException(409, "请核对执行方式并明确确认本次外发。")
                try:
                    inspect_again(t)
                    if t["executor"] == "aliyun" and change_agent.prepare(conn, t) != t["agent"]:
                        raise ValueError("模型、密钥或输入已变化，请重新预览。")
                    if t["executor"] == "codex" and change_agent.prepare_codex(t) != t["agent"]:
                        raise ValueError("Codex 状态或输入已变化，请重新预览。")
                except (ValueError, OSError) as exc:
                    raise HTTPException(409, str(exc)) from None
                status = "running"
            else:
                t.update(previous=t["status"], action=action, error="", operation_id=str(uuid4()),
                         destination="codex/keep-" + key if action == "keep" else t["target"])
                status = "discarding" if action == "discard" else "delivering"
            try:
                save(conn, t, status, action, decision)
            except sqlite3.IntegrityError:
                raise HTTPException(409, "该仓库已有操作正在进行，请稍后重试。") from None
        if action == "attempts":
            workers.submit(execute, key)
            return t
        with lease(database, t["operation_id"]) as acquired:
            if not acquired:
                raise HTTPException(409, "工作区仍在使用中")
            with connect() as conn:
                if load(conn, key)["status"] != status:
                    raise HTTPException(409, "操作已中断，请核对任务。")
            return complete(t, action)
