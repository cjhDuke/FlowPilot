from __future__ import annotations

import json
from uuid import UUID
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

import cli_agents
import parallel_planner


class DispatchRequest(BaseModel, extra="forbid"):
    repository_id: str
    goal: str = Field(min_length=1, max_length=2000)
    acceptance: str = Field(default="", max_length=2000)
    title: str = Field(default="", max_length=200)
    target_branch: str = Field(default="", max_length=160)
    requirement_id: str = Field(default="", max_length=120)
    planner_tool: str = "auto"
    planner_provider: str = ""
    planner_model: str = ""
    default_model: str = ""
    verify_executor: str = ""
    verify_model: str = ""
    verify_prompt: str = ""
    default_executor: str = ""
    auto_route: bool = True
    auto_rework: bool = False
    callback_url: str = Field(default="", max_length=500)


class ReworkPlanRequest(BaseModel, extra="forbid"):
    workstream_keys: list[str] = Field(default_factory=list)
    feedback: str = Field(default="", max_length=2000)


class ConfirmPlanRequest(BaseModel, extra="forbid"):
    confirmed: bool = True
    note: str = Field(default="", max_length=1000)


class IteratePlanRequest(BaseModel, extra="forbid"):
    feedback: str = Field(min_length=1, max_length=2000)


