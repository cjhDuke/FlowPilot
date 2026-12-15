"""Cross-agent independent review and traceable handoff module (S5)."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field, StrictBool

import change_files
import changes
import check_snapshot
import review_adapters
import scheduler
import verification

SCHEMA = """
CREATE TABLE IF NOT EXISTS wb_peer_review(
    id TEXT PRIMARY KEY,
    change_id TEXT NOT NULL,
    repository_id TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,
    delivery_status TEXT NOT NULL DEFAULT 'pending',
    requester TEXT NOT NULL DEFAULT 'user',
    reviewer_tool TEXT NOT NULL,
    reviewer_model TEXT NOT NULL DEFAULT '',
    cross_tool INTEGER NOT NULL DEFAULT 0,
    verdict TEXT NOT NULL DEFAULT 'none',
    summary TEXT NOT NULL DEFAULT '',
    dev_summary_check TEXT NOT NULL DEFAULT '',
    missed_requirements_json TEXT NOT NULL DEFAULT '[]',
    package_json TEXT NOT NULL,
    output_json TEXT NOT NULL DEFAULT '',
    usage_json TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    confirmation TEXT NOT NULL DEFAULT '',
    digest TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL DEFAULT '',
    simulate_mode TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    applies_to_snapshot TEXT NOT NULL,
    applies_to_candidate TEXT NOT NULL,
    checklist_revision INTEGER NOT NULL DEFAULT 0,
    created TEXT NOT NULL,
    started TEXT NOT NULL DEFAULT '',
    ended TEXT NOT NULL DEFAULT '',
    updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_peer_review_change ON wb_peer_review(change_id, created);

CREATE TABLE IF NOT EXISTS wb_review_finding(
    id TEXT PRIMARY KEY,
    review_id TEXT NOT NULL,
    change_id TEXT NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    severity TEXT NOT NULL,
    path TEXT NOT NULL,
    line_start INTEGER,
    line_end INTEGER,
    title TEXT NOT NULL,
    evidence TEXT NOT NULL,
    impact TEXT NOT NULL,
    suggestion TEXT NOT NULL,
    disposition TEXT NOT NULL DEFAULT 'pending',
    rationale TEXT NOT NULL DEFAULT '',
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_review_finding_review ON wb_review_finding(review_id, seq);

CREATE TABLE IF NOT EXISTS wb_handoff_event(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    review_id TEXT NOT NULL,
    change_id TEXT NOT NULL,
    created TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT 'system',
    target TEXT NOT NULL DEFAULT '',
    attempt INTEGER NOT NULL DEFAULT 1,
    event_type TEXT NOT NULL,
    ack_status TEXT NOT NULL DEFAULT 'unknown',
    request_id TEXT UNIQUE,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_wb_handoff_event_review ON wb_handoff_event(review_id, seq);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def enabled() -> bool:
    return os.environ.get("FLOWPILOT_PEER_REVIEW", "1") != "0"


def require_enabled():
    if not enabled():
        raise HTTPException(403, "独立审查功能已关闭（FLOWPILOT_PEER_REVIEW=0），历史记录仍可只读查看。")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def init_tables(db_path: Path):
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path)) as conn:
        has_change = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='wb_change'"
        ).fetchone() is not None
        has_peer = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='wb_peer_review'"
        ).fetchone() is not None
        if has_change and not has_peer:
            utc_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            backup_path = db_path.parent / f"{db_path.stem}.pre-s5-{utc_tag}.sqlite3"
            with sqlite3.connect(str(backup_path)) as backup_conn:
                conn.backup(backup_conn)
            with sqlite3.connect(str(backup_path)) as verify_conn:
                if not verify_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall():
                    raise RuntimeError("S5 升级前数据库备份校验失败：备份为空。")

        conn.executescript(SCHEMA)
        ts = now_iso()
        conn.execute(
            """
            UPDATE wb_peer_review
            SET status='interrupted', delivery_status='unknown',
                error='服务重启导致独立审查中断，未自动重跑，请重新发起。',
                ended=CASE WHEN ended='' THEN ? ELSE ended END,
                updated=?
            WHERE status IN ('running', 'queued')
            """,
            (ts, ts),
        )
        conn.commit()


