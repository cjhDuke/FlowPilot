"""Independent, version-bound verification for local change candidates."""
from datetime import datetime, timezone
import hashlib
import json
import os
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field, StrictBool

import changes
import checks
import check_snapshot
import check_runner


SCHEMA = """
CREATE TABLE IF NOT EXISTS wb_check_run(
 id TEXT PRIMARY KEY, task TEXT NOT NULL, repo TEXT NOT NULL, request_id TEXT UNIQUE NOT NULL,
 fingerprint TEXT NOT NULL, status TEXT NOT NULL, data TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS wb_check_busy ON wb_check_run(repo) WHERE status='running';
CREATE INDEX IF NOT EXISTS wb_check_task ON wb_check_run(task);
CREATE TABLE IF NOT EXISTS wb_check_invalid(
 run TEXT PRIMARY KEY, observed TEXT NOT NULL, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS wb_candidate_history(
 task TEXT NOT NULL, attempt INTEGER NOT NULL, data TEXT NOT NULL, PRIMARY KEY(task, attempt));
"""


class Selection(BaseModel, extra="forbid"):
    check_id: str = Field(min_length=1, max_length=64)


class Launch(Selection):
    request_id: UUID
    confirmation: str
    confirmed: StrictBool


class Manual(Selection):
    request_id: UUID
    snapshot: str
    status: Literal["passed", "failed", "skipped"]
    note: str = Field(min_length=1, max_length=4000, pattern=r"\S")


def now():
    return datetime.now(timezone.utc).isoformat()