def register_orchestration_routes(
    router: APIRouter,
    connect,
    database: str,
    load_plan,
    load_workstreams,
    record_event,
    root_for,
    sync_kanban,
    schedule_ready,
    create_plan_fn,
    integrate_plan_fn,
    get_ws_logs_fn,
    now_iso_fn,
    require_enabled_fn,
):

    @router.get("/cli-agents/profiles")
    def get_cli_agent_profiles():
        with connect() as conn:
            return {"profiles": cli_agents.get_agent_profiles(conn)}

    @router.put("/cli-agents/{agent_id}/profile")
    def upsert_cli_agent_profile(agent_id: str, payload: dict):
        with connect() as conn:
            res = cli_agents.upsert_agent_profile(conn, agent_id, payload)
            conn.commit()
            return {"profile": res}

    @router.post("/cli-agents/{agent_id}/test")
    def test_cli_agent_route(agent_id: str):
        with connect() as conn:
            return cli_agents.test_cli_agent(conn, agent_id, timeout=30)

    @router.post("/orchestrate/dispatch")
    def orchestrate_dispatch(req: DispatchRequest):
        require_enabled_fn()
        
        req_title = req.title
        req_branch = req.target_branch
        req_acceptance = req.acceptance

        if req.requirement_id:
            try:
                with connect() as conn:
                    row = conn.execute(
                        "SELECT title, detail, branch, worktree, project_repo FROM requirement WHERE id=?",
                        (req.requirement_id,),
                    ).fetchone()
                    if row:
                        db_title, db_detail, db_branch, db_worktree, db_project_repo = row
                        if not req_branch and db_branch:
                            req_branch = db_branch
                        if not req_acceptance and db_detail:
                            req_acceptance = db_detail
                        if not req_title and db_title:
                            req_title = db_title
            except Exception:
                pass

        create_req_payload = {
            "repository_id": req.repository_id,
            "goal": req.goal,
            "acceptance": req_acceptance,
            "title": req_title,
            "target_branch": req_branch,
            "requirement_id": req.requirement_id,
            "planner_tool": req.planner_tool,
            "planner_provider": req.planner_provider,
            "planner_model": req.planner_model,
            "default_model": req.default_model,
            "verify_executor": req.verify_executor,
            "verify_model": req.verify_model,
            "verify_prompt": req.verify_prompt,
            "default_executor": req.default_executor or "offline",
            "auto_route": req.auto_route,
            "auto_rework": req.auto_rework,
            "callback_url": req.callback_url,
        }
        # Call create_plan_fn by passing its Pydantic model
        from parallel import CreatePlanRequest
        plan_res = create_plan_fn(CreatePlanRequest(**create_req_payload))
        
        if isinstance(plan_res, dict):
            plan_obj = plan_res.get("plan")
            if plan_obj and "id" in plan_obj:
                plan_id = plan_obj["id"]
                with connect() as conn:
                    # Load current plan data
                    plan_row = conn.execute("SELECT data FROM wb_parallel_plan WHERE id=?", (plan_id,)).fetchone()
                    if plan_row:
                        try:
                            pdata = json.loads(plan_row[0] or "{}")
                        except Exception:
                            pdata = {}
                        
                        # Get requirement extra fields if available
                        r_title = req_title
                        r_branch = req_branch
                        r_worktree = ""
                        try:
                            r_row = conn.execute("SELECT title, branch, worktree FROM requirement WHERE id=?", (req.requirement_id,)).fetchone() if req.requirement_id else None
                            if r_row:
                                r_title = r_row[0] or r_title
                                r_branch = r_row[1] or r_branch
                                r_worktree = r_row[2] or ""
                        except Exception:
                            pass

                        pdata["requirement_title"] = r_title
                        pdata["requirement_branch"] = r_branch
                        pdata["requirement_worktree"] = r_worktree

                        conn.execute(
                            "UPDATE wb_parallel_plan SET data=?, updated=? WHERE id=?",
                            (json.dumps(pdata), now_iso_fn(), plan_id),
                        )
                        plan_obj["data"] = pdata
                    
                    if req.requirement_id:
                        sync_kanban(conn, req.requirement_id, "doing")
                    conn.commit()

        if isinstance(plan_res, dict) and "plan" in plan_res and "plan_id" not in plan_res:
            plan_res["plan_id"] = plan_res["plan"]["id"]
        return plan_res

    @router.post("/parallel/plans/{plan_id}/launch")
    def launch_parallel_plan(plan_id: str):
        require_enabled_fn()
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plan = load_plan(conn, plan_id)
            approval_digest = plan["approval_digest"]
            ts = now_iso_fn()
            conn.execute(
                """
                UPDATE wb_parallel_plan
                SET approved_digest=?, status='running', updated=?
                WHERE id=?
                """,
                (approval_digest, ts, plan_id),
            )
            conn.execute(
                """
                UPDATE wb_workstream
                SET status='pending', error='', updated=?
                WHERE plan_id=? AND status IN ('interrupted', 'failed')
                """,
                (ts, plan_id),
            )
            req_id = plan.get("requirement_id") or plan.get("data", {}).get("requirement_id", "")
            if req_id:
                sync_kanban(conn, req_id, "doing")
            record_event(conn, plan_id, "", "plan_launched", "user", f"方案 {plan['title']} 已批准启动", "")
            conn.commit()

        started = schedule_ready(plan_id)
        with connect() as conn:
            plan_updated = load_plan(conn, plan_id)
            workstreams = load_workstreams(conn, plan_id)
            return {
                "status": "running",
                "started_workstreams": started,
                "plan": plan_updated,
                "workstreams": workstreams,
            }

    @router.get("/parallel/plans/{plan_id}/workstreams/{ws_id}/logs")
    def get_workstream_logs_route(plan_id: str, ws_id: str, since: int = Query(0, ge=0)):
        with connect() as conn:
            load_plan(conn, plan_id)
            ws_row = conn.execute("SELECT id FROM wb_workstream WHERE (id=? OR ws_key=?) AND plan_id=?", (ws_id, ws_id, plan_id)).fetchone()
            if not ws_row:
                raise HTTPException(404, "工作流不存在")
            real_ws_id = ws_row[0]
            ws = load_workstreams(conn, plan_id)
            ws_item = next((w for w in ws if w["id"] == real_ws_id), {})
            logs = get_ws_logs_fn(real_ws_id, since)
            return {
                "logs": logs,
                "workstream": ws_item,
            }

    @router.post("/parallel/plans/{plan_id}/verify")
    def verify_parallel_plan(plan_id: str):
        require_enabled_fn()
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plan = load_plan(conn, plan_id)
            workstreams = load_workstreams(conn, plan_id)

            issues = []
            has_failure = False
            for w in workstreams:
                if not w["included"]:
                    continue
                if w["status"] == "failed" or w.get("error"):
                    has_failure = True
                    issues.append({
                        "workstream_key": w["ws_key"],
                        "reason": w["error"] or "执行失败",
                        "fix_hint": "请根据报错修复并重试",
                    })
                elif w["status"] not in ("completed", "done"):
                    has_failure = True
                    issues.append({
                        "workstream_key": w["ws_key"],
                        "reason": f"工作流尚未完成（当前状态: {w['status']}）",
                        "fix_hint": "请等待子任务完成后再执行验收",
                    })

            passed = not has_failure
            conflicts = []
            integration_res = None

            if passed:
                # Check integration / candidate commits
                has_code_nodes = any(w["task_kind"] != "readonly" and w["candidate_commit"] for w in workstreams if w["included"])
                if has_code_nodes:
                    try:
                        integration_res = integrate_plan_fn(plan_id)
                    except Exception as ex:
                        passed = False
                        conflicts.append(str(ex))
                        issues.append({
                            "workstream_key": "integration",
                            "reason": f"集成阶段冲突或异常: {ex}",
                            "fix_hint": "请检查代码冲突并解决",
                        })

            ts = now_iso_fn()
            report_sections = []
            for w in workstreams:
                w_data = w.get("data") or {}
                rep = (w_data.get("report_md") or w_data.get("summary") or "").strip()
                if not rep:
                    try:
                        logs = get_ws_logs_fn(plan_id, w["id"], since=0) or []
                        lines = [item.get("line", "") for item in logs[-40:] if isinstance(item, dict) and item.get("line")]
                        rep = "\n".join(lines).strip()
                    except Exception:
                        rep = ""
                if rep:
                    report_sections.append(f"## [{w['ws_key']}] {w['name']}（执行器：{w['executor']}）\n\n{rep}")
            final_report = "\n\n---\n\n".join(report_sections)
            verifier_mode = "static"
            if passed:
                plan_data = plan["data"]
                verifier = plan_data.get("verify_executor", "")
                if verifier and verifier not in ("offline", "aliyun"):
                    installed = {a["id"]: a for a in cli_agents.list_agents(conn, probe_versions=False)}
                    agent = installed.get(verifier)
                    if agent and agent.get("installed"):
                        verifier_mode = "cli"
                        prompt_full = (
                            (plan_data.get("verify_prompt") or "请依据验收条件审查当前仓库的实现，并仅输出 JSON：{\"passed\": bool, \"summary\": str, \"issues\": list}。")
                            + "\n需求目标：" + plan.get("goal", "")
                            + "\n验收条件：" + plan.get("acceptance", "")
                            + "\n工作流汇总：" + final_report
                            + "\n静态检查：" + json.dumps({"passed": passed, "issues": issues}, ensure_ascii=False)
                        )
                        try:
                            root = root_for(conn, plan["repository_id"])
                            result = cli_agents.execute_cli_agent(
                                verifier, prompt_full, root, timeout=90, conn=conn,
                                mode="readonly", model=plan_data.get("verify_model", ""),
                            )
                            verifier_result = json.loads(parallel_planner._strip_json_fences(result.get("stdout") or result.get("output") or ""))
                            passed = passed and bool(verifier_result.get("passed"))
                            summary = str(verifier_result.get("summary") or "")
                            cli_issues = verifier_result.get("issues", [])
                            if isinstance(cli_issues, list):
                                issues.extend(cli_issues)
                        except Exception as exc:
                            passed = False
                            summary = f"CLI 验收执行失败：{exc}"
                            issues.append({"workstream_key": "verification", "reason": summary, "fix_hint": "检查验收 CLI 输出及本机配置"})
                    else:
                        summary = None
                else:
                    summary = None
            else:
                summary = None

            verification = {
                "passed": passed,
                "summary": summary or (("验证通过，所有工作流执行完毕" + ("并无冲突集成。" if integration_res else "，已汇总多 Agent 分析报告。")) if passed else f"验证发现 {len(issues)} 处问题或失败。"),
                "issues": issues,
                "checked_at": ts,
                "conflicts": conflicts,
                "final_report": final_report,
                "verifier_mode": verifier_mode,
            }

            plan_data = plan["data"]
            plan_data["verification"] = verification

            auto_rework_triggered = False
            if passed:
                conn.execute(
                    "UPDATE wb_parallel_plan SET status='verifying', data=?, updated=? WHERE id=?",
                    (json.dumps(plan_data), ts, plan_id),
                )
                req_id = plan.get("requirement_id") or plan.get("data", {}).get("requirement_id", "")
                if req_id:
                    sync_kanban(conn, req_id, "review")
                record_event(conn, plan_id, "", "plan_verified_passed", "system", "方案验证通过", "")
            else:
                auto_rework = plan_data.get("auto_rework", False)
                rework_round = plan.get("rework_round", 0)
                max_rework_rounds = plan.get("max_rework_rounds", 2)

                if auto_rework and rework_round < max_rework_rounds:
                    auto_rework_triggered = True
                    plan["rework_round"] = rework_round + 1
                    conn.execute(
                        "UPDATE wb_parallel_plan SET status='reworking', rework_round=rework_round+1, data=?, updated=? WHERE id=?",
                        (json.dumps(plan_data), ts, plan_id),
                    )
                    # Reset issue workstreams to pending
                    issue_keys = {i["workstream_key"] for i in issues}
                    for w in workstreams:
                        if w["ws_key"] in issue_keys or w["status"] == "failed":
                            w_data = w["data"]
                            w_data["rework_feedback"] = next((i["reason"] for i in issues if i["workstream_key"] == w["ws_key"]), "验证未通过，请返工")
                            conn.execute(
                                "UPDATE wb_workstream SET status='pending', error='', rework_count=rework_count+1, data=?, updated=? WHERE id=?",
                                (json.dumps(w_data), ts, w["id"]),
                            )
                    record_event(conn, plan_id, "", "auto_rework_triggered", "system", f"触发自动返工 (round {plan['rework_round']})", "")
                else:
                    conn.execute(
                        "UPDATE wb_parallel_plan SET status='partial_failed', data=?, updated=? WHERE id=?",
                        (json.dumps(plan_data), ts, plan_id),
                    )
                    record_event(conn, plan_id, "", "plan_verified_failed", "system", "方案验证失败", json.dumps(issues, ensure_ascii=False))

            conn.commit()

        if auto_rework_triggered:
            schedule_ready(plan_id)

        with connect() as conn:
            return {
                "passed": passed,
                "verification": verification,
                "auto_rework_triggered": auto_rework_triggered,
                "plan": load_plan(conn, plan_id),
                "workstreams": load_workstreams(conn, plan_id),
                "integration": integration_res,
            }

    @router.post("/parallel/plans/{plan_id}/confirm")
    def confirm_parallel_plan(plan_id: str, req: ConfirmPlanRequest | None = None):
        require_enabled_fn()
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plan = load_plan(conn, plan_id)
            ts = now_iso_fn()
            conn.execute(
                "UPDATE wb_parallel_plan SET status='accepted', updated=? WHERE id=?",
                (ts, plan_id),
            )
            req_id = plan.get("requirement_id") or plan.get("data", {}).get("requirement_id", "")
            if req_id:
                sync_kanban(conn, req_id, "done")

            note = (req.note if req else "") or "用户确认并接受方案"
            record_event(conn, plan_id, "", "plan_accepted", "user", note, "")
            conn.commit()

        with connect() as conn:
            return {
                "status": "accepted",
                "plan": load_plan(conn, plan_id),
                "workstreams": load_workstreams(conn, plan_id),
            }

    @router.post("/parallel/plans/{plan_id}/iterate")
    def iterate_parallel_plan(plan_id: str, req: IteratePlanRequest):
        require_enabled_fn()
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            plan = load_plan(conn, plan_id)
            plan_data = plan["data"]
            if "iterations" not in plan_data:
                plan_data["iterations"] = []
            ts = now_iso_fn()
            plan_data["iterations"].append({
                "feedback": req.feedback,
                "created": ts,
            })
            conn.execute(
                "UPDATE wb_parallel_plan SET status='planned', data=?, updated=? WHERE id=?",
                (json.dumps(plan_data), ts, plan_id),
            )
            record_event(conn, plan_id, "", "plan_iterated", "user", "方案追加迭代反馈", req.feedback)
            conn.commit()

        with connect() as conn:
            return {
                "plan": load_plan(conn, plan_id),
                "workstreams": load_workstreams(conn, plan_id),
            }