class PreviewRequest(BaseModel, extra="forbid"):
    reviewer_tool: Literal["claude", "aliyun", "codex_independent", "offline"]
    questions: str = Field(default="", max_length=2000)
    simulate_mode: Literal["", "fail_tool", "fail_delivery"] = ""


class StartRequest(BaseModel, extra="forbid"):
    request_id: UUID
    confirmation: str = Field(min_length=1, max_length=128)
    confirmed: StrictBool
    allow_external: StrictBool = False


class RedeliverRequest(BaseModel, extra="forbid"):
    request_id: UUID


class FindingDecision(BaseModel, extra="forbid"):
    disposition: Literal["accepted", "rejected", "needs_clarification"]
    rationale: str = Field(default="", max_length=2000)


class HandoffReviseRequest(BaseModel, extra="forbid"):
    request_id: UUID
    digest: str = Field(pattern="^[0-9a-f]{64}$")
    confirmed: StrictBool
    extra_note: str = Field(default="", max_length=2000)
    executor: Literal["", "codex", "aliyun", "offline"] = ""
    ops: list[changes.Edit] = Field(default_factory=list, max_length=40)


def _record_event(
    conn: sqlite3.Connection,
    *,
    review_id: str,
    change_id: str,
    actor: str,
    target: str,
    attempt: int,
    event_type: str,
    ack_status: str = "unknown",
    request_id: str | None = None,
    detail: dict | str = "",
):
    detail_str = json.dumps(detail, ensure_ascii=False) if isinstance(detail, dict) else str(detail)
    conn.execute(
        """
        INSERT INTO wb_handoff_event(
            review_id, change_id, created, actor, target, attempt,
            event_type, ack_status, request_id, detail
        ) VALUES(?,?,?,?,?,?,?,?,?,?)
        """,
        (review_id, change_id, now_iso(), actor, target, attempt,
         event_type, ack_status, request_id, detail_str),
    )


def _build_s3_summary(conn: sqlite3.Connection, change: dict) -> dict:
    try:
        report = verification.review(conn, change)
        items = [
            {
                "id": it["id"],
                "name": it.get("name") or it["id"],
                "kind": it["kind"],
                "required": bool(it["required"]),
                "status": it["status"],
                "reason": (it.get("latest") or {}).get("reason", ""),
            }
            for it in report.get("items", [])
        ]
        return {
            "revision": report.get("revision", 0),
            "eligible": bool(report.get("eligible")),
            "reason": report.get("reason", ""),
            "items": items,
        }
    except Exception:
        return {"revision": 0, "eligible": False, "reason": "暂无 S3 检查记录", "items": []}


