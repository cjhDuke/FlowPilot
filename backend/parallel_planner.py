"""Parallel planner and workstream graph validation for S6."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import uuid
from pathlib import Path
from typing import Literal
import cli_agents
from pydantic import BaseModel, Field, field_validator

import httpx

import parallel_git
import codex_adapter
import aliyun_adapter
import repositories


class WorkstreamSpec(BaseModel, extra="forbid"):
    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=160)
    goal: str = Field(min_length=1, max_length=2000)
    scope_files: list[str] = Field(default_factory=list)
    interface_notes: str = ""
    depends_on: list[str] = Field(default_factory=list)
    mode: Literal["parallel", "serial"] = "parallel"
    executor: str = "codex"

    @field_validator("executor")
    @classmethod
    def validate_executor(cls, v: str) -> str:
        if not cli_agents.is_valid_executor(v):
            raise ValueError(f"不支持的执行器: {v}")
        return v


class GeneratedPlan(BaseModel, extra="forbid"):
    title: str = Field(min_length=1, max_length=200)
    interface_contract: str = Field(default="", max_length=4000)
    serial_notes: str = ""
    recommend_single_agent: bool = False
    single_agent_reason: str = ""
    workstreams: list[WorkstreamSpec] = Field(min_length=1, max_length=8)


def _fail(message: str):
    raise ValueError(message)


def validate_plan_graph(workstreams: list[dict]) -> dict:
    """Validate workstream graph:
    - At least 1 workstream, unique keys.
    - depends_on references must exist, no self-dependency.
    - DAG topological sort and cycle detection (raises ValueError if cycle exists).
    - Scope overlap static check between parallel workstreams without dependency ordering.
    Returns: {"order": topo_keys, "overlaps": [...], "warnings": [...]}
    """
    if not isinstance(workstreams, list) or not workstreams:
        _fail("工作流列表不能为空。")

    keys = set()
    ws_map = {}
    for w in workstreams:
        # Validate through Pydantic to ensure strict schema
        spec = WorkstreamSpec(**w)
        if spec.key in keys:
            _fail(f"工作流 key 重复: {spec.key}")
        keys.add(spec.key)
        ws_map[spec.key] = spec

    # Check depends_on existence and self-dependency
    adj = {k: set() for k in keys}
    in_degree = {k: 0 for k in keys}

    for k, spec in ws_map.items():
        for dep in spec.depends_on:
            if dep not in ws_map:
                _fail(f"工作流 {k} 依赖的 key 不存在: {dep}")
            if dep == k:
                _fail(f"工作流不能自依赖: {k}")
            # dep must run before k
            adj[dep].add(k)
            in_degree[k] += 1

    # Topological sort (Kahn's algorithm) for cycle detection
    queue = [k for k in keys if in_degree[k] == 0]
    queue.sort()  # deterministic order
    topo_order = []

    while queue:
        curr = queue.pop(0)
        topo_order.append(curr)
        for nxt in sorted(list(adj[curr])):
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)

    if len(topo_order) != len(keys):
        _fail("工作流依赖存在循环（Cycle detected in workstream graph）。")

    # Scope overlap static check between parallel workstreams without strict dependency order
    # Two parallel workstreams overlap if their normalized scopes intersect (exact match or prefix).
    overlaps = []
    warnings = []

    ws_list = list(ws_map.values())
    for i in range(len(ws_list)):
        for j in range(i + 1, len(ws_list)):
            w1 = ws_list[i]
            w2 = ws_list[j]
            # If both are parallel and neither depends on the other (directly or indirectly)
            # Let's check if there's a reachability path between them
            def reaches(a, b, visited=None):
                if visited is None:
                    visited = set()
                if a == b:
                    return True
                visited.add(a)
                for nxt in adj[a]:
                    if nxt not in visited and reaches(nxt, b, visited):
                        return True
                return False

            has_dep = reaches(w1.key, w2.key) or reaches(w2.key, w1.key)
            if w1.mode == "parallel" and w2.mode == "parallel" and not has_dep:
                # Check scope overlap
                s1 = parallel_git.validate_scope_paths(w1.scope_files)
                s2 = parallel_git.validate_scope_paths(w2.scope_files)
                
                # If either has empty scope, it touches everything (overlap with all)
                if not s1 or not s2:
                    overlaps.append({"workstreams": [w1.key, w2.key], "reason": "全域范围重叠"})
                    warnings.append(f"工作流 {w1.key} 与 {w2.key} 范围存在重叠（全域或未限制），建议设为串行或划分明确范围。")
                else:
                    # Check path intersection
                    intersect = False
                    for path1 in s1:
                        for path2 in s2:
                            p1_norm = path1.replace("\\", "/")
                            p2_norm = path2.replace("\\", "/")
                            if p1_norm.endswith("/"):
                                if p2_norm == p1_norm.rstrip("/") or p2_norm.startswith(p1_norm):
                                    intersect = True
                                    break
                            elif p2_norm.endswith("/"):
                                if p1_norm == p2_norm.rstrip("/") or p1_norm.startswith(p2_norm):
                                    intersect = True
                                    break
                            else:
                                if p1_norm == p2_norm:
                                    intersect = True
                                    break
                        if intersect:
                            break
                    if intersect:
                        overlaps.append({"workstreams": [w1.key, w2.key], "reason": "文件路径范围重叠"})
                        warnings.append(f"并行工作流 {w1.key} ({w1.scope_files}) 与 {w2.key} ({w2.scope_files}) 存在文件范围重叠，建议改为串行模式或调整范围。")

    return {
        "order": topo_order,
        "overlaps": overlaps,
        "warnings": warnings
    }


def compute_plan_digest(plan_payload: dict) -> str:
    """Compute stable SHA-256 digest of core plan fields."""
    canonical_fields = {
        "repository_id": plan_payload.get("repository_id", ""),
        "goal": plan_payload.get("goal", ""),
        "acceptance": plan_payload.get("acceptance", ""),
        "base_commit": plan_payload.get("base_commit", ""),
        "target_branch": plan_payload.get("target_branch", ""),
        "interface_contract": plan_payload.get("interface_contract", ""),
        "serial_notes": plan_payload.get("serial_notes", ""),
        "plan_revision": plan_payload.get("plan_revision", 1),
        "max_rework_rounds": plan_payload.get("max_rework_rounds", 2),
        "max_duration_sec": plan_payload.get("max_duration_sec", 1800),
        "max_parallel": plan_payload.get("max_parallel", 4),
        "workstreams": []
    }
    
    ws_list = plan_payload.get("workstreams", [])
    # Sort workstreams by key for stability
    sorted_ws = sorted(ws_list, key=lambda x: x.get("key", ""))
    for w in sorted_ws:
        canonical_ws = {
            "key": w.get("key", ""),
            "name": w.get("name", ""),
            "goal": w.get("goal", ""),
            "scope_files": sorted(w.get("scope_files", [])),
            "interface_notes": w.get("interface_notes", ""),
            "depends_on": sorted(w.get("depends_on", [])),
            "mode": w.get("mode", "parallel"),
            "executor": w.get("executor", "codex")
        }
        canonical_fields["workstreams"].append(canonical_ws)

    raw_json = json.dumps(canonical_fields, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw_json.encode("utf-8")).hexdigest()


def generate_plan_offline(goal: str, acceptance: str, repo_files: list[str], *, default_executor: str = "offline") -> dict:
    """Deterministic offline planner splitting goal into 2 or more workstreams."""
    g_lower = goal.lower()
    is_simple = len(goal) < 30 and "and" not in g_lower and "与" not in goal and "," not in goal
    
    # Filter backend or frontend files if available, otherwise split repo files
    backend_files = [f for f in repo_files if f.startswith("backend/") or "backend" in f]
    frontend_files = [f for f in repo_files if f.startswith("frontend/") or "frontend" in f]
    other_files = [f for f in repo_files if f not in backend_files and f not in frontend_files]

    if not backend_files and not frontend_files:
        mid = max(1, len(repo_files) // 2)
        scope1 = repo_files[:mid] if repo_files else ["backend/"]
        scope2 = repo_files[mid:] if repo_files else ["frontend/"]
    else:
        scope1 = backend_files if backend_files else ["backend/"]
        scope2 = frontend_files if frontend_files else (other_files if other_files else ["frontend/"])

    workstreams = [
        {
            "key": "ws-core",
            "name": "Core Implementation Workstream",
            "goal": f"Implement core logic for: {goal}",
            "scope_files": scope1,
            "interface_notes": "Expose clean internal functions and APIs.",
            "depends_on": [],
            "mode": "parallel",
            "executor": default_executor
        },
        {
            "key": "ws-tests",
            "name": "Tests & Validation Workstream",
            "goal": f"Implement unit tests and validation for acceptance criteria: {acceptance}",
            "scope_files": scope2,
            "interface_notes": "Depend on core module interfaces.",
            "depends_on": ["ws-core"],
            "mode": "serial",
            "executor": default_executor
        }
    ]

    plan_dict = {
        "title": f"Plan for: {goal[:50]}",
        "interface_contract": "Modules must communicate via well-defined Python function signatures.",
        "serial_notes": "Tests run serially after core implementation.",
        "recommend_single_agent": is_simple,
        "single_agent_reason": "Goal is relatively straightforward; single agent execution is also viable." if is_simple else "",
        "workstreams": workstreams
    }

    # Validate graph & model
    plan_obj = GeneratedPlan(**plan_dict)
    validate_plan_graph([w.model_dump() for w in plan_obj.workstreams])
    return plan_obj.model_dump()


def _strip_json_fences(text: str) -> str:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned


def _list_repo_files(repo_root: str, base_commit: str, limit: int = 200) -> list[str]:
    try:
        files_bytes = repositories._git(Path(repo_root), "ls-tree", "-r", "--name-only", base_commit)
        files = [
            line.strip().replace("\\", "/")
            for line in files_bytes.decode("utf-8", "replace").splitlines()
            if line.strip()
        ]
        return files[:limit]
    except Exception:
        return []


def generate_plan_with_tool(repo_root: str, base_commit: str, goal: str, acceptance: str, planner_tool: str, *, db_path: str = "", default_executor: str = "codex") -> dict:
    """Generate plan using specified planner tool: offline, aliyun, or codex."""
    repo_files = _list_repo_files(repo_root, base_commit)
    if planner_tool == "offline":
        return generate_plan_offline(goal, acceptance, repo_files, default_executor=default_executor)

    schema_hint = json.dumps(GeneratedPlan.model_json_schema(), ensure_ascii=False)
    prompt = (
        "你是软件开发项目负责人。请将以下需求拆分为可并行或有序串行的工作流方案。\n"
        f"需求目标：{goal}\n"
        f"验收条件：{acceptance or '无额外说明'}\n"
        f"仓库文件参考（部分）：{json.dumps(repo_files[:80], ensure_ascii=False)}\n"
        f"默认执行器：{default_executor}\n"
        "规则：\n"
        "1. 共享接口先在 interface_contract 中明确约定；不同并行工作流的 scope_files 不应重叠。\n"
        "2. 无法独立并行的部分设为 mode='serial' 并在 serial_notes 中说明。\n"
        "3. 如果需求非常简单、单人路径更合适，设 recommend_single_agent=true 并说明理由。\n"
        f"4. 仅输出严格匹配以下 JSON Schema 的纯 JSON 对象：\n{schema_hint}\n"
    )

    if planner_tool == "aliyun":
        if not db_path:
            _fail("缺少数据库路径，无法读取已绑定的阿里云模型配置。")
        try:
            with sqlite3.connect(db_path) as conn:
                profile, api_key, _fp = aliyun_adapter.load_credentials(conn)
            body = {
                "model": profile["model"],
                "messages": [
                    {"role": "system", "content": "只输出严格合法的 JSON，不要附加解释。"},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.1,
                "response_format": {"type": "json_object"},
            }
            with httpx.Client(timeout=aliyun_adapter._TIMEOUT) as client:
                resp = client.post(
                    aliyun_adapter.REQUEST_URL,
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json=body,
                )
                resp.raise_for_status()
                payload = resp.json()
            raw_text = payload["choices"][0]["message"]["content"]
            parsed = json.loads(_strip_json_fences(raw_text))
            plan_obj = GeneratedPlan(**parsed)
            validate_plan_graph([w.model_dump() for w in plan_obj.workstreams])
            return plan_obj.model_dump()
        except Exception as e:
            _fail(f"阿里云规划器执行失败: {e}")

    if planner_tool == "codex":
        ws_uuid = str(uuid.uuid4())
        wt_path = ""
        try:
            ws_info = parallel_git.create_workstream_workspace(repo_root, base_commit, ws_uuid)
            wt_path = ws_info["workspace"]
            out_file = Path(tempfile.gettempdir()) / f"fp_plan_{ws_uuid}.json"
            schema_file = Path(tempfile.gettempdir()) / f"fp_plan_schema_{ws_uuid}.json"
            schema_file.write_text(schema_hint, encoding="utf-8")
            try:
                codex_bin = codex_adapter.executable()
                if not codex_bin:
                    _fail("未检测到本机 Codex CLI。")
                cmd = [
                    codex_bin, "exec",
                    "-s", "read-only",
                    "--output-schema", str(schema_file),
                    "-o", str(out_file),
                    "-",
                ]
                import subprocess
                proc = subprocess.run(
                    cmd, input=prompt, text=True, encoding="utf-8",
                    cwd=wt_path, capture_output=True, timeout=180,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if proc.returncode != 0 or not out_file.exists():
                    _fail(f"Codex 规划器退出异常 (code={proc.returncode})")
                raw_text = out_file.read_text(encoding="utf-8")
            finally:
                for tmp in (out_file, schema_file):
                    try:
                        tmp.unlink(missing_ok=True)
                    except OSError:
                        pass
            parsed = json.loads(_strip_json_fences(raw_text))
            plan_obj = GeneratedPlan(**parsed)
            validate_plan_graph([w.model_dump() for w in plan_obj.workstreams])
            return plan_obj.model_dump()
        except Exception as e:
            _fail(f"Codex 规划器执行失败: {e}")
        finally:
            if wt_path:
                parallel_git.cleanup_workspace(repo_root, wt_path, base_commit, ws_uuid)

    _fail(f"不支持的 planner_tool: {planner_tool}")