def signature(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def enabled():
    return all(os.environ.get(k, "1") != "0" for k in ("FLOWPILOT_CHECKS", "FLOWPILOT_CHANGES"))


def ensure_idle(conn, repo):
    if conn.execute("SELECT 1 FROM wb_check_run WHERE repo=? AND status='running'", (repo,)).fetchone():
        raise HTTPException(409, "该仓库正在检查，请等待本次检查结束。")


def select(conn, task, check_id):
    for item in checks.load(conn, task["repository_id"])["items"]:
        if item["id"] == check_id:
            return item
    raise HTTPException(409, "检查项已变化，请重新读取清单。")


def preview(task, item, version):
    if item["kind"] == "manual":
        raise HTTPException(409, "人工检查无需启动程序。")
    description = check_runner.describe(item)
    scope = {**item, **description, "snapshot": version["snapshot"],
             "head": task["head"], "candidate": task["candidate"]}
    return {**scope, "confirmation": signature(scope)}, description


def classify(base, result):
    if result["status"] == "blocked":
        return "候选环境阻塞"
    if result["status"] == "passed":
        if base["status"] == "blocked":
            return "基准环境阻塞，无法对照"
        return "基准失败，候选通过" if base["status"] == "failed" else "候选通过"
    if result["status"] != "failed":
        return "未取得有效结果"
    if base["status"] == "passed":
        return "新增失败"
    old, current = set(base.get("failures", [])), set(result.get("failures", []))
    if base["status"] != "failed" or not old or not current:
        return "失败来源未知"
    return f"原有失败 {len(old & current)} 项，新增失败 {len(current - old)} 项"


def review(conn, task, *, accepting=False):
    repo = task["repository_id"]
    config = checks.load(conn, repo)
    history = [json.loads(row[0]) for row in conn.execute(
        "SELECT data FROM wb_check_run WHERE task=? ORDER BY rowid DESC", (task["id"],))]
    invalid = {row[0]: row[1] for row in conn.execute(
        "SELECT run,reason FROM wb_check_invalid JOIN wb_check_run ON id=run WHERE task=?", (task["id"],))}
    for entry in history:
        if entry["id"] in invalid:
            entry["invalid_reason"] = invalid[entry["id"]]
    running = any(r["status"] == "running" for r in history)
    reason = version = content = ""
    if task["status"] == "produced" and not running:
        try:
            identity = check_snapshot.snapshot(conn, task)
            version, content = identity["snapshot"], identity["content"]
        except HTTPException as exc:
            reason = exc.detail
            # Preserve the outcome and separately record that the version drifted.
            conn.executemany("INSERT OR IGNORE INTO wb_check_invalid VALUES(?,?,?)",
                             [(r["id"], now(), reason) for r in history if r["status"] == "passed"])
            if accepting:
                conn.commit()
                raise
    elif running:
        reason = "检查进行中，旧结果不能用于接受。"
    else:
        reason = "仅待审候选可执行检查。"
    latest = {}
    for row in history:
        latest.setdefault(row["check_id"], row)
    items = []
    for item in config["items"]:
        run = latest.get(item["id"])
        status = run["status"] if run else "not_run"
        if run and status != "running":
            if not version or run["snapshot"] != version or run.get("invalid_reason"):
                status = "stale"
            elif run["kind"] != "manual" and status == "passed":
                if run["description"] != check_runner.describe(item):
                    status = "stale"
        items.append({**item, "latest": run, "status": status})
    required = [i for i in items if i["required"]]
    if not reason and not required:
        reason = "请在仓库详情中配置至少一项必选检查。"
    if not reason and any(i["status"] != "passed" for i in required):
        reason = "仍有必选检查未通过或证据已过期。"
    approval = signature([version, [(i["id"], i["status"], signature(i["latest"])) for i in items]])
    return dict(snapshot=version, content=content, revision=config["revision"], eligible=not reason, reason=reason,
                running=running, enabled=enabled(), approval=approval if not reason else "",
                items=items, history=history)


def authorize(conn, task, approval):
    report = review(conn, task, accepting=True)
    if not report["eligible"] or not approval or report["approval"] != approval:
        raise HTTPException(409, report["reason"] or "验收证据已更新，请重新核对。")
    return dict(approval=approval, content=report["content"], snapshot=report["snapshot"], revision=report["revision"],
                runs=[x["latest"]["id"] for x in report["items"] if x["latest"]],
                candidate=task["candidate"], target=task["target"], approved_at=now())


def finish(conn, record):
    record["ended"] = now()
    conn.execute("UPDATE wb_check_run SET status=?, data=? WHERE id=? AND status='running'",
                 (record["status"], json.dumps(record), record["id"]))


def register(router, connect, database, lease, workers):
    with connect() as conn:
        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        for row in conn.execute("SELECT data FROM wb_check_run WHERE status='running'").fetchall():
            record = json.loads(row[0])
            with lease(database, record["id"]) as acquired:
                if acquired:
                    record.update(status="blocked", reason="服务中断，未自动重试，请重新检查。")
                    finish(conn, record)

    def worker(task, item, record):
        with lease(database, record["id"]) as acquired:
            if not acquired:
                return
            try:
                with connect() as conn:
                    if not conn.execute("SELECT 1 FROM wb_check_run WHERE id=? AND status='running'",
                                        (record["id"],)).fetchone():
                        return
                for field, commit in (("baseline", task["head"]), ("candidate", task["candidate"])):
                    with connect() as conn:
                        current = check_snapshot.snapshot(conn, changes.load(conn, task["id"]))
                    if current["snapshot"] != record["snapshot"] or not enabled():
                        raise HTTPException(409, "授权范围已变化，已停止检查。")
                    record[field] = check_runner.run(task["root"], commit, item, record["description"])
                result = record["candidate"]
                if record["baseline"]["status"] == "blocked" and result["status"] == "passed":
                    record.update(status="blocked", reason="基准检查未完成：" + record["baseline"]["reason"])
                else:
                    record.update(status=result["status"], reason=result["reason"],
                                  classification=classify(record["baseline"], result))
                with connect() as conn:
                    current = check_snapshot.snapshot(conn, changes.load(conn, task["id"]))
                    if current["snapshot"] != record["snapshot"]:
                        raise HTTPException(409, "运行期间快照已变化。")
            except HTTPException as exc:
                record.update(status="stale", reason=exc.detail)
            except Exception:
                record.update(status="blocked", reason="检查进程或环境异常，请核对后重新运行。")
            with connect() as conn:
                finish(conn, record)

    @router.get("/changes/{key}/checks")
    def detail(key: str):
        with connect() as conn:
            return review(conn, changes.load(conn, key))

    @router.post("/changes/{key}/checks/preview")
    def prepare(key: str, data: Selection):
        if not enabled():
            raise HTTPException(409, "项目检查已停用。")
        with connect() as conn:
            task = changes.load(conn, key)
            item = select(conn, task, data.check_id)
            return preview(task, item, check_snapshot.snapshot(conn, task))[0]

    def start(key, data):
        manual = isinstance(data, Manual)
        fingerprint = signature([key, data.model_dump(mode="json")])
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            prior = conn.execute("SELECT fingerprint,data FROM wb_check_run WHERE request_id=?",
                                 (str(data.request_id),)).fetchone()
            if prior:
                if prior[0] != fingerprint:
                    raise HTTPException(409, "请求编号已用于其他操作。")
                return json.loads(prior[1])
            if not enabled():
                raise HTTPException(409, "项目检查已停用。")
            task = changes.load(conn, key)
            repo = task["repository_id"]
            ensure_idle(conn, repo)
            if conn.execute("""SELECT 1 FROM wb_change WHERE repository_id=?
                            AND status IN ('running','cancelling','delivering','discarding')""", (repo,)).fetchone():
                raise HTTPException(409, "仓库正在执行其他操作。")
            item = select(conn, task, data.check_id)
            version = check_snapshot.snapshot(conn, task)
            record = item.copy()
            record.update(id=str(uuid4()), check_id=item["id"], task=key, created=now(),
                          snapshot=version["snapshot"], revision=version["revision"],
                          head=task["head"], commit=task["candidate"], baseline=None, candidate=None,
                          status="running", reason="", classification="", note="")
            if manual:
                if data.snapshot != version["snapshot"]:
                    raise HTTPException(409, "快照已变化，请重新核对。")
                if item["kind"] != "manual" and data.status != "skipped":
                    raise HTTPException(409, "自动检查不能用人工记录代替。")
                record.update(status=data.status, note=data.note.strip(), ended=now(),
                              reason="人工记录" if data.status != "skipped" else "已跳过")
            else:
                scope, description = preview(task, item, version)
                if not data.confirmed or scope["confirmation"] != data.confirmation:
                    raise HTTPException(409, "命令、环境或快照已变化，请重新预览并确认。")
                record.update(description=description, confirmation=data.confirmation)
            conn.execute("INSERT INTO wb_check_run VALUES(?,?,?,?,?,?,?)",
                         (record["id"], key, repo, str(data.request_id), fingerprint,
                          record["status"], json.dumps(record)))
        if not manual:
            workers.submit(worker, task, item, record.copy())
        return record

    @router.post("/changes/{key}/checks/runs")
    def launch(key: str, data: Launch):
        return start(key, data)

    @router.post("/changes/{key}/checks/manual")
    def manual_record(key: str, data: Manual):
        return start(key, data)

def recheck_delivery(task):
    if check_snapshot._content_digest(task)[0] != task["review"]["content"]:
        raise ValueError("候选内容变化，请重新验证。")