def register(router, connect, database, wb_scheduler, token):
    init_tables(Path(database))

    def _current_snapshot_best_effort(conn: sqlite3.Connection, change: dict) -> str:
        if change.get("status") != "produced" or not change.get("candidate"):
            return ""
        try:
            identity = check_snapshot.snapshot(conn, change)
            return identity.get("snapshot", "")
        except Exception:
            return ""

    @router.get("/tools/reviewers")
    def get_reviewers():
        with connect() as conn:
            reviewers = review_adapters.probe_reviewers(conn)
        return {"enabled": enabled(), "reviewers": reviewers}

    @router.get("/changes/{key}/peer-reviews")
    def list_peer_reviews(key: str):
        with connect() as conn:
            change = changes.load(conn, key)
            current_snapshot = _current_snapshot_best_effort(conn, change)
            current_candidate = change.get("candidate", "")
            rows = conn.execute(
                """
                SELECT id, change_id, repository_id, attempt, status, delivery_status,
                       requester, reviewer_tool, reviewer_model, cross_tool, verdict,
                       summary, dev_summary_check, missed_requirements_json, package_json,
                       usage_json, duration_ms, simulate_mode, error,
                       applies_to_snapshot, applies_to_candidate, checklist_revision,
                       created, started, ended, updated
                FROM wb_peer_review WHERE change_id=? ORDER BY created DESC
                """,
                (key,),
            ).fetchall()

            reviews = []
            has_unresolved_blockers = False

            for r in rows:
                rev_id = r[0]
                delivery_status = r[5]
                applies_snap = r[19]
                applies_cand = r[20]
                is_stale = (
                    change.get("status") != "produced"
                    or applies_cand != current_candidate
                    or (bool(current_snapshot) and applies_snap != current_snapshot)
                )

                f_rows = conn.execute(
                    """
                    SELECT id, review_id, change_id, seq, severity, path, line_start, line_end,
                           title, evidence, impact, suggestion, disposition, rationale, created, updated
                    FROM wb_review_finding WHERE review_id=? ORDER BY seq ASC
                    """,
                    (rev_id,),
                ).fetchall()
                findings = []
                for fr in f_rows:
                    f_obj = {
                        "id": fr[0],
                        "review_id": fr[1],
                        "change_id": fr[2],
                        "seq": fr[3],
                        "severity": fr[4],
                        "path": fr[5],
                        "line_start": fr[6],
                        "line_end": fr[7],
                        "title": fr[8],
                        "evidence": fr[9],
                        "impact": fr[10],
                        "suggestion": fr[11],
                        "disposition": fr[12],
                        "rationale": fr[13] or "",
                        "created": fr[14],
                        "updated": fr[15],
                    }
                    findings.append(f_obj)
                    if (
                        not is_stale
                        and delivery_status == "delivered"
                        and f_obj["severity"] == "blocker"
                        and f_obj["disposition"] == "pending"
                    ):
                        has_unresolved_blockers = True

                e_rows = conn.execute(
                    """
                    SELECT seq, review_id, change_id, created, actor, target, attempt,
                           event_type, ack_status, request_id, detail
                    FROM wb_handoff_event WHERE review_id=? ORDER BY seq ASC
                    """,
                    (rev_id,),
                ).fetchall()
                events = []
                for er in e_rows:
                    raw_detail = er[10]
                    try:
                        parsed_detail = json.loads(raw_detail) if raw_detail else None
                    except Exception:
                        parsed_detail = raw_detail
                    events.append({
                        "seq": er[0],
                        "review_id": er[1],
                        "change_id": er[2],
                        "created": er[3],
                        "actor": er[4],
                        "target": er[5],
                        "attempt": er[6],
                        "event_type": er[7],
                        "ack_status": er[8],
                        "request_id": er[9],
                        "detail": parsed_detail,
                    })

                package = json.loads(r[14]) if r[14] else {}
                usage = json.loads(r[15]) if r[15] else None
                missed_reqs = json.loads(r[13]) if r[13] else []

                reviews.append({
                    "id": rev_id,
                    "change_id": r[1],
                    "repository_id": r[2],
                    "attempt": r[3],
                    "status": r[4],
                    "delivery_status": delivery_status,
                    "requester": r[6],
                    "reviewer_tool": r[7],
                    "reviewer_model": r[8],
                    "cross_tool": bool(r[9]),
                    "verdict": r[10],
                    "summary": r[11],
                    "dev_summary_check": r[12],
                    "missed_requirements": missed_reqs,
                    "package": package,
                    "usage": usage,
                    "duration_ms": r[16],
                    "simulate_mode": r[17],
                    "error": r[18],
                    "stale": is_stale,
                    "applies_to_snapshot": applies_snap,
                    "applies_to_candidate": applies_cand,
                    "checklist_revision": r[21],
                    "created": r[22],
                    "started": r[23],
                    "ended": r[24],
                    "updated": r[25],
                    "findings": findings,
                    "events": events,
                })

        return {
            "enabled": enabled(),
            "change_id": key,
            "current_snapshot": current_snapshot,
            "current_candidate": current_candidate,
            "has_unresolved_blockers": has_unresolved_blockers,
            "reviews": reviews,
        }

    @router.post("/changes/{key}/peer-reviews/preview")
    def preview_peer_review(key: str, body: PreviewRequest):
        require_enabled()
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            change = changes.load(conn, key)
            if change.get("status") != "produced" or not change.get("candidate"):
                raise HTTPException(409, "仅已产出候选版本的修改任务可发起独立审查。")

            identity = check_snapshot.snapshot(conn, change)
            snapshot_hash = identity["snapshot"]
            checklist_rev = int(identity.get("revision", 0))
            candidate = change["candidate"]

            try:
                diff_items = change_files.diff(change["root"], change["head"], candidate)
            except (ValueError, OSError) as exc:
                raise HTTPException(409, str(exc)) from None

            diff_files = [item["path"] for item in diff_items if item.get("path")]
            diff_text = "\n\n".join(
                f"=== {item['path']} ({item.get('kind', 'modify')}) ===\n{item.get('patch', '')}"
                for item in diff_items
                if not item.get("binary")
            )
            s3_summary = _build_s3_summary(conn, change)

            fingerprint = ""
            destination = "本地离线确定性审查器（仅用于回归验证）"
            cross_tool = False
            reviewer_model = "offline-deterministic"

            if body.reviewer_tool == "aliyun":
                probe = review_adapters._probe_aliyun_with_fingerprint(conn)
                if not probe.get("ready"):
                    raise HTTPException(409, probe.get("reason") or "阿里云模型尚未就绪。")
                fingerprint = probe["fingerprint"]
                destination = probe.get("destination", "")
                reviewer_model = probe.get("model", "")
                cross_tool = change.get("executor") != "aliyun"
            elif body.reviewer_tool == "claude":
                probe = review_adapters.probe_claude()
                if not probe.get("ready"):
                    raise HTTPException(409, probe.get("reason") or "Claude Code CLI 尚未就绪。")
                destination = "本机 Claude Code CLI（独立只读工作树，禁用写与命令工具）"
                reviewer_model = "claude-code"
                cross_tool = change.get("executor") != "claude"
            elif body.reviewer_tool == "codex_independent":
                probe = review_adapters.codex_adapter.probe()
                if not probe.get("ready"):
                    raise HTTPException(409, probe.get("reason") or "Codex CLI 尚未就绪。")
                destination = "本机 Codex 独立只读工作树（同工具对照，不替代跨工具验收）"
                reviewer_model = "codex-independent"
                cross_tool = False

            package = {
                "goal": change.get("goal", ""),
                "acceptance": change.get("acceptance", ""),
                "repository_id": change["repository_id"],
                "head": change["head"],
                "candidate": candidate,
                "snapshot": snapshot_hash,
                "checklist_revision": checklist_rev,
                "allowed_operations": "只读审查（禁止修改文件、禁止执行写入命令）",
                "diff_files": diff_files,
                "diff": review_adapters.redact_text(diff_text),
                "s3_summary": s3_summary,
                "developer_executor": change.get("executor", "offline"),
                "dev_summary": review_adapters.redact_text(change.get("summary", "") or "（开发者未提供文字说明）"),
                "questions": review_adapters.redact_text(body.questions.strip()),
            }

            review_id = str(uuid4())
            attempt = int(change.get("attempt", 1))
            ts = now_iso()
            digest_val = _sha(json.dumps({
                "review_id": review_id,
                "change_id": key,
                "snapshot": snapshot_hash,
                "candidate": candidate,
                "reviewer_tool": body.reviewer_tool,
                "fingerprint": fingerprint,
                "questions": package["questions"],
            }, sort_keys=True))
            confirmation = _sha(f"{token}:{review_id}:{digest_val}")[:32]

            conn.execute(
                """
                INSERT INTO wb_peer_review(
                    id, change_id, repository_id, attempt, status, delivery_status,
                    requester, reviewer_tool, reviewer_model, cross_tool,
                    package_json, confirmation, digest, fingerprint, simulate_mode,
                    applies_to_snapshot, applies_to_candidate, checklist_revision,
                    created, updated
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    review_id, key, change["repository_id"], attempt, "draft", "pending",
                    "user", body.reviewer_tool, reviewer_model, 1 if cross_tool else 0,
                    json.dumps(package, ensure_ascii=False), confirmation, digest_val,
                    fingerprint, body.simulate_mode, snapshot_hash, candidate,
                    checklist_rev, ts, ts,
                ),
            )
            _record_event(
                conn,
                review_id=review_id,
                change_id=key,
                actor="user",
                target=body.reviewer_tool,
                attempt=attempt,
                event_type="previewed",
                ack_status="acknowledged",
                detail={"snapshot": snapshot_hash[:12], "cross_tool": cross_tool},
            )
            conn.commit()

        return {
            "id": review_id,
            "review_id": review_id,
            "change_id": key,
            "reviewer_tool": body.reviewer_tool,
            "reviewer_model": reviewer_model,
            "cross_tool": cross_tool,
            "destination": destination,
            "allow_external_required": body.reviewer_tool != "offline",
            "confirmation": confirmation,
            "digest": digest_val,
            "snapshot": snapshot_hash,
            "package": package,
        }

    def _deliver_review_internal(conn: sqlite3.Connection, review_id: str, *, actor: str = "system", request_id: str | None = None, detail_note: str = ""):
        row = conn.execute(
            """
            SELECT change_id, attempt, reviewer_tool, output_json
            FROM wb_peer_review WHERE id=?
            """,
            (review_id,),
        ).fetchone()
        if not row:
            return
        change_id, attempt, reviewer_tool, output_json_str = row[0], row[1], row[2], row[3]
        output_data = json.loads(output_json_str) if output_json_str else {}
        findings = output_data.get("findings", [])

        conn.execute("DELETE FROM wb_review_finding WHERE review_id=?", (review_id,))
        ts = now_iso()
        for idx, f in enumerate(findings, start=1):
            conn.execute(
                """
                INSERT INTO wb_review_finding(
                    id, review_id, change_id, seq, severity, path, line_start, line_end,
                    title, evidence, impact, suggestion, disposition, rationale, created, updated
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    str(uuid4()), review_id, change_id, idx,
                    f.get("severity", "minor"),
                    f.get("path", ""),
                    f.get("line_start"),
                    f.get("line_end"),
                    f.get("title", ""),
                    f.get("evidence", ""),
                    f.get("impact", ""),
                    f.get("suggestion", ""),
                    "pending", "", ts, ts,
                ),
            )

        conn.execute(
            """
            UPDATE wb_peer_review
            SET status='completed', delivery_status='delivered', error='', updated=?
            WHERE id=?
            """,
            (ts, review_id),
        )
        _record_event(
            conn,
            review_id=review_id,
            change_id=change_id,
            actor=actor,
            target="user",
            attempt=attempt,
            event_type="delivered",
            ack_status="acknowledged",
            request_id=request_id,
            detail={"findings_count": len(findings), "note": detail_note},
        )

    def _execute_peer_review(review_id: str):
        with connect() as conn:
            row = conn.execute(
                """
                SELECT change_id, attempt, reviewer_tool, simulate_mode, package_json,
                       fingerprint, applies_to_candidate
                FROM wb_peer_review WHERE id=?
                """,
                (review_id,),
            ).fetchone()
            if not row:
                return
            change_id, attempt, reviewer_tool, simulate_mode, package_json_str, fingerprint, candidate = row
            change = changes.load(conn, change_id)
            package = json.loads(package_json_str) if package_json_str else {}
            ts = now_iso()
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE wb_peer_review SET status='running', started=?, updated=? WHERE id=?",
                (ts, ts, review_id),
            )
            conn.commit()

        start_dt = datetime.now(timezone.utc)
        queue_id = scheduler.current_queue_id.get()

        def register_proc(proc, reliable: bool = True):
            if queue_id and wb_scheduler is not None:
                wb_scheduler.register_process(queue_id, pid=proc.pid, proc=proc, reliable=reliable)

        try:
            if reviewer_tool == "claude":
                res = review_adapters.execute_claude_review(
                    change["root"], candidate, package, register_proc=register_proc
                )
            elif reviewer_tool == "aliyun":
                with connect() as conn:
                    res = review_adapters.execute_aliyun_review(conn, fingerprint, package)
            elif reviewer_tool == "codex_independent":
                res = review_adapters.execute_codex_independent_review(
                    change["root"], candidate, package, register_proc=register_proc
                )
            else:
                res = review_adapters.execute_offline_review(package, simulate_mode=simulate_mode)
        except Exception as exc:
            duration_ms = int((datetime.now(timezone.utc) - start_dt).total_seconds() * 1000)
            err_msg = review_adapters.redact_text(str(exc))[:500] or "独立审查执行失败。"
            ts = now_iso()
            with connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    UPDATE wb_peer_review
                    SET status='failed', delivery_status='unknown', verdict='none',
                        error=?, duration_ms=?, ended=?, updated=?
                    WHERE id=?
                    """,
                    (err_msg, duration_ms, ts, ts, review_id),
                )
                _record_event(
                    conn,
                    review_id=review_id,
                    change_id=change_id,
                    actor=reviewer_tool,
                    target="user",
                    attempt=attempt,
                    event_type="review_failed",
                    ack_status="failed",
                    detail={"error": err_msg},
                )
                conn.commit()
            return

        duration_ms = int((datetime.now(timezone.utc) - start_dt).total_seconds() * 1000)
        output = res.get("output", {})
        verdict = output.get("verdict", "comment")
        summary = output.get("summary", "")
        dev_summary_check = output.get("dev_summary_check", "")
        missed_reqs = output.get("missed_requirements", [])
        reviewer_model = res.get("model", reviewer_tool)
        usage = res.get("usage")
        ts = now_iso()

        # Phase 1: persist returned result before attempting delivery
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                UPDATE wb_peer_review
                SET status='completed', delivery_status='returned',
                    verdict=?, summary=?, dev_summary_check=?,
                    missed_requirements_json=?, reviewer_model=?,
                    output_json=?, usage_json=?, duration_ms=?,
                    ended=?, updated=?
                WHERE id=?
                """,
                (
                    verdict, summary, dev_summary_check,
                    json.dumps(missed_reqs, ensure_ascii=False),
                    reviewer_model,
                    json.dumps(output, ensure_ascii=False),
                    json.dumps(usage, ensure_ascii=False) if usage is not None else "",
                    duration_ms, ts, ts, review_id,
                ),
            )
            _record_event(
                conn,
                review_id=review_id,
                change_id=change_id,
                actor=reviewer_tool,
                target="workbench",
                attempt=attempt,
                event_type="result_returned",
                ack_status="received",
                detail={"verdict": verdict, "findings": len(output.get("findings", []))},
            )
            conn.commit()

        # Phase 2: deliver to task/user (supports isolated failure & redeliver without re-running adapter)
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if simulate_mode == "fail_delivery":
                fail_msg = "审查结果已返回并保存，但转交送达失败；可点击「仅重试转交」，无需重跑审查。"
                conn.execute(
                    """
                    UPDATE wb_peer_review
                    SET delivery_status='delivery_failed', error=?, updated=?
                    WHERE id=?
                    """,
                    (fail_msg, now_iso(), review_id),
                )
                _record_event(
                    conn,
                    review_id=review_id,
                    change_id=change_id,
                    actor="workbench",
                    target="user",
                    attempt=attempt,
                    event_type="delivery_failed",
                    ack_status="failed",
                    detail={"reason": fail_msg},
                )
            else:
                _deliver_review_internal(conn, review_id, actor=reviewer_tool)
            conn.commit()

    @router.post("/changes/{key}/peer-reviews/{review_id}/start")
    def start_peer_review(key: str, review_id: str, body: StartRequest):
        require_enabled()
        req_id = str(body.request_id)
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            prior = conn.execute(
                "SELECT review_id, event_type FROM wb_handoff_event WHERE request_id=?",
                (req_id,),
            ).fetchone()
            if prior:
                if prior[0] == review_id and prior[1] == "dispatched":
                    rev = conn.execute("SELECT status FROM wb_peer_review WHERE id=?", (review_id,)).fetchone()
                    return {"id": review_id, "status": rev[0] if rev else "queued"}
                raise HTTPException(409, "请求编号已被使用。")

            rev = conn.execute(
                """
                SELECT status, reviewer_tool, applies_to_candidate, repository_id,
                       confirmation, attempt
                FROM wb_peer_review WHERE id=? AND change_id=?
                """,
                (review_id, key),
            ).fetchone()
            if not rev:
                raise HTTPException(404, "审查记录不存在。")
            status, reviewer_tool, applies_cand, repo_id, expected_conf, attempt = rev

            if status != "draft":
                raise HTTPException(409, "仅草稿状态的审查可启动。")
            if not body.confirmed:
                raise HTTPException(409, "请先确认发起独立审查。")
            if not secrets.compare_digest(body.confirmation, expected_conf):
                raise HTTPException(409, "确认摘要无效或已过期，请重新预览。")
            if body.allow_external != (reviewer_tool != "offline"):
                raise HTTPException(409, "请核对外部审查数据外发授权。")

            change = changes.load(conn, key)
            if change.get("status") != "produced" or change.get("candidate", "") != applies_cand:
                raise HTTPException(409, "候选版本已变化，请重新预览交接包。")

            ts = now_iso()
            conn.execute(
                "UPDATE wb_peer_review SET status='queued', updated=? WHERE id=?",
                (ts, review_id),
            )
            _record_event(
                conn,
                review_id=review_id,
                change_id=key,
                actor="user",
                target=reviewer_tool,
                attempt=attempt,
                event_type="dispatched",
                ack_status="sent",
                request_id=req_id,
                detail={"reviewer_tool": reviewer_tool},
            )
            conn.commit()

        wb_scheduler.enqueue(
            kind="peer_review",
            item_id=review_id,
            repository_id=repo_id,
            runner=lambda: _execute_peer_review(review_id),
            exclusive_write=False,
            request_id=req_id,
        )
        return {"id": review_id, "status": "queued"}

    @router.post("/changes/{key}/peer-reviews/{review_id}/redeliver")
    def redeliver_peer_review(key: str, review_id: str, body: RedeliverRequest):
        require_enabled()
        req_id = str(body.request_id)
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            prior = conn.execute(
                "SELECT review_id, event_type FROM wb_handoff_event WHERE request_id=?",
                (req_id,),
            ).fetchone()
            if prior:
                if prior[0] == review_id and prior[1] == "delivered":
                    return {"id": review_id, "delivery_status": "delivered"}
                raise HTTPException(409, "请求编号已被使用。")

            row = conn.execute(
                """
                SELECT delivery_status, output_json FROM wb_peer_review WHERE id=? AND change_id=?
                """,
                (review_id, key),
            ).fetchone()
            if not row:
                raise HTTPException(404, "审查记录不存在。")
            if row[0] != "delivery_failed" or not row[1]:
                raise HTTPException(409, "仅结果已返回但转交失败的审查支持重试转交。")

            _deliver_review_internal(
                conn,
                review_id,
                actor="user",
                request_id=req_id,
                detail_note="仅重试转交成功（未重新调用审查器）",
            )
            conn.commit()
        return {"id": review_id, "delivery_status": "delivered"}

    @router.post("/changes/{key}/peer-reviews/{review_id}/findings/{finding_id}")
    def decide_finding(key: str, review_id: str, finding_id: str, body: FindingDecision):
        require_enabled()
        rationale = body.rationale.strip()
        if body.disposition in ("rejected", "needs_clarification") and not rationale:
            raise HTTPException(422, "拒绝或标记待确认时必须填写理由，保留分歧依据。")

        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rev = conn.execute(
                "SELECT attempt, delivery_status FROM wb_peer_review WHERE id=? AND change_id=?",
                (review_id, key),
            ).fetchone()
            if not rev or rev[1] != "delivered":
                raise HTTPException(409, "仅已送达的审查意见可进行处置。")
            finding = conn.execute(
                "SELECT id FROM wb_review_finding WHERE id=? AND review_id=? AND change_id=?",
                (finding_id, review_id, key),
            ).fetchone()
            if not finding:
                raise HTTPException(404, "审查意见不存在。")

            ts = now_iso()
            conn.execute(
                """
                UPDATE wb_review_finding SET disposition=?, rationale=?, updated=? WHERE id=?
                """,
                (body.disposition, rationale, ts, finding_id),
            )
            _record_event(
                conn,
                review_id=review_id,
                change_id=key,
                actor="user",
                target="workbench",
                attempt=rev[0],
                event_type="finding_decided",
                ack_status="acknowledged",
                detail={"finding_id": finding_id, "disposition": body.disposition, "has_rationale": bool(rationale)},
            )
            conn.commit()
        return {"id": finding_id, "disposition": body.disposition, "rationale": rationale}

    @router.post("/changes/{key}/peer-reviews/{review_id}/handoff-revise")
    def handoff_revise(key: str, review_id: str, body: HandoffReviseRequest):
        require_enabled()
        if not body.confirmed:
            raise HTTPException(409, "请先确认将审查意见退回开发修正。")
        req_id = str(body.request_id)
        with connect() as conn:
            prior = conn.execute(
                "SELECT review_id, event_type FROM wb_handoff_event WHERE request_id=?",
                (req_id,),
            ).fetchone()
            if prior:
                if prior[0] == review_id and prior[1] == "sent_back_to_dev":
                    return changes.load(conn, key)
                raise HTTPException(409, "请求编号已被使用。")

            rev = conn.execute(
                """
                SELECT delivery_status, reviewer_tool, applies_to_snapshot, attempt
                FROM wb_peer_review WHERE id=? AND change_id=?
                """,
                (review_id, key),
            ).fetchone()
            if not rev or rev[0] != "delivered":
                raise HTTPException(409, "仅已送达的审查可退回开发修正。")
            _, reviewer_tool, snap, attempt = rev

            findings = conn.execute(
                """
                SELECT seq, severity, path, line_start, line_end, title, suggestion, disposition, rationale
                FROM wb_review_finding WHERE review_id=? ORDER BY seq ASC
                """,
                (review_id,),
            ).fetchall()

            accepted = [f for f in findings if f[7] == "accepted"]
            preserved = [f for f in findings if f[7] in ("rejected", "needs_clarification")]
            if not accepted and not body.extra_note.strip():
                raise HTTPException(409, "请至少采纳 1 条审查意见或填写附加修正说明后再退回。")

            lines = [f"【跨 Agent 独立审查退回修正】来源审查 {review_id[:8]}（工具：{reviewer_tool}，快照：{snap[:12]}）"]
            if body.extra_note.strip():
                lines.append(f"负责人补充要求：{body.extra_note.strip()}")
            if accepted:
                lines.append("需修正的已采纳意见：")
                for f in accepted:
                    loc = f"{f[2]}:{f[3]}" if f[3] else f[2]
                    lines.append(f"- [{f[1]}] {loc} {f[5]} → 建议：{f[6]}")
            if preserved:
                lines.append("已保留分歧或待确认（暂不按此改动）：")
                for f in preserved:
                    lines.append(f"- [{f[7]}] {f[5]}（理由：{f[8]}）")
            feedback_text = "\n".join(lines)[:1950]

        revision_obj = changes.Revision(
            request_id=body.request_id,
            digest=body.digest,
            confirmed=body.confirmed,
            feedback=feedback_text,
            ops=body.ops,
        )
        updated_change = changes.perform_revise(
            connect, key, revision_obj, next_executor=body.executor, review_id=review_id
        )

        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            _record_event(
                conn,
                review_id=review_id,
                change_id=key,
                actor="user",
                target=body.executor or updated_change.get("executor", "dev"),
                attempt=attempt,
                event_type="sent_back_to_dev",
                ack_status="acknowledged",
                request_id=req_id,
                detail={
                    "accepted_count": len(accepted),
                    "preserved_count": len(preserved),
                    "next_attempt": updated_change.get("attempt"),
                    "next_executor": updated_change.get("executor"),
                },
            )
            conn.commit()
        return updated_change
