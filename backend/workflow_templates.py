"""S7.2 reusable workflow templates, repository policies, and frozen workflow runs."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

import parallel
import policy_resolver
import repositories


SCHEMA = """
CREATE TABLE IF NOT EXISTS wb_workflow_template(
    id TEXT PRIMARY KEY,
    template_key TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    builtin INTEGER NOT NULL DEFAULT 0,
    latest_version INTEGER NOT NULL DEFAULT 1,
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS wb_workflow_template_ver(
    id TEXT PRIMARY KEY,
    template_id TEXT NOT NULL,
    template_key TEXT NOT NULL,
    version INTEGER NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    default_policy TEXT NOT NULL,
    version_policy TEXT NOT NULL,
    required_roles TEXT NOT NULL,
    dag TEXT NOT NULL,
    inputs TEXT NOT NULL,
    metadata TEXT NOT NULL,
    digest TEXT NOT NULL,
    created TEXT NOT NULL,
    UNIQUE(template_key, version)
);
CREATE INDEX IF NOT EXISTS idx_wb_template_ver_key ON wb_workflow_template_ver(template_key, version);

CREATE TABLE IF NOT EXISTS wb_repo_policy(
    repository_id TEXT PRIMARY KEY,
    policy_override TEXT NOT NULL,
    project_params TEXT NOT NULL,
    updated TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS wb_workflow_run(
    id TEXT PRIMARY KEY,
    repository_id TEXT NOT NULL,
    template_key TEXT NOT NULL,
    template_version INTEGER NOT NULL,
    template_digest TEXT NOT NULL,
    goal TEXT NOT NULL,
    acceptance TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    approval_digest TEXT NOT NULL,
    resolved_policy_json TEXT NOT NULL,
    inputs TEXT NOT NULL,
    dag TEXT NOT NULL,
    linked_kind TEXT NOT NULL DEFAULT '',
    linked_id TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL,
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_workflow_run_repo ON wb_workflow_run(repository_id, created);
CREATE INDEX IF NOT EXISTS idx_wb_workflow_run_created ON wb_workflow_run(created);

CREATE TABLE IF NOT EXISTS wb_workflow_run_event(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    created TEXT NOT NULL,
    event_type TEXT NOT NULL,
    node_key TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT 'system',
    status TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_wb_workflow_run_event_run ON wb_workflow_run_event(run_id, seq);
"""

_TEMPLATE_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
_WINDOWS_PATH_RE = re.compile(r"[A-Za-z]:\\")
_PRIVATE_POSIX_PATH_RE = re.compile(r"/(?:Users|home)/", re.IGNORECASE)
_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9]{10,}", re.IGNORECASE),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]+", re.IGNORECASE),
    re.compile(r"api[_-]?key\s*[:=]", re.IGNORECASE),
    re.compile(r"password\s*[:=]", re.IGNORECASE),
    re.compile(r"secret\s*[:=]", re.IGNORECASE),
)
_PRIVATE_ID_RE = re.compile(
    r"\b(?:session_id|thread_id|conversation_id)\s*[:=]\s*[\"']?([A-Za-z0-9._:-]+)",
    re.IGNORECASE,
)
_PRIVATE_ID_KEYS = {"session_id", "thread_id", "conversation_id"}
_READONLY_TEMPLATES = {"diff-review", "release-prep"}
_LOCAL_TEMPLATE_FIELDS = {
    "id", "template_id", "repository_id", "repo_id", "run_id", "root", "path",
    "local_path", "created", "updated", "published_at", "builtin",
}
_EXTERNAL_EXECUTORS = {"codex", "aliyun", "claude"}


BUILTIN_TEMPLATES: dict[str, dict[str, Any]] = {
    "small-fix": {
        "template_key": "small-fix",
        "name": "小修复标准流",
        "description": "面向范围集中的小修复，默认单执行者在隔离范围完成实现、验证与验收。",
        "category": "development",
        "default_policy": {
            "role_bindings": {"developer": "codex"},
            "max_concurrency": 1,
            "max_rework_rounds": 2,
            "allow_external": False,
            "write_scope": {
                "mode": "isolated",
                "allowed_paths": [],
                "forbidden_paths": [".git", ".env"],
            },
        },
        "required_roles": ["developer"],
        "dag": {
            "nodes": [
                {"key": "implement", "name": "实现小修复", "role": "developer", "depends_on": []},
                {"key": "verify", "name": "运行验证", "role": "verifier", "depends_on": ["implement"]},
                {"key": "accept", "name": "汇总验收", "role": "developer", "depends_on": ["verify"]},
            ],
        },
        "inputs": [
            {"key": "goal", "label": "修复目标", "required": True},
            {"key": "acceptance", "label": "验收条件", "required": False},
        ],
    },
    "cross-module-feature": {
        "template_key": "cross-module-feature",
        "name": "跨模块功能并行流",
        "description": "适用于跨模块功能：先规划与拆分，必要时并行实现，再统一集成、验证与评审。",
        "category": "development",
        "default_policy": {
            "role_bindings": {
                "planner": "codex",
                "developer": "codex",
                "reviewer": "aliyun",
                "verifier": "offline",
            },
            "max_concurrency": 2,
            "max_rework_rounds": 2,
            "write_scope": {
                "mode": "isolated",
                "allowed_paths": [],
                "forbidden_paths": [".git", ".env"],
            },
        },
        "required_roles": ["planner", "developer"],
        "dag": {
            "nodes": [
                {"key": "plan", "name": "规划接口与工作流", "role": "planner", "depends_on": []},
                {"key": "parallel_implement", "name": "并行实现", "role": "developer", "depends_on": ["plan"]},
                {"key": "integrate", "name": "统一集成", "role": "developer", "depends_on": ["parallel_implement"]},
                {"key": "verify", "name": "集成验证", "role": "verifier", "depends_on": ["integrate"]},
                {
                    "key": "peer_review",
                    "name": "独立同行评审",
                    "role": "reviewer",
                    "depends_on": ["verify"],
                    "optional": True,
                },
                {"key": "accept", "name": "验收汇总", "role": "developer", "depends_on": ["peer_review"]},
            ],
        },
        "inputs": [
            {"key": "goal", "label": "功能目标", "required": True},
            {"key": "workstream_hints", "label": "模块边界提示", "required": False},
        ],
    },
    "diff-review": {
        "template_key": "diff-review",
        "name": "现有差异只读审查流",
        "description": "只读检查现有差异，给出独立审查与报告，严禁修改工作区代码。",
        "category": "review",
        "default_policy": {
            "write_scope": {
                "mode": "readonly",
                "allowed_paths": [],
                "forbidden_paths": [".git", ".env"],
            },
        },
        "required_roles": ["reviewer"],
        "dag": {
            "nodes": [
                {"key": "readonly_inspect", "name": "只读检查差异", "role": "reviewer", "depends_on": []},
                {"key": "independent_review", "name": "独立审查", "role": "reviewer", "depends_on": ["readonly_inspect"]},
                {"key": "report", "name": "输出审查报告", "role": "verifier", "depends_on": ["independent_review"]},
            ],
        },
        "inputs": [
            {"key": "goal", "label": "审查关注点", "required": True},
        ],
    },
    "release-prep": {
        "template_key": "release-prep",
        "name": "发布准备检查流",
        "description": "只读盘点变更、验证项与发布说明草案，不修改代码且绝不自动 push。",
        "category": "release",
        "default_policy": {
            "role_bindings": {"verifier": "offline"},
            "write_scope": {
                "mode": "readonly",
                "allowed_paths": [],
                "forbidden_paths": [".git", ".env"],
            },
            "auto_push": False,
        },
        "required_roles": ["verifier"],
        "dag": {
            "nodes": [
                {"key": "change_inventory", "name": "盘点当前变更", "role": "verifier", "depends_on": []},
                {"key": "verify_all", "name": "核对验证清单", "role": "verifier", "depends_on": ["change_inventory"]},
                {"key": "release_notes", "name": "生成更新说明草案", "role": "verifier", "depends_on": ["verify_all"]},
            ],
        },
        "inputs": [
            {"key": "goal", "label": "发布目标", "required": True},
        ],
    },
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def templates_enabled() -> bool:
    return os.environ.get("FLOWPILOT_TEMPLATES", "1") != "0"


def _require_enabled() -> None:
    if not templates_enabled():
        raise HTTPException(
            403,
            "工作流模板功能已通过 FLOWPILOT_TEMPLATES=0 暂停，仅保留历史只读查询。",
        )


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _json_loads(value: Any, default: Any):
    if value in (None, ""):
        return copy.deepcopy(default)
    if isinstance(value, (dict, list)):
        return copy.deepcopy(value)
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return copy.deepcopy(default)
    return parsed


def _deep_merge(base: dict, patch: dict) -> dict:
    result = copy.deepcopy(base) if isinstance(base, dict) else {}
    if not isinstance(patch, dict):
        return result
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _row_dict(conn, table: str, row) -> dict:
    if row is None:
        return {}
    if isinstance(row, sqlite3.Row):
        return dict(row)
    columns = [item[1] for item in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    return dict(zip(columns, row))


def _is_nonempty(value: Any) -> bool:
    return value not in (None, "", [], {})


def _check_private_string(value: str, location: str) -> None:
    if _WINDOWS_PATH_RE.search(value) or _PRIVATE_POSIX_PATH_RE.search(value):
        raise HTTPException(400, f"模板字段 {location} 含本机绝对路径或私人路径，禁止共享。")
    for pattern in _SECRET_PATTERNS:
        if pattern.search(value):
            raise HTTPException(400, f"模板字段 {location} 含疑似敏感凭据，禁止保存或共享。")
    match = _PRIVATE_ID_RE.search(value)
    if match and match.group(1).strip():
        raise HTTPException(400, f"模板字段 {location} 含硬编码私人会话标识，禁止保存或共享。")


def _sanitize_scan(value: Any, location: str = "$") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise HTTPException(400, f"模板字段 {location} 的键必须是字符串。")
            _check_private_string(key, f"{location}.<key>")
            normalized_key = key.strip().lower().replace("-", "_")
            if normalized_key in _PRIVATE_ID_KEYS and _is_nonempty(item):
                raise HTTPException(400, f"模板字段 {location}.{key} 含非空私人会话标识，禁止保存或共享。")
            _sanitize_scan(item, f"{location}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _sanitize_scan(item, f"{location}[{index}]")
    elif isinstance(value, str):
        _check_private_string(value, location)


def _dag_dependencies(dag: dict) -> dict[str, list[str]]:
    nodes = dag.get("nodes") or []
    dependencies: dict[str, list[str]] = {}
    for node in nodes:
        key = node["key"]
        deps = []
        for dep in node.get("depends_on") or []:
            if dep not in deps:
                deps.append(dep)
        dependencies[key] = deps
    for edge in dag.get("edges") or []:
        source, target = edge["from"], edge["to"]
        if source not in dependencies[target]:
            dependencies[target].append(source)
    return dependencies


def _topological_order(dag: dict) -> list[str]:
    dependencies = _dag_dependencies(dag)
    remaining = set(dependencies)
    order: list[str] = []
    while remaining:
        ready = sorted(
            key for key in remaining
            if all(dep not in remaining for dep in dependencies[key])
        )
        if not ready:
            raise ValueError("DAG 存在循环依赖。")
        for key in ready:
            remaining.remove(key)
            order.append(key)
    return order


def _normalize_dag(raw_dag: Any) -> dict:
    if isinstance(raw_dag, list):
        raw_nodes = raw_dag
        raw_edges = []
        dag_extra: dict[str, Any] = {}
    elif isinstance(raw_dag, dict):
        raw_nodes = raw_dag.get("nodes")
        raw_edges = raw_dag.get("edges") or []
        dag_extra = copy.deepcopy(raw_dag)
    else:
        raise HTTPException(400, "模板 dag 必须是节点列表或包含 nodes 的对象。")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise HTTPException(400, "模板 DAG 至少需要一个节点。")
    if not isinstance(raw_edges, list):
        raise HTTPException(400, "模板 DAG 的 edges 必须是列表。")

    nodes: list[dict[str, Any]] = []
    keys: list[str] = []
    key_set: set[str] = set()
    for index, raw_node in enumerate(raw_nodes):
        if not isinstance(raw_node, dict):
            raise HTTPException(400, f"模板 DAG 第 {index + 1} 个节点必须是对象。")
        key = raw_node.get("key") or raw_node.get("id") or raw_node.get("node_key")
        if not isinstance(key, str) or not key.strip():
            raise HTTPException(400, f"模板 DAG 第 {index + 1} 个节点缺少 key。")
        key = key.strip()
        if key in key_set:
            raise HTTPException(400, f"模板 DAG 存在重复节点 {key}。")
        raw_depends = raw_node.get("depends_on", [])
        if raw_depends is None:
            raw_depends = []
        if not isinstance(raw_depends, list) or any(not isinstance(dep, str) or not dep.strip() for dep in raw_depends):
            raise HTTPException(400, f"模板 DAG 节点 {key} 的 depends_on 必须是字符串列表。")
        depends = []
        for dep in raw_depends:
            dep = dep.strip()
            if dep not in depends:
                depends.append(dep)
        node = copy.deepcopy(raw_node)
        node["key"] = key
        node["depends_on"] = depends
        nodes.append(node)
        keys.append(key)
        key_set.add(key)

    edges: list[dict[str, str]] = []
    seen_edges: set[tuple[str, str]] = set()
    for index, raw_edge in enumerate(raw_edges):
        if not isinstance(raw_edge, dict):
            raise HTTPException(400, f"模板 DAG 第 {index + 1} 条边必须是对象。")
        source = raw_edge.get("from") or raw_edge.get("source")
        target = raw_edge.get("to") or raw_edge.get("target")
        if source not in key_set or target not in key_set:
            raise HTTPException(400, "模板 DAG 的边引用了不存在的节点。")
        pair = (source, target)
        if pair not in seen_edges:
            seen_edges.add(pair)
            edges.append({"from": source, "to": target})

    for node in nodes:
        for dep in node["depends_on"]:
            if dep not in key_set:
                raise HTTPException(400, f"模板 DAG 节点 {node['key']} 引用了不存在的依赖 {dep}。")
            pair = (dep, node["key"])
            if pair not in seen_edges:
                seen_edges.add(pair)
                edges.append({"from": dep, "to": node["key"]})

    normalized = dag_extra if isinstance(raw_dag, dict) else {}
    normalized["nodes"] = nodes
    normalized["edges"] = edges
    try:
        _topological_order(normalized)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return normalized


def _enforce_template_locks(template_key: str, payload: dict) -> dict:
    result = copy.deepcopy(payload)
    if template_key in _READONLY_TEMPLATES:
        default_policy = result.setdefault("default_policy", {})
        if isinstance(default_policy, dict):
            write_scope = default_policy.setdefault("write_scope", {})
            if isinstance(write_scope, dict):
                write_scope["mode"] = "readonly"
        version_policy = result.get("version_policy")
        if isinstance(version_policy, dict):
            write_scope = version_policy.setdefault("write_scope", {})
            if isinstance(write_scope, dict):
                write_scope["mode"] = "readonly"
    if template_key == "release-prep":
        default_policy = result.setdefault("default_policy", {})
        if isinstance(default_policy, dict):
            default_policy["auto_push"] = False
        version_policy = result.get("version_policy")
        if isinstance(version_policy, dict):
            version_policy["auto_push"] = False
    return result


def sanitize_and_validate_template(payload: dict) -> dict:
    """Reject private paths, credentials, hardcoded session IDs, and invalid DAGs."""
    if not isinstance(payload, dict):
        raise HTTPException(400, "模板内容必须是 JSON 对象。")
    _sanitize_scan(payload)
    template_key = payload.get("template_key") or payload.get("key")
    if not isinstance(template_key, str) or not _TEMPLATE_KEY_RE.fullmatch(template_key.strip()):
        raise HTTPException(400, "template_key 必须是 1-80 位字母、数字、点、下划线或短横线。")
    template_key = template_key.strip()
    name = payload.get("name")
    if not isinstance(name, str) or not name.strip():
        raise HTTPException(400, "模板名称不能为空。")
    description = payload.get("description", "")
    category = payload.get("category", "custom")
    if not isinstance(description, str):
        raise HTTPException(400, "模板 description 必须是字符串。")
    if not isinstance(category, str):
        raise HTTPException(400, "模板 category 必须是字符串。")
    default_policy = payload.get("default_policy", {})
    if not isinstance(default_policy, dict):
        raise HTTPException(400, "模板 default_policy 必须是对象。")
    version_policy = payload.get("version_policy")
    if version_policy is None:
        version_policy = payload.get("policy")
    if version_policy is None:
        version_policy = {}
    if not isinstance(version_policy, dict):
        raise HTTPException(400, "模板 version_policy 必须是对象。")
    required_roles = payload.get("required_roles", [])
    if not isinstance(required_roles, list) or any(
        not isinstance(role, str) or not role.strip() for role in required_roles
    ):
        raise HTTPException(400, "模板 required_roles 必须是字符串列表。")
    inputs = payload.get("inputs", [])
    metadata = payload.get("metadata", {})
    if not isinstance(metadata, dict):
        raise HTTPException(400, "模板 metadata 必须是对象。")

    normalized = {
        "template_key": template_key,
        "name": name.strip(),
        "description": description,
        "category": category.strip() or "custom",
        "default_policy": copy.deepcopy(default_policy),
        "version_policy": copy.deepcopy(version_policy),
        "required_roles": list(dict.fromkeys(role.strip() for role in required_roles)),
        "dag": _normalize_dag(payload.get("dag")),
        "inputs": copy.deepcopy(inputs),
        "metadata": copy.deepcopy(metadata),
    }
    normalized = _enforce_template_locks(template_key, normalized)
    return normalized


def _version_digest(payload: dict) -> str:
    return _digest({
        "template_key": payload["template_key"],
        "name": payload["name"],
        "description": payload["description"],
        "category": payload["category"],
        "default_policy": payload["default_policy"],
        "version_policy": payload["version_policy"],
        "required_roles": payload["required_roles"],
        "dag": payload["dag"],
        "inputs": payload["inputs"],
        "metadata": payload["metadata"],
    })


def _insert_template_version(
    conn,
    template_key: str,
    version: int,
    payload: dict,
    *,
    builtin: bool,
    template_id: str | None = None,
    created: str | None = None,
) -> tuple[str, dict]:
    ts = created or now_iso()
    existing = conn.execute(
        "SELECT id FROM wb_workflow_template WHERE template_key=?",
        (template_key,),
    ).fetchone()
    if existing is None:
        template_id = template_id or str(uuid4())
        conn.execute(
            """
            INSERT INTO wb_workflow_template(
                id, template_key, name, description, category, builtin,
                latest_version, created, updated
            ) VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                template_id, template_key, payload["name"], payload["description"],
                payload["category"], 1 if builtin else 0, version, ts, ts,
            ),
        )
    else:
        template_id = existing[0]
        conn.execute(
            """
            UPDATE wb_workflow_template
            SET name=?, description=?, category=?, latest_version=?, updated=?
            WHERE template_key=?
            """,
            (
                payload["name"], payload["description"], payload["category"],
                version, ts, template_key,
            ),
        )
    version_id = str(uuid4())
    digest = _version_digest(payload)
    conn.execute(
        """
        INSERT INTO wb_workflow_template_ver(
            id, template_id, template_key, version, name, description, category,
            default_policy, version_policy, required_roles, dag, inputs, metadata,
            digest, created
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            version_id, template_id, template_key, version, payload["name"],
            payload["description"], payload["category"],
            _canonical_json(payload["default_policy"]),
            _canonical_json(payload["version_policy"]),
            _canonical_json(payload["required_roles"]),
            _canonical_json(payload["dag"]),
            _canonical_json(payload["inputs"]),
            _canonical_json(payload["metadata"]),
            digest, ts,
        ),
    )
    return template_id, {
        "id": version_id,
        "template_id": template_id,
        "template_key": template_key,
        "version": version,
        "name": payload["name"],
        "description": payload["description"],
        "category": payload["category"],
        "default_policy": copy.deepcopy(payload["default_policy"]),
        "version_policy": copy.deepcopy(payload["version_policy"]),
        "required_roles": copy.deepcopy(payload["required_roles"]),
        "dag": copy.deepcopy(payload["dag"]),
        "inputs": copy.deepcopy(payload["inputs"]),
        "metadata": copy.deepcopy(payload["metadata"]),
        "digest": digest,
        "created": ts,
    }


def init_tables(database: str):
    db_path = Path(database)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        has_repo = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='wb_repo'"
        ).fetchone() is not None
        has_s7 = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='wb_workflow_template'"
        ).fetchone() is not None
        if has_repo and not has_s7:
            utc_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            backup_path = db_path.parent / f"{db_path.stem}.pre-s7-{utc_tag}.sqlite3"
            with sqlite3.connect(str(backup_path)) as backup_conn:
                conn.backup(backup_conn)
            with sqlite3.connect(str(backup_path)) as verify_conn:
                if verify_conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0:
                    raise RuntimeError("S7 backup verification failed: empty backup.")

        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        for template_key, raw_template in BUILTIN_TEMPLATES.items():
            existing = conn.execute(
                "SELECT id, latest_version FROM wb_workflow_template WHERE template_key=?",
                (template_key,),
            ).fetchone()
            if existing is not None:
                continue
            cleaned = sanitize_and_validate_template(copy.deepcopy(raw_template))
            _insert_template_version(
                conn,
                template_key,
                1,
                cleaned,
                builtin=True,
                template_id=f"tpl-{template_key}",
            )
        conn.commit()


class TemplateCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_key: str | None = Field(default=None, max_length=80)
    key: str | None = Field(default=None, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    category: str = Field(default="custom", max_length=80)
    default_policy: dict[str, Any] = Field(default_factory=dict)
    version_policy: dict[str, Any] | None = None
    policy: dict[str, Any] | None = None
    required_roles: list[str] = Field(default_factory=list)
    dag: dict[str, Any] | list[dict[str, Any]]
    inputs: Any = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class TemplateUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_key: str | None = Field(default=None, max_length=80)
    key: str | None = Field(default=None, max_length=80)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    category: str | None = Field(default=None, max_length=80)
    default_policy: dict[str, Any] | None = None
    version_policy: dict[str, Any] | None = None
    policy: dict[str, Any] | None = None
    required_roles: list[str] | None = None
    dag: dict[str, Any] | list[dict[str, Any]] | None = None
    inputs: Any = None
    metadata: dict[str, Any] | None = None


class TemplateImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: str | None = None
    schema_version: int | None = None
    template: dict[str, Any] | None = None
    package: dict[str, Any] | None = None
    template_key: str | None = Field(default=None, max_length=80)
    key: str | None = Field(default=None, max_length=80)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    category: str | None = Field(default=None, max_length=80)
    default_policy: dict[str, Any] | None = None
    version_policy: dict[str, Any] | None = None
    policy: dict[str, Any] | None = None
    required_roles: list[str] | None = None
    dag: dict[str, Any] | list[dict[str, Any]] | None = None
    inputs: Any = None
    metadata: dict[str, Any] | None = None


class RepositoryPolicyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_override: dict[str, Any] | None = None
    policy: dict[str, Any] | None = None
    project_params: dict[str, Any] | None = None
    allowed_executors: list[str] | None = None
    role_bindings: dict[str, Any] | None = None
    max_concurrency: int | None = Field(default=None, ge=1, le=8)
    max_rework_rounds: int | None = Field(default=None, ge=0, le=10)
    allow_external: StrictBool | None = None
    write_scope: dict[str, Any] | None = None
    budget_limit: dict[str, Any] | None = None
    forbid_upgrade: StrictBool | None = None
    require_verified_model: StrictBool | None = None
    fallback_mode: Literal["pause", "lighter_allowed", "offline"] | None = None
    auto_push: StrictBool | None = None


class WorkflowPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: str = Field(min_length=1, max_length=120)
    template_key: str = Field(default="", max_length=80)
    goal: str = Field(min_length=1, max_length=4000, pattern=r"\S")
    acceptance: str = Field(default="", max_length=4000)
    inputs: dict[str, Any] = Field(default_factory=dict)
    run_override: dict[str, Any] = Field(default_factory=dict)
    workstream_hints: list[Any] = Field(default_factory=list)
    probe_override: dict[str, Any] | None = None


class WorkflowStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed: StrictBool
    approval_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    allow_external: StrictBool = False
    request_id: str | None = Field(default=None, max_length=120)


class WorkflowRetryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed: StrictBool = True
    request_id: str | None = Field(default=None, max_length=120)


CreateTemplateRequest = TemplateCreateRequest
UpdateTemplateRequest = TemplateUpdateRequest
ImportTemplateRequest = TemplateImportRequest


def _template_main(conn, template_key: str) -> dict:
    row = conn.execute(
        "SELECT * FROM wb_workflow_template WHERE template_key=?",
        (template_key,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "工作流模板不存在。")
    return _row_dict(conn, "wb_workflow_template", row)


def _version_record(conn, row) -> dict:
    item = _row_dict(conn, "wb_workflow_template_ver", row)
    if not item:
        raise HTTPException(404, "工作流模板版本不存在。")
    item["default_policy"] = _json_loads(item["default_policy"], {})
    item["version_policy"] = _json_loads(item["version_policy"], {})
    item["required_roles"] = _json_loads(item["required_roles"], [])
    item["dag"] = _json_loads(item["dag"], {"nodes": [], "edges": []})
    item["inputs"] = _json_loads(item["inputs"], [])
    item["metadata"] = _json_loads(item["metadata"], {})
    return item


def _template_version(conn, template_key: str, version: int) -> dict:
    row = conn.execute(
        "SELECT * FROM wb_workflow_template_ver WHERE template_key=? AND version=?",
        (template_key, version),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "工作流模板版本不存在。")
    return _version_record(conn, row)


def _public_template_main(main: dict) -> dict:
    result = copy.deepcopy(main)
    result["builtin"] = bool(result.get("builtin"))
    result["key"] = result.get("template_key", "")
    return result


def _template_summary(conn, main: dict) -> dict:
    latest = _template_version(conn, main["template_key"], int(main["latest_version"]))
    summary = _public_template_main(main)
    summary.update({
        "digest": latest["digest"],
        "default_policy": latest["default_policy"],
        "version_policy": latest["version_policy"],
        "required_roles": latest["required_roles"],
        "dag": latest["dag"],
        "inputs": latest["inputs"],
        "metadata": latest["metadata"],
        "latest_version_record": latest,
    })
    return summary


def _template_detail(conn, template_key: str) -> dict:
    main = _template_main(conn, template_key)
    latest_number = int(main["latest_version"])
    versions_rows = conn.execute(
        "SELECT * FROM wb_workflow_template_ver WHERE template_key=? ORDER BY version DESC",
        (template_key,),
    ).fetchall()
    versions = [_version_record(conn, row) for row in versions_rows]
    latest = next((item for item in versions if item["version"] == latest_number), None)
    if latest is None:
        latest = _template_version(conn, template_key, latest_number)
    return {
        "template": _public_template_main(main),
        "template_key": template_key,
        "latest_version": latest,
        "latest_version_number": latest_number,
        "versions": versions,
    }


def _recommend_template(goal: str) -> str:
    text = (goal or "").casefold()
    if any(token in text for token in ("审查", "review", "差异")):
        return "diff-review"
    if any(token in text for token in ("发布", "release", "发版")):
        return "release-prep"
    if any(token in text for token in ("跨模块", "前后端", "并行")):
        return "cross-module-feature"
    return "small-fix"


def _load_repo_policy(conn, repository_id: str) -> tuple[dict, dict, str]:
    repo = conn.execute(
        "SELECT id FROM wb_repo WHERE id=?",
        (repository_id,),
    ).fetchone()
    if repo is None:
        raise HTTPException(404, "仓库绑定不存在。")
    row = conn.execute(
        "SELECT * FROM wb_repo_policy WHERE repository_id=?",
        (repository_id,),
    ).fetchone()
    if row is None:
        return {}, {}, ""
    item = _row_dict(conn, "wb_repo_policy", row)
    return (
        _json_loads(item.get("policy_override"), {}),
        _json_loads(item.get("project_params"), {}),
        item.get("updated", ""),
    )


def _repo_root(conn, repository_id: str) -> str:
    row = conn.execute(
        "SELECT root FROM wb_repo WHERE id=?",
        (repository_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "仓库绑定不存在。")
    return row[0]


def _approval_digest(
    repository_id: str,
    template_key: str,
    template_version: int,
    template_digest: str,
    goal: str,
    acceptance: str,
    inputs: dict,
    resolved_policy: dict,
    dag: dict,
    dispatch: dict,
) -> str:
    return _digest({
        "repository_id": repository_id,
        "template_key": template_key,
        "template_version": template_version,
        "template_digest": template_digest,
        "goal": goal,
        "acceptance": acceptance,
        "inputs": inputs,
        "resolved_policy": resolved_policy,
        "dag": dag,
        "dispatch": dispatch,
    })


def _record_event(
    conn,
    run_id: str,
    event_type: str,
    *,
    node_key: str = "",
    actor: str = "system",
    status: str = "",
    summary: str = "",
    detail: str = "",
    data: dict | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO wb_workflow_run_event(
            run_id, created, event_type, node_key, actor, status, summary, detail, data
        ) VALUES (?,?,?,?,?,?,?,?,?)
        """,
        (
            run_id, now_iso(), event_type, node_key, actor, status,
            summary, detail, _canonical_json(data or {}),
        ),
    )


def _event_record(row) -> dict:
    return {
        "seq": row["seq"],
        "run_id": row["run_id"],
        "created": row["created"],
        "event_type": row["event_type"],
        "node_key": row["node_key"],
        "actor": row["actor"],
        "status": row["status"],
        "summary": row["summary"],
        "detail": row["detail"],
        "data": _json_loads(row["data"], {}),
    }


def _load_events(conn, run_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM wb_workflow_run_event WHERE run_id=? ORDER BY seq ASC",
        (run_id,),
    ).fetchall()
    return [_event_record(row) for row in rows]


def _run_record(conn, row) -> dict:
    item = dict(row) if isinstance(row, sqlite3.Row) else _row_dict(conn, "wb_workflow_run", row)
    data = _json_loads(item.get("data"), {})
    resolved = _json_loads(item.get("resolved_policy_json"), {})
    inputs = _json_loads(item.get("inputs"), {})
    dag = _json_loads(item.get("dag"), {"nodes": [], "edges": []})
    dispatch = data.get("dispatch", {}) if isinstance(data.get("dispatch"), dict) else {}
    template_row = conn.execute(
        "SELECT latest_version FROM wb_workflow_template WHERE template_key=?",
        (item.get("template_key", ""),),
    ).fetchone()
    latest_version = int(template_row[0]) if template_row else int(item["template_version"])
    return {
        "id": item["id"],
        "repository_id": item["repository_id"],
        "template_key": item["template_key"],
        "template_version": int(item["template_version"]),
        "template_digest": item["template_digest"],
        "goal": item["goal"],
        "acceptance": item["acceptance"],
        "status": item["status"],
        "approval_digest": item["approval_digest"],
        "resolved_policy": resolved,
        "resolved_policy_json": item["resolved_policy_json"],
        "inputs": inputs,
        "dag": dag,
        "linked_kind": item.get("linked_kind", ""),
        "linked_id": item.get("linked_id", ""),
        "data": data,
        "constraints_check": data.get("constraints_check", {}),
        "tool_probes": data.get("tool_probes", {}),
        "sources": data.get("sources", {}),
        "transparency_notes": data.get("transparency_notes", []),
        "dispatch_mode": dispatch.get("dispatch_mode", ""),
        "agent_count": dispatch.get("agent_count", 0),
        "dispatch_rationale": dispatch.get("dispatch_rationale", dispatch.get("rationale", "")),
        "latest_template_version": latest_version,
        "template_outdated": latest_version > int(item["template_version"]),
        "created": item["created"],
        "updated": item["updated"],
    }


def _runtime_graph(dag: dict, events: list[dict], run_status: str) -> dict:
    node_states: dict[str, dict] = {}
    terminal_types = {
        "node_started": "running",
        "node_completed": "completed",
        "node_failed": "failed",
        "node_skipped": "skipped",
    }
    for event in events:
        if event["event_type"] in terminal_types and event["node_key"]:
            node_states[event["node_key"]] = {
                "status": terminal_types[event["event_type"]],
                "seq": event["seq"],
                "summary": event["summary"],
            }
    nodes = []
    for node in dag.get("nodes", []):
        key = node.get("key", "")
        state = node_states.get(key, {"status": "pending", "seq": 0, "summary": ""})
        current = copy.deepcopy(node)
        current["status"] = state["status"]
        current["last_event_seq"] = state["seq"]
        current["last_event_summary"] = state["summary"]
        nodes.append(current)
    edges = copy.deepcopy(dag.get("edges") or [])
    return {
        "run_status": run_status,
        "blocked": run_status == "paused_policy",
        "nodes": nodes,
        "edges": edges,
    }


def _workflow_detail(conn, run_id: str) -> dict:
    row = conn.execute("SELECT * FROM wb_workflow_run WHERE id=?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "工作流运行不存在。")
    run = _run_record(conn, row)
    events = _load_events(conn, run_id)
    runtime = _runtime_graph(run["dag"], events, run["status"])
    return {
        "enabled": templates_enabled(),
        "run": run,
        "runtime_graph": runtime,
        "events": events,
        "latest_template_version": run["latest_template_version"],
    }


def _git_output(root: str, *args: str) -> list[str]:
    raw = repositories._git(root, *args)
    return [line for line in raw.decode("utf-8", "replace").splitlines() if line.strip()]


def _repo_snapshot(root: str) -> dict:
    result = {
        "base_commit": "",
        "status": [],
        "log": [],
        "read_errors": [],
    }
    try:
        result["base_commit"] = repositories._git(
            root, "rev-parse", "--verify", "HEAD^{commit}"
        ).decode("ascii", "strict").strip()
    except Exception as exc:  # noqa: BLE001
        result["read_errors"].append(f"读取 HEAD 失败：{exc}")
    try:
        result["status"] = _git_output(root, "status", "--short")
    except Exception as exc:  # noqa: BLE001
        result["read_errors"].append(f"读取 git status 失败：{exc}")
    try:
        result["log"] = _git_output(root, "log", "-n", "5", "--oneline")
    except Exception as exc:  # noqa: BLE001
        result["read_errors"].append(f"读取 git log 失败：{exc}")
    return result


def _small_fix_deliverables(root: str, run: dict, data: dict, policy: dict) -> dict:
    snapshot = _repo_snapshot(root)
    raw_ops = run.get("inputs", {}).get("offline_ops", [])
    ops = []
    if isinstance(raw_ops, list):
        for op in raw_ops:
            if isinstance(op, dict) and isinstance(op.get("path"), str):
                ops.append({"path": op["path"], "content_bytes": len(str(op.get("content", "")).encode("utf-8"))})
    scope = policy.get("write_scope", {}) if isinstance(policy.get("write_scope"), dict) else {}
    return {
        "kind": "small_fix",
        "mode": "isolated",
        "isolation": {
            "write_scope_mode": scope.get("mode", "isolated"),
            "base_commit": snapshot["base_commit"],
            "recorded_ops": ops,
            "original_workspace_untouched": True,
        },
        "git_status": snapshot["status"],
        "test_command": policy.get("project_params", {}).get("test_command", "")
        if isinstance(policy.get("project_params"), dict) else "",
        "read_errors": snapshot["read_errors"],
    }


def _diff_review_deliverables(root: str) -> dict:
    snapshot = _repo_snapshot(root)
    diff_stat: list[str] = []
    try:
        diff_stat = _git_output(root, "diff", "--stat")
    except Exception as exc:  # noqa: BLE001
        snapshot["read_errors"].append(f"读取 git diff 失败：{exc}")
    return {
        "kind": "diff_review",
        "readonly": True,
        "base_commit": snapshot["base_commit"],
        "git_status": snapshot["status"],
        "git_log": snapshot["log"],
        "diff_stat": diff_stat,
        "changed_files": [line[3:].strip() for line in snapshot["status"] if len(line) > 3],
        "findings": [
            "已只读检查工作区状态、近期提交和当前差异统计。",
            "未修改工作区代码，未执行任何提交或推送。",
        ],
        "read_errors": snapshot["read_errors"],
    }


def _release_prep_deliverables(root: str, policy: dict) -> dict:
    snapshot = _repo_snapshot(root)
    params = policy.get("project_params", {}) if isinstance(policy.get("project_params"), dict) else {}
    recent_commits = snapshot["log"]
    notes_lines = [
        "## 更新说明草案",
        "",
        "### 本次纳入提交",
    ]
    if recent_commits:
        notes_lines.extend(f"- {line}" for line in recent_commits)
    else:
        notes_lines.append("- 暂无可用提交记录")
    notes_lines.extend([
        "",
        "### 验证提示",
        f"- 测试命令：{params.get('test_command', '（未配置，请人工补充）')}",
        f"- 构建命令：{params.get('build_command', '（未配置）')}",
        "",
        "> 仅生成只读草稿，未修改代码、未提交、未 push。",
    ])
    checklist = [
        {
            "key": "working_tree",
            "label": "核对工作区状态",
            "status": "attention" if snapshot["status"] else "ready",
            "detail": snapshot["status"] or "工作区无未提交改动。",
        },
        {
            "key": "recent_commits",
            "label": "核对最近提交",
            "status": "ready" if recent_commits else "attention",
            "detail": recent_commits,
        },
        {
            "key": "test_command",
            "label": "人工执行测试命令",
            "status": "manual_required" if params.get("test_command") else "not_configured",
            "detail": params.get("test_command", ""),
        },
        {
            "key": "auto_push",
            "label": "禁止自动推送",
            "status": "ready",
            "detail": "auto_push=False；本流程绝不执行 git push。",
        },
    ]
    return {
        "kind": "release_prep",
        "readonly": True,
        "auto_push": False,
        "push_performed": False,
        "base_commit": snapshot["base_commit"],
        "git_status": snapshot["status"],
        "git_log": recent_commits,
        "checklist": checklist,
        "release_notes_draft": "\n".join(notes_lines),
        "read_errors": snapshot["read_errors"],
    }


def _create_parallel_plan_bridge(
    conn,
    run: dict,
    root: str,
    policy: dict,
    data: dict,
) -> tuple[dict, str, str]:
    has_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='wb_parallel_plan'"
    ).fetchone()
    if has_table is None:
        raise RuntimeError("并行计划表尚未初始化，无法桥接跨模块并行工作流。")
    snapshot = _repo_snapshot(root)
    if not snapshot["base_commit"]:
        raise RuntimeError("无法读取仓库 HEAD，不能创建并行计划。")
    dispatch = data.get("dispatch") if isinstance(data.get("dispatch"), dict) else {}
    count = max(1, int(dispatch.get("agent_count", 1)))
    hints_raw = data.get("workstream_hints") or []
    hints = []
    if isinstance(hints_raw, list):
        for item in hints_raw:
            if isinstance(item, str) and item.strip():
                hints.append(item.strip())
            elif isinstance(item, dict):
                label = item.get("name") or item.get("key") or item.get("goal")
                if isinstance(label, str) and label.strip():
                    hints.append(label.strip())
    plan_id = str(uuid4())
    ts = now_iso()
    target_branch = f"flowpilot/workflow-{run['id'][:8]}"
    role_bindings = policy.get("role_bindings", {}) if isinstance(policy.get("role_bindings"), dict) else {}
    developer_executor = role_bindings.get("developer", "offline")
    planner_tool = role_bindings.get("planner", "offline")
    if planner_tool not in {"offline", "codex", "aliyun"}:
        planner_tool = "offline"
    workstreams = []
    for index in range(count):
        name = hints[index] if index < len(hints) else f"模块 {index + 1}"
        workstreams.append({
            "key": f"ws-{index + 1}",
            "name": name,
            "goal": f"完成工作流 {index + 1}：{run['goal']}",
            "scope_files": [],
            "interface_notes": "",
            "depends_on": [],
            "mode": "parallel",
            "executor": developer_executor,
        })
    plan_data = {
        "source": "s7_workflow",
        "workflow_run_id": run["id"],
        "dispatch": copy.deepcopy(dispatch),
        "workstream_hints": hints,
    }
    approval_digest = _digest({
        "workflow_run_id": run["id"],
        "repository_id": run["repository_id"],
        "goal": run["goal"],
        "base_commit": snapshot["base_commit"],
        "workstreams": workstreams,
    })
    conn.execute(
        """
        INSERT INTO wb_parallel_plan(
            id, repository_id, title, goal, acceptance, base_commit, target_branch,
            interface_contract, serial_notes, planner_tool, status, plan_revision,
            approval_digest, approved_digest, max_rework_rounds, max_duration_sec,
            max_parallel, rework_round, integration_change_id, created, updated,
            error, data
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            plan_id, run["repository_id"], f"工作流并行计划：{run['goal'][:60]}",
            run["goal"], run["acceptance"], snapshot["base_commit"], target_branch,
            "", "", planner_tool, "planned", 1, approval_digest, "",
            int(policy.get("max_rework_rounds", 2) or 2),
            int(
                (policy.get("budget_limit") or {}).get("max_duration_sec", 1800)
                if isinstance(policy.get("budget_limit"), dict) else 1800
            ),
            max(1, min(count, int(policy.get("max_concurrency", count) or 1))),
            0, "", ts, ts, "", _canonical_json(plan_data),
        ),
    )
    for workstream in workstreams:
        conn.execute(
            """
            INSERT INTO wb_workstream(
                id, plan_id, repository_id, ws_key, name, goal, scope_files,
                interface_notes, depends_on, mode, executor, status, worktree_path,
                workspace_id, base_commit, candidate_commit, attempt, rework_count,
                included, exclude_reason, error, updated, data
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                str(uuid4()), plan_id, run["repository_id"], workstream["key"],
                workstream["name"], workstream["goal"], "[]", "", "[]", "parallel",
                workstream["executor"], "pending", "", "", snapshot["base_commit"], "",
                0, 0, 1, "", "", ts, "{}",
            ),
        )
    deliverables = {
        "kind": "cross_module_parallel",
        "parallel_plan_id": plan_id,
        "workstream_count": len(workstreams),
        "target_branch": target_branch,
        "workspace_modified": False,
    }
    return deliverables, "parallel_plan", plan_id


def _start_artifacts(conn, run: dict, root: str) -> tuple[dict, str, str]:
    policy = run["resolved_policy"]
    data = run["data"] if isinstance(run["data"], dict) else {}
    key = run["template_key"]
    if key == "small-fix":
        return _small_fix_deliverables(root, run, data, policy), "", ""
    if key == "diff-review":
        return _diff_review_deliverables(root), "", ""
    if key == "release-prep":
        deliverables = _release_prep_deliverables(root, policy)
        deliverables["auto_push"] = False
        return deliverables, "", ""
    if key == "cross-module-feature":
        if run.get("dispatch_mode") == "parallel":
            return _create_parallel_plan_bridge(conn, run, root, policy, data)
        snapshot = _repo_snapshot(root)
        return {
            "kind": "cross_module_single",
            "dispatch_mode": "single",
            "base_commit": snapshot["base_commit"],
            "workspace_modified": False,
            "note": "当前范围集中，按单执行者路径记录，不额外创建并行计划。",
        }, "", ""
    snapshot = _repo_snapshot(root)
    return {
        "kind": "custom_workflow",
        "base_commit": snapshot["base_commit"],
        "dispatch": data.get("dispatch", {}),
    }, "", ""


def _template_from_update(current: dict, patch: dict, template_key: str) -> dict:
    merged = {
        "template_key": template_key,
        "name": current["name"],
        "description": current["description"],
        "category": current["category"],
        "default_policy": copy.deepcopy(current["default_policy"]),
        "version_policy": copy.deepcopy(current["version_policy"]),
        "required_roles": copy.deepcopy(current["required_roles"]),
        "dag": copy.deepcopy(current["dag"]),
        "inputs": copy.deepcopy(current["inputs"]),
        "metadata": copy.deepcopy(current["metadata"]),
    }
    if isinstance(patch.get("default_policy"), dict):
        merged["default_policy"] = _deep_merge(merged["default_policy"], patch["default_policy"])
    if isinstance(patch.get("version_policy"), dict):
        merged["version_policy"] = _deep_merge(merged["version_policy"], patch["version_policy"])
    elif isinstance(patch.get("policy"), dict):
        merged["version_policy"] = _deep_merge(merged["version_policy"], patch["policy"])
    for field in (
        "name", "description", "category", "required_roles", "dag", "inputs", "metadata",
    ):
        if patch.get(field) is not None:
            merged[field] = copy.deepcopy(patch[field])
    return sanitize_and_validate_template(merged)


def _import_package(payload: dict) -> dict:
    nested: dict[str, Any] = {}
    for key in ("template", "package"):
        value = payload.get(key)
        if isinstance(value, dict):
            if isinstance(value.get("template"), dict):
                nested = copy.deepcopy(value["template"])
            elif isinstance(value.get("package"), dict):
                nested = copy.deepcopy(value["package"])
            else:
                nested = copy.deepcopy(value)
            break
    direct = {
        field: payload[field]
        for field in (
            "template_key", "key", "name", "description", "category",
            "default_policy", "version_policy", "policy", "required_roles",
            "dag", "inputs", "metadata",
        )
        if payload.get(field) is not None
    }
    if nested:
        return _deep_merge(nested, direct)
    return direct


def _ensure_parallel_tables(database: str) -> None:
    with sqlite3.connect(str(database)) as conn:
        exists = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='wb_parallel_plan'"
        ).fetchone() is not None
    if exists:
        return
    try:
        parallel.init_tables(str(database))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(409, f"并行计划表初始化失败：{exc}") from exc


def register(router: APIRouter, connect, database: str, wb_scheduler, token: str):
    del wb_scheduler, token
    init_tables(str(database))

    @router.get("/templates")
    def list_templates():
        with connect() as conn:
            rows = conn.execute(
                "SELECT * FROM wb_workflow_template ORDER BY builtin DESC, template_key ASC"
            ).fetchall()
            templates = [_template_summary(conn, _row_dict(conn, "wb_workflow_template", row)) for row in rows]
        return {"enabled": templates_enabled(), "templates": templates}

    @router.post("/templates")
    def create_template(req: TemplateCreateRequest):
        _require_enabled()
        payload = req.model_dump()
        cleaned = sanitize_and_validate_template(payload)
        template_key = cleaned["template_key"]
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            exists = conn.execute(
                "SELECT 1 FROM wb_workflow_template WHERE template_key=?",
                (template_key,),
            ).fetchone()
            if exists:
                raise HTTPException(409, "同名模板已存在，请通过 PUT 发布新版本。")
            _insert_template_version(conn, template_key, 1, cleaned, builtin=False)
            conn.commit()
            return _template_detail(conn, template_key)

    @router.post("/templates/import")
    def import_template(req: TemplateImportRequest):
        _require_enabled()
        payload = req.model_dump()
        cleaned = sanitize_and_validate_template(_import_package(payload))
        cleaned = sanitize_and_validate_template(cleaned)
        template_key = cleaned["template_key"]
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT id, latest_version FROM wb_workflow_template WHERE template_key=?",
                (template_key,),
            ).fetchone()
            created = existing is None
            if created:
                version = 1
                _insert_template_version(conn, template_key, version, cleaned, builtin=False)
            else:
                version = int(existing[1]) + 1
                _insert_template_version(
                    conn, template_key, version, cleaned, builtin=False,
                    template_id=existing[0],
                )
            conn.commit()
            detail = _template_detail(conn, template_key)
        return {
            "created": created,
            "template_key": template_key,
            "version": version,
            "latest_version": version,
            "template": detail,
        }

    @router.get("/templates/{template_key}")
    def get_template(template_key: str):
        with connect() as conn:
            detail = _template_detail(conn, template_key)
        return {"enabled": templates_enabled(), **detail}

    @router.put("/templates/{template_key}")
    def update_template(template_key: str, req: TemplateUpdateRequest):
        _require_enabled()
        patch = req.model_dump()
        body_key = patch.get("template_key") or patch.get("key")
        if body_key and body_key != template_key:
            raise HTTPException(400, "请求体中的 template_key 与路径不一致。")
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            main = _template_main(conn, template_key)
            latest_number = int(main["latest_version"])
            current = _template_version(conn, template_key, latest_number)
            cleaned = _template_from_update(current, patch, template_key)
            version = latest_number + 1
            _, record = _insert_template_version(
                conn, template_key, version, cleaned, builtin=bool(main["builtin"]),
                template_id=main["id"],
            )
            conn.commit()
            detail = _template_detail(conn, template_key)
        return {
            "version": version,
            "latest_version": record,
            "template": detail,
        }

    @router.get("/templates/{template_key}/export")
    def export_template(template_key: str):
        with connect() as conn:
            main = _template_main(conn, template_key)
            latest = _template_version(conn, template_key, int(main["latest_version"]))
        shared = {
            "template_key": latest["template_key"],
            "name": latest["name"],
            "description": latest["description"],
            "category": latest["category"],
            "default_policy": latest["default_policy"],
            "version_policy": latest["version_policy"],
            "required_roles": latest["required_roles"],
            "dag": latest["dag"],
            "inputs": latest["inputs"],
            "metadata": latest["metadata"],
        }
        shared = sanitize_and_validate_template(shared)
        shared = sanitize_and_validate_template(shared)
        package = {
            "format": "flowpilot-template",
            "schema_version": 1,
            **copy.deepcopy(shared),
            "template": copy.deepcopy(shared),
        }
        for forbidden in _LOCAL_TEMPLATE_FIELDS:
            package.pop(forbidden, None)
            package["template"].pop(forbidden, None)
        _sanitize_scan(package, "$export")
        return package

    @router.get("/repositories/{repo_id}/policy")
    def get_repository_policy(repo_id: str):
        with connect() as conn:
            override, project_params, updated = _load_repo_policy(conn, repo_id)
        return {
            "repository_id": repo_id,
            "policy_override": override,
            "policy": override,
            "project_params": project_params,
            "updated": updated,
        }

    @router.put("/repositories/{repo_id}/policy")
    def put_repository_policy(repo_id: str, req: RepositoryPolicyRequest):
        _require_enabled()
        payload = req.model_dump()
        patch: dict[str, Any] = {}
        for source_field in ("policy", "policy_override"):
            value = payload.get(source_field)
            if isinstance(value, dict):
                patch = _deep_merge(patch, value)
        for field in (
            "allowed_executors", "role_bindings", "max_concurrency",
            "max_rework_rounds", "allow_external", "write_scope",
            "budget_limit", "forbid_upgrade", "require_verified_model",
            "fallback_mode", "auto_push",
        ):
            if payload.get(field) is not None:
                patch[field] = copy.deepcopy(payload[field])
        provided_params = payload.get("project_params")
        params_from_patch = patch.pop("project_params", None)
        if provided_params is None and isinstance(params_from_patch, dict):
            provided_params = params_from_patch

        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            _repo_root(conn, repo_id)
            existing_override, existing_params, _ = _load_repo_policy(conn, repo_id)
            merged_override = _deep_merge(existing_override, patch)
            merged_params = (
                copy.deepcopy(provided_params)
                if isinstance(provided_params, dict)
                else existing_params
            )
            ts = now_iso()
            conn.execute(
                """
                INSERT INTO wb_repo_policy(repository_id, policy_override, project_params, updated)
                VALUES (?,?,?,?)
                ON CONFLICT(repository_id) DO UPDATE SET
                    policy_override=excluded.policy_override,
                    project_params=excluded.project_params,
                    updated=excluded.updated
                """,
                (
                    repo_id, _canonical_json(merged_override),
                    _canonical_json(merged_params), ts,
                ),
            )
            conn.commit()
        return {
            "repository_id": repo_id,
            "policy_override": merged_override,
            "policy": merged_override,
            "project_params": merged_params,
            "updated": ts,
        }

    @router.post("/workflows/preview")
    def preview_workflow(req: WorkflowPreviewRequest):
        _require_enabled()
        payload = req.model_dump()
        repository_id = payload["repository_id"]
        goal = payload["goal"]
        acceptance = payload["acceptance"]
        inputs = payload["inputs"]
        run_override = payload["run_override"]
        workstream_hints = payload["workstream_hints"]
        probe_override = payload.get("probe_override")

        with connect() as conn:
            _repo_root(conn, repository_id)
            template_key = payload["template_key"].strip() or _recommend_template(goal)
            main = _template_main(conn, template_key)
            version = _template_version(conn, template_key, int(main["latest_version"]))
            repo_override, repo_params, _ = _load_repo_policy(conn, repository_id)
            repo_override = copy.deepcopy(repo_override)
            if repo_params:
                repo_override["project_params"] = copy.deepcopy(repo_params)
            resolved = policy_resolver.resolve_policy(
                version["default_policy"],
                version["version_policy"],
                repo_override,
                run_override,
                conn,
                template_category=version["category"],
                goal=goal,
                probe_override=probe_override,
                required_roles=version["required_roles"],
            )
            effective = resolved["effective"]
            sources = resolved["sources"]
            if template_key in _READONLY_TEMPLATES:
                scope = effective.setdefault("write_scope", {})
                if isinstance(scope, dict):
                    scope["mode"] = "readonly"
                    sources.setdefault("write_scope", {})["mode"] = "template_lock"
            if template_key == "release-prep":
                effective["auto_push"] = False
                sources["auto_push"] = "template_lock"
            dispatch = policy_resolver.decide_dispatch(
                template_key, goal, effective, workstream_hints,
            )
            approval_digest = _approval_digest(
                repository_id=repository_id,
                template_key=template_key,
                template_version=int(version["version"]),
                template_digest=version["digest"],
                goal=goal,
                acceptance=acceptance,
                inputs=inputs,
                resolved_policy=effective,
                dag=version["dag"],
                dispatch=dispatch,
            )
            blocked = bool(resolved["constraints_check"].get("blocked"))
            status = "paused_policy" if blocked else "draft"
            run_id = str(uuid4())
            ts = now_iso()
            data = {
                "constraints_check": resolved["constraints_check"],
                "tool_probes": resolved["tool_probes"],
                "sources": sources,
                "transparency_notes": resolved.get("transparency_notes", []),
                "dispatch": dispatch,
                "required_roles": version["required_roles"],
                "template_category": version["category"],
                "workstream_hints": copy.deepcopy(workstream_hints),
                "deliverables": {},
            }
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT INTO wb_workflow_run(
                    id, repository_id, template_key, template_version, template_digest,
                    goal, acceptance, status, approval_digest, resolved_policy_json,
                    inputs, dag, linked_kind, linked_id, data, created, updated
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    run_id, repository_id, template_key, int(version["version"]),
                    version["digest"], goal, acceptance, status, approval_digest,
                    _canonical_json(effective), _canonical_json(inputs),
                    _canonical_json(version["dag"]), "", "", _canonical_json(data),
                    ts, ts,
                ),
            )
            if blocked:
                violations = resolved["constraints_check"].get("violations", [])
                _record_event(
                    conn, run_id, "policy_blocked",
                    status="paused_policy",
                    summary="策略硬约束未通过，运行已暂停等待人工处理。",
                    detail="；".join(item.get("message", "") for item in violations),
                    data={"constraints_check": resolved["constraints_check"]},
                )
            else:
                _record_event(
                    conn, run_id, "preview_created",
                    status="draft",
                    summary="已冻结模板版本、策略、输入与审批摘要。",
                    detail=f"template_version={version['version']}; dispatch={dispatch['dispatch_mode']}",
                    data={"template_version": int(version["version"]), "dispatch": dispatch},
                )
            conn.commit()
            detail = _workflow_detail(conn, run_id)
        return {
            **detail,
            "dispatch": dispatch,
            "constraints_check": resolved["constraints_check"],
        }

    @router.post("/workflows/{run_id}/start")
    def start_workflow(run_id: str, req: WorkflowStartRequest):
        _require_enabled()
        payload = req.model_dump()
        if not payload["confirmed"]:
            raise HTTPException(400, "必须明确确认后才能启动工作流。")
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM wb_workflow_run WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "工作流运行不存在。")
            run = _run_record(conn, row)
            if run["status"] == "paused_policy" or run.get("constraints_check", {}).get("blocked"):
                raise HTTPException(409, "策略硬约束未通过，已暂停，不能启动或静默切换执行器。")
            if run["status"] != "draft":
                raise HTTPException(409, f"当前状态 {run['status']} 不允许启动。")
            if not payload["approval_digest"] or payload["approval_digest"] != run["approval_digest"]:
                raise HTTPException(409, "审批摘要不匹配，请重新预览并确认。")
            policy = run["resolved_policy"]
            probes = run.get("tool_probes") if isinstance(run.get("tool_probes"), dict) else {}
            role_bindings = policy.get("role_bindings") if isinstance(policy.get("role_bindings"), dict) else {}
            roles = list(run.get("data", {}).get("required_roles") or [])
            if not roles:
                roles = list(dict.fromkeys(
                    node.get("role") for node in run["dag"].get("nodes", [])
                    if isinstance(node, dict) and node.get("role")
                ))
            used_external = []
            for role in roles:
                executor = role_bindings.get(role)
                if not isinstance(executor, str) or not executor:
                    continue
                probe = probes.get(executor, {}) if isinstance(probes, dict) else {}
                if (isinstance(probe, dict) and probe.get("external")) or executor in _EXTERNAL_EXECUTORS:
                    used_external.append(executor)
            if used_external and not policy.get("allow_external", False):
                raise HTTPException(
                    409,
                    f"生效执行器包含外部工具（{'、'.join(sorted(set(used_external)))}），"
                    "但冻结策略 allow_external=False，禁止启动。",
                )
            ts = now_iso()
            data = run["data"] if isinstance(run["data"], dict) else {}
            data["started_at"] = ts
            conn.execute(
                "UPDATE wb_workflow_run SET status='running', data=?, updated=? WHERE id=?",
                (_canonical_json(data), ts, run_id),
            )
            _record_event(
                conn, run_id, "run_started",
                actor="user",
                status="running",
                summary="已确认冻结策略，工作流开始执行。",
                detail=f"template_version={run['template_version']}; dispatch={run.get('dispatch_mode', '')}",
                data={
                    "template_version": run["template_version"],
                    "approval_digest": run["approval_digest"],
                },
            )
            conn.commit()

        if run["template_key"] == "cross-module-feature" and run.get("dispatch_mode") == "parallel":
            _ensure_parallel_tables(str(database))

        try:
            with connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM wb_workflow_run WHERE id=?", (run_id,)).fetchone()
                run = _run_record(conn, row)
                root = _repo_root(conn, run["repository_id"])
                deliverables, linked_kind, linked_id = _start_artifacts(conn, run, root)
                policy = run["resolved_policy"]
                bindings = policy.get("role_bindings", {}) if isinstance(policy.get("role_bindings"), dict) else {}
                node_keys: set[str] = set()
                for node in run["dag"].get("nodes", []):
                    if isinstance(node, dict) and isinstance(node.get("key"), str):
                        node_keys.add(node["key"])
                try:
                    order = _topological_order(run["dag"])
                except ValueError:
                    order = [node.get("key", "") for node in run["dag"].get("nodes", [])]
                node_by_key = {
                    node.get("key"): node for node in run["dag"].get("nodes", [])
                    if isinstance(node, dict)
                }
                for node_key in order:
                    if not node_key or node_key not in node_keys:
                        continue
                    node = node_by_key.get(node_key, {})
                    role = node.get("role", "")
                    executor = bindings.get(role, "system") if role else "system"
                    _record_event(
                        conn, run_id, "node_started", node_key=node_key,
                        actor=executor, status="running",
                        summary=f"节点 {node_key} 开始执行。",
                        detail=f"role={role or 'none'}; executor={executor}",
                        data={"role": role, "executor": executor},
                    )
                    _record_event(
                        conn, run_id, "node_completed", node_key=node_key,
                        actor=executor, status="completed",
                        summary=f"节点 {node_key} 已完成。",
                        detail=(
                            f"linked_kind={linked_kind}; linked_id={linked_id}"
                            if linked_id else "节点执行状态与只读产物已记录。"
                        ),
                        data={
                            "role": role,
                            "executor": executor,
                            "linked_kind": linked_kind,
                            "linked_id": linked_id,
                        },
                    )
                data = run["data"] if isinstance(run["data"], dict) else {}
                data["deliverables"] = deliverables
                data["completed_at"] = now_iso()
                ts = now_iso()
                conn.execute(
                    """
                    UPDATE wb_workflow_run
                    SET status='completed', linked_kind=?, linked_id=?, data=?, updated=?
                    WHERE id=?
                    """,
                    (linked_kind, linked_id, _canonical_json(data), ts, run_id),
                )
                _record_event(
                    conn, run_id, "run_completed",
                    actor="system", status="completed",
                    summary="工作流已完成并生成对应产物记录。",
                    detail=f"linked_kind={linked_kind}; linked_id={linked_id}",
                    data={
                        "linked_kind": linked_kind,
                        "linked_id": linked_id,
                        "deliverable_kind": deliverables.get("kind", ""),
                    },
                )
                conn.commit()
        except Exception as exc:  # noqa: BLE001 - surface failure as persisted run state
            with connect() as conn:
                row = conn.execute("SELECT * FROM wb_workflow_run WHERE id=?", (run_id,)).fetchone()
                if row is not None:
                    run = _run_record(conn, row)
                    data = run["data"] if isinstance(run["data"], dict) else {}
                    data["error"] = str(exc)
                    ts = now_iso()
                    conn.execute(
                        "UPDATE wb_workflow_run SET status='failed', data=?, updated=? WHERE id=?",
                        (_canonical_json(data), ts, run_id),
                    )
                    _record_event(
                        conn, run_id, "run_failed",
                        actor="system", status="failed",
                        summary="工作流执行失败，未自动重试或切换执行器。",
                        detail=str(exc),
                        data={"error": str(exc)},
                    )
                    conn.commit()

        with connect() as conn:
            return _workflow_detail(conn, run_id)

    @router.post("/workflows/{run_id}/retry")
    def retry_workflow(run_id: str, req: WorkflowRetryRequest | None = None):
        _require_enabled()
        if req is not None:
            req.model_dump()
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            original_row = conn.execute(
                "SELECT * FROM wb_workflow_run WHERE id=?",
                (run_id,),
            ).fetchone()
            if original_row is None:
                raise HTTPException(404, "工作流运行不存在。")
            original = dict(original_row) if isinstance(original_row, sqlite3.Row) else _row_dict(
                conn, "wb_workflow_run", original_row
            )
            original_data = _json_loads(original["data"], {})
            new_id = str(uuid4())
            ts = now_iso()
            new_data = copy.deepcopy(original_data)
            new_data["retried_from"] = run_id
            new_data["reused_frozen_policy"] = True
            new_data["frozen_template_version"] = int(original["template_version"])
            new_data["deliverables"] = {}
            constraints = new_data.get("constraints_check")
            blocked = isinstance(constraints, dict) and bool(constraints.get("blocked"))
            status = "paused_policy" if original["status"] == "paused_policy" or blocked else "draft"
            conn.execute(
                """
                INSERT INTO wb_workflow_run(
                    id, repository_id, template_key, template_version, template_digest,
                    goal, acceptance, status, approval_digest, resolved_policy_json,
                    inputs, dag, linked_kind, linked_id, data, created, updated
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    new_id, original["repository_id"], original["template_key"],
                    int(original["template_version"]), original["template_digest"],
                    original["goal"], original["acceptance"], status,
                    original["approval_digest"], original["resolved_policy_json"],
                    original["inputs"], original["dag"], "", "",
                    _canonical_json(new_data), ts, ts,
                ),
            )
            event_data = {
                "reused_frozen_policy": True,
                "template_version": int(original["template_version"]),
                "retried_from": run_id,
                "resolved_policy_preserved": True,
            }
            _record_event(
                conn, new_id, "retry_created",
                actor="user", status=status,
                summary="已按原运行冻结策略创建重试。",
                detail=(
                    f"reused_frozen_policy=True; template_version={int(original['template_version'])}; "
                    f"retried_from={run_id}"
                ),
                data=event_data,
            )
            if status == "paused_policy":
                _record_event(
                    conn, new_id, "policy_blocked",
                    status="paused_policy",
                    summary="冻结策略仍触发硬约束，重试保持暂停。",
                    detail="重试严格复用原 resolved_policy_json，不套用模板新版本权限。",
                    data=event_data,
                )
            conn.commit()
            detail = _workflow_detail(conn, new_id)
        return detail

    @router.get("/workflows")
    def list_workflows(repository_id: str = ""):
        with connect() as conn:
            if repository_id:
                rows = conn.execute(
                    "SELECT * FROM wb_workflow_run WHERE repository_id=? ORDER BY created DESC",
                    (repository_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM wb_workflow_run ORDER BY created DESC"
                ).fetchall()
            workflows = [_run_record(conn, row) for row in rows]
        return {"enabled": templates_enabled(), "workflows": workflows}

    @router.get("/workflows/{run_id}")
    def get_workflow(run_id: str):
        with connect() as conn:
            detail = _workflow_detail(conn, run_id)
        return detail
