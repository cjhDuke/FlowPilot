"""Requirement-bound main-agent sessions with selectable API and CLI executors."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import re
import sqlite3
import time
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

import cli_agents
import key_store
import providers
import repositories
import scheduler as scheduler_module


SCHEMA = """
CREATE TABLE IF NOT EXISTS wb_main_agent(
    id TEXT PRIMARY KEY,
    requirement_id TEXT NOT NULL UNIQUE,
    requirement_title TEXT NOT NULL,
    repository_id TEXT NOT NULL DEFAULT '',
    repo_root TEXT NOT NULL,
    branch TEXT NOT NULL,
    worktree_path TEXT NOT NULL UNIQUE,
    base_commit TEXT NOT NULL,
    executor_kind TEXT NOT NULL DEFAULT '',
    executor_id TEXT NOT NULL DEFAULT '',
    executor_name TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    execution_mode TEXT NOT NULL DEFAULT 'code',
    status TEXT NOT NULL DEFAULT 'needs_selection',
    context_json TEXT NOT NULL,
    last_error TEXT NOT NULL DEFAULT '',
    queue_id TEXT NOT NULL DEFAULT '',
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_main_agent_status ON wb_main_agent(status, updated);

CREATE TABLE IF NOT EXISTS wb_main_agent_message(
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    metadata TEXT NOT NULL DEFAULT '{}',
    created TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_main_agent_message_agent
    ON wb_main_agent_message(agent_id, created);

CREATE TABLE IF NOT EXISTS wb_main_agent_rule(
    kind TEXT NOT NULL,
    executor_id TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT '',
    billing TEXT NOT NULL DEFAULT '',
    strengths TEXT NOT NULL DEFAULT '',
    limitations TEXT NOT NULL DEFAULT '',
    aesthetic INTEGER,
    cost INTEGER,
    intelligence INTEGER,
    responsibilities TEXT NOT NULL DEFAULT '[]',
    main_mode TEXT NOT NULL DEFAULT 'code',
    updated TEXT NOT NULL,
    PRIMARY KEY(kind, executor_id)
);

CREATE TABLE IF NOT EXISTS wb_main_agent_settings(
    id INTEGER PRIMARY KEY CHECK(id=1),
    delegation_rules TEXT NOT NULL,
    updated TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS wb_main_agent_route(
    task_type TEXT PRIMARY KEY,
    permission TEXT NOT NULL,
    preferred_kind TEXT NOT NULL DEFAULT '',
    preferred_id TEXT NOT NULL DEFAULT '',
    fallbacks TEXT NOT NULL DEFAULT '[]',
    hard_conditions TEXT NOT NULL DEFAULT '{}',
    expected_output TEXT NOT NULL,
    updated TEXT NOT NULL
);
"""

ROLE_LABELS = {
    "planning": "需求分析与方案规划",
    "research": "代码调研与资料检索",
    "backend": "后端实现",
    "frontend": "前端实现",
    "coding": "编码实现",
    "testing": "测试与验证",
    "review": "独立审查",
    "bugfix": "问题修复",
}

SYSTEM_RULES = """你是绑定到 FlowPilot 需求的“主 Agent”。你负责理解需求、安排任务、汇总结果并明确下一步。

工作规则：
1. 需求、分支、Worktree 和验收信息已经打包在上下文中；只把该 Worktree 当作本项目工作目录。
2. 用户没有明确要求时，不要 commit、push、merge、rebase、reset 或删除文件。
3. 不得声称执行了当前执行器实际无法执行的操作。模型 API 没有终端工具；CLI Harness 才能在当前工作目录读取、修改和运行命令。
4. 执行器选择只能采用下方“本次路由”的确定结果，不得根据职责文字或评分自行换人；路由为空时明确报告没有符合规则的执行器。
5. 每次回复开头先用简短格式复述“任务类型、工作方式、选用执行器、选择原因、备用执行器、允许范围”，再继续回答。
6. 当前版本尚未启用 delegate_task。不得声称已经调用路由中的子执行器；只能把路由作为计划，并诚实说明本次仍由当前会话执行器处理。
7. 涉及产品取舍、破坏性操作或超出当前需求范围时，先向用户提出明确问题，不要自行扩大范围。"""

DEFAULT_DELEGATION_RULES = """1. 只读任务使用只读模式；需要修改文件的任务使用可写模式，并在任务说明中限定允许修改的文件。
2. 代码审查优先选择与实现执行器不同来源的模型；几个审查报告冲突时先核实证据。
3. 用户可见页面优先选择审美评分不低于 7 的执行器；没有评分时说明判断依据。
4. 低风险整理优先使用成本更低的执行器；高风险实现和架构判断优先使用智力评分更高的执行器。
5. 某个执行器失败或产物不符合验收条件时，换用更合适的执行器重做，不重复调用同一失败命令。"""

DELEGATION_MODULE_SPECS = (
    {
        "id": "workspace_scope",
        "title": "工作区与权限",
        "description": "只读任务使用只读模式；可写任务限定允许修改的文件范围。",
    },
    {
        "id": "cross_review",
        "title": "交叉审查",
        "description": "代码审查优先换模型来源；审查结论冲突时先核实证据。",
    },
    {
        "id": "visual_threshold",
        "title": "界面审美门槛",
        "description": "用户可见页面优先选择达到审美分数的执行器。",
    },
    {
        "id": "cost_difficulty",
        "title": "成本与难度",
        "description": "低风险任务优先考虑成本，高风险任务优先考虑智力。",
    },
    {
        "id": "failure_retry",
        "title": "失败后换人",
        "description": "失败或验收不通过时换更合适的执行器，不重复同一失败路径。",
    },
)

DELEGATION_MODULE_IDS = {item["id"] for item in DELEGATION_MODULE_SPECS}

TASK_ROUTE_SPECS = (
    {
        "task_type": "requirement_planning",
        "title": "需求规划与拆解",
        "description": "理解需求、约束和验收条件，形成可以执行和检查的步骤。",
        "permission": "readonly",
        "hard_conditions": {
            "worktree_access": False,
            "source_differs": False,
            "min_aesthetic": None,
        },
        "scope_hint": "只读，不直接修改文件。",
        "expected_output": "方案与任务拆分",
    },
    {
        "task_type": "code_research",
        "title": "代码调研",
        "description": "读取仓库与当前变更，定位相关文件并给出可核对的证据。",
        "permission": "readonly",
        "hard_conditions": {
            "worktree_access": True,
            "source_differs": False,
            "min_aesthetic": None,
        },
        "scope_hint": "只读读取当前 Worktree，不修改文件。",
        "expected_output": "文件与证据",
    },
    {
        "task_type": "implementation_general",
        "title": "后端 / 通用实现",
        "description": "在限定范围内实现功能、修复问题并给出验证结果。",
        "permission": "code",
        "hard_conditions": {
            "worktree_access": True,
            "source_differs": False,
            "min_aesthetic": None,
        },
        "scope_hint": "仅修改任务说明中明确列出的文件；不得扩大到其他目录。",
        "expected_output": "代码与测试结果",
    },
    {
        "task_type": "frontend_visual",
        "title": "前端 / 视觉实现",
        "description": "实现用户可见界面，并同时检查布局、交互与视觉效果。",
        "permission": "code",
        "hard_conditions": {
            "worktree_access": True,
            "source_differs": False,
            "min_aesthetic": 7,
        },
        "scope_hint": "仅修改任务明确授权的用户可见页面文件；不得扩大到未授权目录。",
        "expected_output": "页面与验证结果",
    },
    {
        "task_type": "independent_review",
        "title": "独立审查",
        "description": "从独立来源检查实现、风险和遗漏，不沿用实现者的结论。",
        "permission": "readonly",
        "hard_conditions": {
            "worktree_access": False,
            "source_differs": True,
            "min_aesthetic": None,
        },
        "scope_hint": "只读审查，不修改实现；不得沿用实现者结论。",
        "expected_output": "问题清单",
    },
    {
        "task_type": "testing_acceptance",
        "title": "测试与验收",
        "description": "只执行任务允许的命令，记录结果、失败原因与复现步骤。",
        "permission": "any",
        "hard_conditions": {
            "worktree_access": True,
            "source_differs": False,
            "min_aesthetic": None,
        },
        "scope_hint": "只执行任务明确允许的命令；记录命令、结果与失败原因。",
        "expected_output": "命令、结果与失败原因",
    },
)

TASK_ROUTE_TYPES = {item["task_type"] for item in TASK_ROUTE_SPECS}

PROJECT_WORKSPACE_TOOL = {
    "id": "project_workspace",
    "name": "项目文件夹工具",
    "status": "not_implemented",
    "status_label": "待实现",
    "summary": (
        "让模型 API、CLI 主 Agent 和后续子 Agent 都通过同一套受控工具访问"
        "当前会话绑定的项目文件夹。"
    ),
    "why": (
        "模型 API 只负责推理，本身不持有文件读写或命令执行能力。"
        "它不是被禁止访问项目，而是必须由 FlowPilot 提供工具后才能访问。"
    ),
    "current_access": [
        {
            "kind": "api",
            "label": "模型 API",
            "ready": False,
            "status": "待接入项目文件夹工具",
            "detail": "当前只接收文本上下文，不能直接 list/read/write 或执行命令。",
        },
        {
            "kind": "cli",
            "label": "CLI Harness",
            "ready": True,
            "status": "当前使用 CLI 原生目录访问",
            "detail": "CLI 在绑定 Worktree 中运行；后续仍需统一目录边界、权限和审计。",
        },
    ],
    "operations": [
        "列出项目文件",
        "读取文件与搜索",
        "查看变更与 Diff",
        "受控写入或补丁",
        "执行允许的命令",
    ],
    "requirements": [
        {
            "id": "workspace_binding",
            "title": "会话工作区绑定",
            "detail": "每次主 Agent 或子任务调用都携带同一个会话 ID、项目根目录、分支和 Worktree 句柄，不能由模型自行更换目录。",
        },
        {
            "id": "path_sandbox",
            "title": "目录边界",
            "detail": "对真实路径做规范化和符号链接检查，拒绝访问绑定目录及其允许子目录之外的任何文件。",
        },
        {
            "id": "permission_modes",
            "title": "只读 / 可写权限",
            "detail": "只读任务只能调用读取和搜索；可写任务还必须携带明确允许修改的路径范围。",
        },
        {
            "id": "command_policy",
            "title": "命令执行策略",
            "detail": "命令必须在绑定目录运行，并具备超时、输出截断、环境变量清理、允许清单或用户确认。",
        },
        {
            "id": "identity_audit",
            "title": "调用身份与审计",
            "detail": "记录调用者是主 Agent 还是哪个子 Agent、任务路由、权限、实际操作路径和结果，便于追责与回放。",
        },
        {
            "id": "provider_bridge",
            "title": "API 与 CLI 接入桥",
            "detail": "API 通过工具调用循环接入；CLI 需要注入同一工作区上下文和边界策略，不能各自另找目录。",
        },
    ],
}


class ExecutorChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(pattern="^(api|cli)$")
    executor_id: str = Field(min_length=1, max_length=160)
    model: str = Field(default="", max_length=200)


class TaskExecutorRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(pattern="^(api|cli)$")
    executor_id: str = Field(min_length=1, max_length=160)


class MessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=12000)
    task_type: str = Field(default="implementation_general", max_length=60)
    executor_override: TaskExecutorRef | None = None


class TaskRouteConditions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    worktree_access: bool = False
    source_differs: bool = False
    min_aesthetic: int | None = Field(default=None, ge=1, le=10)


class TaskRouteUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    permission: str = Field(pattern="^(readonly|code|any)$")
    preferred: TaskExecutorRef | None = None
    fallbacks: list[TaskExecutorRef] = Field(default_factory=list, max_length=5)
    hard_conditions: TaskRouteConditions = Field(default_factory=TaskRouteConditions)
    expected_output: str = Field(min_length=1, max_length=120)


class DelegationModuleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=60)
    enabled: bool = True
    min_score: int | None = Field(default=None, ge=1, le=10)
    text: str = Field(default="", max_length=8000)


class DelegationSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    delegation_rules: str | None = Field(default=None, max_length=8000)
    modules: list[DelegationModuleInput] | None = Field(default=None, max_length=20)


class ExecutorRuleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    source: str = Field(default="", max_length=60)
    billing: str = Field(default="", max_length=30)
    strengths: str = Field(default="", max_length=500)
    limitations: str = Field(default="", max_length=500)
    aesthetic: int | None = Field(default=None, ge=1, le=10)
    cost: int | None = Field(default=None, ge=1, le=10)
    intelligence: int | None = Field(default=None, ge=1, le=10)
    responsibilities: list[str] = Field(default_factory=list, max_length=8)
    main_mode: str = Field(default="code", pattern="^(readonly|code)$")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init_tables(conn) -> None:
    conn.executescript(SCHEMA)
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(wb_main_agent)").fetchall()}
    if "execution_mode" not in columns:
        conn.execute(
            "ALTER TABLE wb_main_agent ADD COLUMN execution_mode TEXT NOT NULL DEFAULT 'code'"
        )
    rule_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(wb_main_agent_rule)").fetchall()
    }
    if "source" not in rule_columns:
        conn.execute(
            "ALTER TABLE wb_main_agent_rule ADD COLUMN source TEXT NOT NULL DEFAULT ''"
        )
    conn.execute(
        "INSERT OR IGNORE INTO wb_main_agent_settings(id,delegation_rules,updated) VALUES(1,?,?)",
        (DEFAULT_DELEGATION_RULES, now()),
    )
    for spec in TASK_ROUTE_SPECS:
        conn.execute(
            """
            INSERT OR IGNORE INTO wb_main_agent_route(
                task_type,permission,preferred_kind,preferred_id,fallbacks,
                hard_conditions,expected_output,updated
            ) VALUES(?,?,'','','[]',?,?,?)
            """,
            (
                spec["task_type"],
                spec["permission"],
                json.dumps(spec["hard_conditions"], ensure_ascii=False),
                spec["expected_output"],
                now(),
            ),
        )
    conn.commit()


def _redact(text: str) -> str:
    value = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1[已隐藏]", text)
    value = re.sub(r"(?i)(api[_-]?key|token|secret|password)\s*[=:]\s*[^\s,;]+", r"\1=[已隐藏]", value)
    return value[:1000]


def _profile_settings(conn) -> list[dict]:
    try:
        row = conn.execute("SELECT profiles FROM model_settings WHERE id=1").fetchone()
        if not row:
            return []
        data = json.loads(row[0])
        profiles = data.get("profiles") if isinstance(data, dict) else []
        return [item for item in profiles if isinstance(item, dict)]
    except (sqlite3.Error, TypeError, json.JSONDecodeError):
        return []


def _rule_map(conn) -> dict[tuple[str, str], dict]:
    try:
        rows = conn.execute("SELECT * FROM wb_main_agent_rule").fetchall()
    except sqlite3.Error:
        return {}
    result = {}
    for row in rows:
        item = dict(row)
        try:
            item["responsibilities"] = json.loads(item.get("responsibilities") or "[]")
        except (TypeError, json.JSONDecodeError):
            item["responsibilities"] = []
        item["enabled"] = bool(item["enabled"])
        result[(item["kind"], item["executor_id"])] = item
    return result


def _infer_executor_source(*values: object) -> str:
    text = " ".join(str(value or "") for value in values).lower()
    matches = (
        ("DeepSeek", ("deepseek",)),
        ("Anthropic", ("anthropic", "claude")),
        ("Google", ("google", "gemini")),
        ("Alibaba", ("alibaba", "dashscope", "qwen")),
        ("GitHub", ("github", "copilot")),
        ("OpenAI", ("openai", "chatgpt", "codex", "gpt")),
    )
    for label, needles in matches:
        if any(needle in text for needle in needles):
            return label
    return "未标注"


def _rule_fields(
    rule: dict | None,
    *,
    default_billing: str,
    default_mode: str = "code",
    default_source: str = "未标注",
) -> dict:
    added = rule is not None
    rule = rule or {}
    return {
        "added": added,
        "enabled": rule.get("enabled", True),
        "source": rule.get("source") or default_source,
        "billing": rule.get("billing") or default_billing,
        "strengths": rule.get("strengths") or "",
        "limitations": rule.get("limitations") or "",
        "aesthetic": rule.get("aesthetic"),
        "cost": rule.get("cost"),
        "intelligence": rule.get("intelligence"),
        "main_mode": rule.get("main_mode") or default_mode,
    }


def _default_delegation_modules() -> list[dict]:
    return [
        {
            "id": spec["id"],
            "enabled": True,
            **({"min_score": 7} if spec["id"] == "visual_threshold" else {}),
        }
        for spec in DELEGATION_MODULE_SPECS
    ]


def _normalize_delegation_modules(
    modules: list | None,
    *,
    legacy_text: str = "",
) -> list[dict]:
    incoming = {}
    for item in modules or []:
        if isinstance(item, dict) and item.get("id"):
            incoming[str(item["id"])] = item
    normalized = []
    for spec in DELEGATION_MODULE_SPECS:
        current = incoming.get(spec["id"], {})
        value = {
            "id": spec["id"],
            "enabled": bool(current.get("enabled", True)),
        }
        if spec["id"] == "visual_threshold":
            raw_score = current.get("min_score", 7)
            try:
                value["min_score"] = max(1, min(10, int(raw_score)))
            except (TypeError, ValueError):
                value["min_score"] = 7
        normalized.append(value)
    legacy = incoming.get("legacy_note")
    text = (
        str(legacy.get("text") or "").strip()
        if isinstance(legacy, dict)
        else legacy_text.strip()
    )
    if text:
        normalized.append({
            "id": "legacy_note",
            "enabled": bool(legacy.get("enabled", True)) if isinstance(legacy, dict) else True,
            "text": text,
        })
    return normalized


def _load_delegation_modules(raw: str) -> list[dict]:
    value = str(raw or "").strip()
    if not value or value == DEFAULT_DELEGATION_RULES.strip():
        return _default_delegation_modules()
    try:
        stored = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return [{"id": "legacy_note", "enabled": True, "text": value}]
    if isinstance(stored, dict) and isinstance(stored.get("modules"), list):
        return _normalize_delegation_modules(stored["modules"])
    if isinstance(stored, list):
        return _normalize_delegation_modules(stored)
    return [{"id": "legacy_note", "enabled": True, "text": value}]


def _delegation_module_views(modules: list[dict]) -> list[dict]:
    specs = {item["id"]: item for item in DELEGATION_MODULE_SPECS}
    result = []
    for module in modules:
        if module["id"] == "legacy_note":
            text = str(module.get("text") or "").strip()
            result.append({
                "id": "legacy_note",
                "title": "旧版补充规则",
                "description": text[:140] + ("…" if len(text) > 140 else ""),
                "enabled": bool(module.get("enabled", True)),
                "kind": "legacy",
                "text": text,
            })
            continue
        spec = specs.get(module["id"])
        if not spec:
            continue
        view = {
            "id": spec["id"],
            "title": spec["title"],
            "description": spec["description"],
            "enabled": bool(module.get("enabled", True)),
            "kind": "configurable" if spec["id"] == "visual_threshold" else "toggle",
        }
        if spec["id"] == "visual_threshold":
            view["min_score"] = int(module.get("min_score") or 7)
        result.append(view)
    return result


def _compose_delegation_rules(modules: list[dict]) -> str:
    values = {item["id"]: item for item in modules}
    text = []
    workspace = values.get("workspace_scope")
    if workspace and workspace.get("enabled", True):
        text.append(
            "只读任务使用只读模式；需要修改文件的任务使用可写模式，"
            "并在任务说明中限定允许修改的文件。"
        )
    review = values.get("cross_review")
    if review and review.get("enabled", True):
        text.append("代码审查优先选择与实现执行器不同来源的模型；几个审查报告冲突时先核实证据。")
    visual = values.get("visual_threshold")
    if visual and visual.get("enabled", True):
        text.append(
            f"用户可见页面优先选择审美评分不低于 {visual.get('min_score') or 7} 的执行器；"
            "没有评分时说明判断依据。"
        )
    cost = values.get("cost_difficulty")
    if cost and cost.get("enabled", True):
        text.append(
            "低风险整理优先使用成本更低的执行器；"
            "高风险实现和架构判断优先使用智力评分更高的执行器。"
        )
    retry = values.get("failure_retry")
    if retry and retry.get("enabled", True):
        text.append(
            "某个执行器失败或产物不符合验收条件时，换用更合适的执行器重做，"
            "不重复调用同一失败命令。"
        )
    legacy = values.get("legacy_note")
    if legacy and legacy.get("enabled", True) and str(legacy.get("text") or "").strip():
        text.append(str(legacy["text"]).strip())
    return "\n".join(f"{index}. {item}" for index, item in enumerate(text, 1))


def _encoded_delegation_modules(modules: list[dict]) -> str:
    return json.dumps({"version": 2, "modules": modules}, ensure_ascii=False)


def _delegation_settings(conn) -> dict:
    try:
        row = conn.execute(
            "SELECT delegation_rules, updated FROM wb_main_agent_settings WHERE id=1"
        ).fetchone()
        if row:
            modules = _load_delegation_modules(row["delegation_rules"])
            return {
                "delegation_rules": _compose_delegation_rules(modules),
                "modules": _delegation_module_views(modules),
                "updated": row["updated"],
            }
    except sqlite3.Error:
        pass
    modules = _default_delegation_modules()
    return {
        "delegation_rules": _compose_delegation_rules(modules),
        "modules": _delegation_module_views(modules),
        "updated": "",
    }


def _format_invocation(name: str, args: list | None) -> str:
    rendered = []
    for raw in args or []:
        value = str(raw).replace("{prompt}", "<任务说明>").replace("{cwd}", "<Worktree>")
        value = value.replace("{model}", "<模型>")
        rendered.append(value)
    return " ".join([name, *rendered]).strip()


def _api_executors(conn, rules: dict | None = None) -> list[dict]:
    rules = _rule_map(conn) if rules is None else rules
    try:
        saved_keys = key_store.list_keys(conn)
    except Exception:
        saved_keys = {}
    results = []
    for profile in _profile_settings(conn):
        profile_id = str(profile.get("id") or "")
        if not profile_id:
            continue
        models = []
        for model in profile.get("models") or []:
            value = str(model).strip()
            if value and value not in models:
                models.append(value)
        preferred = str(profile.get("model") or "").strip()
        if preferred and preferred not in models:
            models.insert(0, preferred)
        ready = profile_id in saved_keys
        rule = rules.get(("api", profile_id))
        source = _infer_executor_source(
            profile.get("name"), profile.get("base_url"), profile.get("id"),
        )
        rule_fields = _rule_fields(
            rule,
            default_billing="api",
            default_mode="readonly",
            default_source=source,
        )
        responsibilities = (
            rule.get("responsibilities")
            if rule and rule.get("responsibilities")
            else [
                "需求澄清、方案规划与任务拆解",
                "代码与变更的文本审查",
                "决策比较与下一步指令",
            ]
        )
        enabled = rule_fields["enabled"]
        results.append({
            "kind": "api",
            "id": profile_id,
            "name": str(profile.get("name") or profile_id),
            "protocol": str(profile.get("protocol") or ""),
            "models": models,
            "selected_model": preferred,
            "available": bool(ready and models and enabled),
            "reason": (
                "已在主 Agent 规则页停用"
                if not enabled
                else ("尚未保存 API Key" if not ready else "尚未选择模型")
                if not (ready and models)
                else ""
            ),
            "responsibilities": responsibilities,
            "worktree_access": False,
            "workspace_access": {
                "ready": False,
                "mode": "tool_required",
                "tool_id": "project_workspace",
                "label": "待接入项目文件夹工具",
                "reason": "模型 API 本身不能访问项目；统一项目文件夹工具尚未实现。",
            },
            "route_permissions": ["readonly"],
            "capabilities": ["模型 API 推理", "不直接读取或修改工作区", "不能自行执行终端命令"],
            "invocation": {
                "readonly": f"{str(profile.get('protocol') or '').upper()} API · 仅返回文本，不访问工作区",
                "write": "模型 API 不直接写文件；可输出任务说明交给 CLI Harness 执行",
            },
            **rule_fields,
        })
    results.sort(key=lambda item: (not item["available"], item["name"].casefold()))
    return results


def _cli_executors(conn, rules: dict | None = None) -> list[dict]:
    rules = _rule_map(conn) if rules is None else rules
    results = []
    for agent in cli_agents.list_agents(conn, probe_versions=False):
        if agent.get("id") in {"offline", "aliyun"}:
            continue
        profile = agent.get("profile") or {}
        roster_enabled = bool(profile.get("enabled", True))
        installed = bool(agent.get("installed"))
        default_roles = [
            ROLE_LABELS.get(str(role), str(role))
            for role in profile.get("preferred_roles") or []
            if str(role).strip()
        ]
        if not default_roles:
            strengths = profile.get("strengths") or {}
            ordered = sorted(strengths, key=lambda key: int(strengths.get(key) or 0), reverse=True)
            default_roles = [ROLE_LABELS.get(str(role), str(role)) for role in ordered[:3]]
        rule = rules.get(("cli", str(agent.get("id") or "")))
        source = _infer_executor_source(
            agent.get("name"), agent.get("description"), agent.get("id"), agent.get("binary"),
        )
        rule_fields = _rule_fields(
            rule,
            default_billing="unknown",
            default_mode="code",
            default_source=source,
        )
        enabled = rule_fields["enabled"] and roster_enabled
        roles = rule.get("responsibilities") if rule and rule.get("responsibilities") else default_roles
        binary_name = str(agent.get("binary") or agent.get("id") or "")
        results.append({
            "kind": "cli",
            "id": str(agent.get("id") or ""),
            "name": str(agent.get("name") or agent.get("id") or ""),
            "description": str(agent.get("description") or ""),
            "version": str(agent.get("version") or ""),
            "models": [profile.get("model_override")] if profile.get("model_override") else [],
            "selected_model": str(profile.get("model_override") or ""),
            "available": bool(installed and enabled),
            "reason": (
                "已在主 Agent 规则页停用"
                if not rule_fields["enabled"]
                else "已在团队配置中禁用"
                if not roster_enabled
                else "未安装该 CLI"
                if not installed
                else ""
            ),
            "responsibilities": roles,
            "worktree_access": True,
            "workspace_access": {
                "ready": True,
                "mode": "cli_native",
                "tool_id": "project_workspace",
                "label": "CLI 原生目录访问",
                "reason": "",
            },
            "route_permissions": (
                ["readonly"]
                if rule_fields["main_mode"] == "readonly"
                else ["readonly", "code"]
            ),
            "strengths": profile.get("strengths") or {},
            "notes": str(profile.get("notes") or ""),
            "capabilities": [
                "在绑定 Worktree 中读取项目文件",
                "按 Harness 权限修改代码并运行命令",
                "返回本次执行结果",
            ],
            "custom": bool(agent.get("custom")),
            "invocation": {
                "readonly": _format_invocation(binary_name, agent.get("readonly_args") or agent.get("args_template")),
                "write": _format_invocation(binary_name, agent.get("args_template")),
            },
            **rule_fields,
        })
    results.sort(key=lambda item: (not item["available"], not item["custom"], item["name"].casefold()))
    return results


def executor_catalog(conn, *, added_only: bool = False) -> dict:
    rules = _rule_map(conn)
    catalog = {"api": _api_executors(conn, rules), "cli": _cli_executors(conn, rules)}
    if added_only:
        return {
            "api": [item for item in catalog["api"] if item.get("added")],
            "cli": [item for item in catalog["cli"] if item.get("added")],
        }
    return catalog


def _find_executor(catalog: dict, kind: str, executor_id: str) -> dict | None:
    for item in catalog.get(kind, []):
        if item.get("id") == executor_id:
            return item
    return None


def _route_executor_brief(catalog: dict, ref: dict | None) -> dict | None:
    if not ref or not ref.get("kind") or not ref.get("executor_id"):
        return None
    item = _find_executor(catalog, ref["kind"], ref["executor_id"])
    if not item:
        return {
            "kind": ref["kind"],
            "id": ref["executor_id"],
            "name": ref["executor_id"],
            "source": "未标注",
            "available": False,
            "reason": "该执行器已不在规则表中",
        }
    return {
        "kind": item["kind"],
        "id": item["id"],
        "name": item["name"],
        "source": item.get("source") or "未标注",
        "available": item.get("available", False),
        "reason": item.get("reason") or "",
        "worktree_access": bool(item.get("worktree_access")),
        "route_permissions": list(item.get("route_permissions") or []),
        "workspace_access": item.get("workspace_access") or {},
        "aesthetic": item.get("aesthetic"),
        "cost": item.get("cost"),
        "intelligence": item.get("intelligence"),
    }


def _task_route_map(conn) -> dict[str, dict]:
    rows = conn.execute("SELECT * FROM wb_main_agent_route").fetchall()
    stored = {row["task_type"]: dict(row) for row in rows}
    result = {}
    for spec in TASK_ROUTE_SPECS:
        row = stored.get(spec["task_type"], {})
        try:
            fallbacks = json.loads(row.get("fallbacks") or "[]")
        except (TypeError, json.JSONDecodeError):
            fallbacks = []
        try:
            conditions = json.loads(row.get("hard_conditions") or "{}")
        except (TypeError, json.JSONDecodeError):
            conditions = {}
        preferred_kind = str(row.get("preferred_kind") or "")
        preferred_id = str(row.get("preferred_id") or "")
        result[spec["task_type"]] = {
            "task_type": spec["task_type"],
            "title": spec["title"],
            "description": spec["description"],
            "permission": row.get("permission") or spec["permission"],
            "preferred": (
                {"kind": preferred_kind, "executor_id": preferred_id}
                if preferred_kind and preferred_id
                else None
            ),
            "fallbacks": [
                {"kind": item.get("kind", ""), "executor_id": item.get("executor_id", "")}
                for item in fallbacks
                if isinstance(item, dict) and item.get("kind") and item.get("executor_id")
            ][:5],
            "hard_conditions": {
                "worktree_access": bool(conditions.get("worktree_access", False)),
                "source_differs": bool(conditions.get("source_differs", False)),
                "min_aesthetic": conditions.get("min_aesthetic"),
            },
            "scope_hint": spec["scope_hint"],
            "expected_output": row.get("expected_output") or spec["expected_output"],
            "updated": row.get("updated") or "",
        }
    return result


def _task_routes(conn, catalog: dict | None = None) -> list[dict]:
    catalog = executor_catalog(conn, added_only=True) if catalog is None else catalog
    result = []
    for route in _task_route_map(conn).values():
        result.append({
            **route,
            "preferred_detail": _route_executor_brief(catalog, route.get("preferred")),
            "fallback_details": [
                _route_executor_brief(catalog, ref) for ref in route.get("fallbacks") or []
            ],
        })
    return result


def _routes_referencing_executor(conn, kind: str, executor_id: str) -> list[str]:
    titles = []
    for route in _task_route_map(conn).values():
        refs = []
        if route.get("preferred"):
            refs.append(route["preferred"])
        refs.extend(route.get("fallbacks") or [])
        if any(
            ref.get("kind") == kind and ref.get("executor_id") == executor_id
            for ref in refs
        ):
            titles.append(route["title"])
    return titles


def _route_permission_label(permission: str) -> str:
    return {
        "readonly": "只读",
        "code": "可修改 Worktree",
        "any": "只读或可写（按任务说明）",
    }.get(permission, permission)


def _route_scope_hint(permission: str) -> str:
    if permission == "readonly":
        return "只读检查，不修改文件。"
    if permission == "code":
        return "仅修改任务明确授权的工作区文件；不得扩大到未授权目录。"
    return "按任务说明决定只读或可写；涉及写入或命令时必须列明允许范围。"


def _route_executor_failures(
    item: dict,
    route: dict,
    *,
    current_source: str = "",
) -> list[str]:
    failures = []
    if not item.get("available"):
        failures.append(item.get("reason") or "当前不可用")
    permissions = item.get("route_permissions") or []
    permission = route.get("permission") or "readonly"
    if permission in ("readonly", "code") and permission not in permissions:
        failures.append(f"不满足权限：{_route_permission_label(permission)}")
    conditions = route.get("hard_conditions") or {}
    if conditions.get("worktree_access"):
        workspace = item.get("workspace_access") or {}
        if not workspace.get("ready"):
            failures.append(
                workspace.get("reason") or "无法访问当前会话绑定的项目文件夹"
            )
    minimum = conditions.get("min_aesthetic")
    score = item.get("aesthetic")
    if minimum and (not isinstance(score, int) or score < int(minimum)):
        failures.append(f"审美评分未达到 {minimum}")
    if conditions.get("source_differs"):
        source = str(item.get("source") or "").strip()
        if not current_source or current_source == "未标注":
            failures.append("当前实现者未标注来源，无法确认独立审查")
        elif not source or source == "未标注":
            failures.append("候选执行器未标注来源")
        elif source.casefold() == current_source.casefold():
            failures.append(f"来源与当前实现者相同（{source}）")
    return failures


def _resolved_executor(item: dict) -> dict:
    return {
        "kind": item["kind"],
        "id": item["id"],
        "name": item["name"],
        "source": item.get("source") or "未标注",
        "aesthetic": item.get("aesthetic"),
        "cost": item.get("cost"),
        "intelligence": item.get("intelligence"),
    }


def _resolve_task_route(
    catalog: dict,
    routes: dict[str, dict],
    task_type: str,
    *,
    override: dict | None = None,
    current_executor: dict | None = None,
    global_modules: list[dict] | None = None,
) -> dict:
    route = routes.get(task_type)
    if not route:
        raise ValueError("未知任务类型。")
    effective_route = {
        **route,
        "hard_conditions": dict(route.get("hard_conditions") or {}),
    }
    for module in global_modules or []:
        if not module.get("enabled"):
            continue
        if module.get("id") == "visual_threshold" and task_type == "frontend_visual":
            configured = effective_route["hard_conditions"].get("min_aesthetic")
            threshold = int(module.get("min_score") or 7)
            effective_route["hard_conditions"]["min_aesthetic"] = max(
                int(configured or 0), threshold,
            )
        if module.get("id") == "cross_review" and task_type == "independent_review":
            effective_route["hard_conditions"]["source_differs"] = True
    current = _route_executor_brief(
        catalog,
        {
            "kind": current_executor.get("executor_kind"),
            "executor_id": current_executor.get("executor_id"),
        }
        if current_executor
        else None,
    )
    current_source = (current or {}).get("source") or ""
    skipped = []
    seen = set()

    def evaluate(ref: dict | None, label: str):
        if not ref or not ref.get("kind") or not ref.get("executor_id"):
            return None
        key = (ref["kind"], ref["executor_id"])
        item = _find_executor(catalog, *key)
        if not item:
            if key not in seen:
                skipped.append({
                    "name": ref["executor_id"],
                    "reason": f"{label}已不在规则表或执行器已不存在",
                })
                seen.add(key)
            return None
        failures = _route_executor_failures(
            item, effective_route, current_source=current_source,
        )
        if failures:
            if key not in seen:
                skipped.append({"name": item["name"], "reason": "；".join(failures)})
                seen.add(key)
            return None
        return item

    selected = None
    decision_source = "none"
    reason = ""

    def evidence(item: dict) -> str:
        conditions = effective_route.get("hard_conditions") or {}
        values = [
            f"权限 {_route_permission_label(effective_route.get('permission') or 'readonly')}",
        ]
        if conditions.get("worktree_access"):
            values.append("可访问 Worktree")
        if conditions.get("min_aesthetic"):
            score = item.get("aesthetic")
            values.append(
                f"审美 {score if isinstance(score, int) else '未评分'}，"
                f"满足 ≥{conditions['min_aesthetic']}"
            )
        if conditions.get("source_differs"):
            values.append(f"来源 {item.get('source') or '未标注'} 不同于当前实现者")
        else:
            values.append(f"来源 {item.get('source') or '未标注'}")
        return "；".join(values)

    override_ref = None
    if override:
        override_ref = {
            "kind": override.get("kind"),
            "executor_id": override.get("executor_id"),
        }
        selected = evaluate(override_ref, "用户指定执行器")
        if selected:
            decision_source = "explicit"
            reason = f"用户本次明确指定，且可用并满足路由硬条件；{evidence(selected)}。"
    if not selected:
        selected = evaluate(effective_route.get("preferred"), "首选执行器")
        if selected:
            decision_source = "preferred"
            reason = f"任务路由首选，当前可用并满足全部硬条件；{evidence(selected)}。"
    if not selected:
        for index, ref in enumerate(effective_route.get("fallbacks") or [], 1):
            selected = evaluate(ref, f"第 {index} 个备选执行器")
            if selected:
                decision_source = "fallback"
                reason = (
                    f"首选不可用或不满足硬条件，按路由顺序选用第 {index} 个备选；"
                    f"{evidence(selected)}。"
                )
                break
    if (
        not selected
        and not effective_route.get("preferred")
        and not effective_route.get("fallbacks")
    ):
        candidates = [
            item
            for group in ("api", "cli")
            for item in catalog.get(group, [])
            if not _route_executor_failures(
                item, effective_route, current_source=current_source,
            )
        ]
        candidates.sort(key=lambda item: (
            item.get("cost") if isinstance(item.get("cost"), int) else 6,
            -(item.get("intelligence") if isinstance(item.get("intelligence"), int) else 0),
            item["name"].casefold(),
        ))
        if candidates:
            selected = candidates[0]
            decision_source = "score"
            reason = (
                "路由尚未配置首选和备选，按成本与智力评分从未显式路由的执行器中排序；"
                f"{evidence(selected)}；成本 {selected.get('cost') or '未评分'}，"
                f"智力 {selected.get('intelligence') or '未评分'}。"
            )
    if not selected:
        reason = "没有符合路由硬条件且可用的执行器；不要擅自改选其他执行器。"

    fallback_details = []
    used = {(selected or {}).get("kind"), (selected or {}).get("id")}
    route_order = []
    if effective_route.get("preferred"):
        route_order.append(effective_route["preferred"])
    route_order.extend(effective_route.get("fallbacks") or [])
    for ref in route_order:
        item = _find_executor(catalog, ref.get("kind", ""), ref.get("executor_id", ""))
        if not item or (item["kind"], item["id"]) in used:
            continue
        if not _route_executor_failures(
            item, effective_route, current_source=current_source,
        ):
            fallback_details.append(_resolved_executor(item))
            used.add((item["kind"], item["id"]))

    conditions = effective_route.get("hard_conditions") or {}
    condition_labels = [
        "需要访问当前会话绑定的项目文件夹" if conditions.get("worktree_access") else "",
        f"审美评分 ≥ {conditions['min_aesthetic']}" if conditions.get("min_aesthetic") else "",
        (
            f"来源必须不同于当前实现者（{current_source or '未标注'}）"
            if conditions.get("source_differs")
            else ""
        ),
    ]
    return {
        "task_type": task_type,
        "task_title": route["title"],
        "description": route["description"],
        "permission": effective_route["permission"],
        "work_method": _route_permission_label(effective_route["permission"]),
        "expected_output": route["expected_output"],
        "hard_conditions": conditions,
        "hard_condition_labels": [item for item in condition_labels if item],
        "allowed_scope": effective_route.get("scope_hint") or _route_scope_hint(
            effective_route["permission"],
        ),
        "selected": _resolved_executor(selected) if selected else None,
        "selection_source": decision_source,
        "reason": reason,
        "fallbacks": fallback_details,
        "skipped": skipped,
        "requested_override": override_ref,
        "current_executor": current,
        "delegate_enabled": False,
        "delegate_status": (
            "当前版本尚未启用 delegate_task 自动派发；本次仍由当前会话执行器处理，"
            "路由结果作为计划和可见依据。"
        ),
    }


def _route_summary_text(route_result: dict) -> str:
    selected = route_result.get("selected") or {}
    fallbacks = [
        item.get("name") or item.get("id")
        for item in route_result.get("fallbacks") or []
    ]
    skipped = [
        f"{item.get('name')}：{item.get('reason')}"
        for item in route_result.get("skipped") or []
    ]
    return "\n".join([
        f"任务类型：{route_result.get('task_title') or route_result.get('task_type')}",
        f"工作方式：{route_result.get('work_method') or ''}",
        f"选用执行器：{selected.get('name') or '没有符合规则的执行器'}",
        f"选择原因：{route_result.get('reason') or ''}",
        f"备用执行器：{' → '.join(fallbacks) or '无'}",
        f"未采用：{'；'.join(skipped) or '无'}",
        f"允许范围：{route_result.get('allowed_scope') or ''}",
        f"预期产物：{route_result.get('expected_output') or ''}",
        f"派发状态：{route_result.get('delegate_status') or ''}",
    ])


def _ensure_repository_id(conn, root: str) -> str:
    try:
        row = conn.execute(
            "SELECT id FROM wb_repo WHERE lower(root)=lower(?) ORDER BY id LIMIT 1",
            (root,),
        ).fetchone()
    except sqlite3.OperationalError:
        return ""
    if row:
        return row[0]
    repository_id = str(uuid4())
    conn.execute("INSERT INTO wb_repo(id,root) VALUES(?,?)", (repository_id, root))
    return repository_id


def _validate_bound_workspace(requirement: dict) -> tuple[Path, Path, str]:
    repo_root = str(requirement.get("repo") or requirement.get("project_repo") or "").strip()
    worktree_path = str(requirement.get("worktree") or "").strip()
    branch = str(requirement.get("branch") or "").strip()
    if not repo_root or not worktree_path or not branch:
        raise HTTPException(409, "该需求尚未领取，缺少仓库、分支或 Worktree 信息。")
    root = Path(repo_root).resolve()
    worktree = Path(worktree_path).resolve()
    if not root.is_dir() or not worktree.is_dir():
        raise HTTPException(409, "需求绑定的仓库或 Worktree 已不存在，请重新选择工作树。")
    try:
        top = repositories._git(worktree, "rev-parse", "--show-toplevel").decode("utf-8").strip()
        head_branch = repositories._git(
            worktree, "symbolic-ref", "--quiet", "--short", "HEAD", allowed=(0, 1),
        ).decode("utf-8", "replace").strip()
    except Exception:
        raise HTTPException(409, "需求绑定的 Worktree 无效或不是 Git 工作区。") from None
    if not top or Path(top).resolve() != worktree:
        raise HTTPException(409, "需求绑定的路径不是预期的 Worktree 根目录。")
    if head_branch != branch:
        raise HTTPException(409, f"Worktree 当前分支是 {head_branch or '未知'}，与需求分支 {branch} 不一致。")
    return root, worktree, branch


def _context_packet(requirement: dict, root: Path, worktree: Path, branch: str, base_commit: str) -> dict:
    return {
        "requirement": {
            "id": requirement["id"],
            "title": requirement["title"],
            "detail": requirement.get("detail") or "",
            "priority": requirement.get("priority") or "medium",
            "tags": requirement.get("tags") or [],
            "acceptance_basis": requirement.get("detail") or "",
        },
        "workspace": {
            "repo_root": str(root),
            "worktree_path": str(worktree),
            "branch": branch,
            "base_commit": base_commit,
            "write_scope": "仅限绑定 Worktree；未经用户明确要求不提交、不推送、不合并。",
        },
        "coordination": {
            "role": "主 Agent：理解需求、使用任务路由形成执行计划、汇总结果并向用户确认下一步。",
            "human_gate": "产品取舍、破坏性操作、范围扩张和对外发布必须等待用户确认。",
        },
    }


def ensure_for_requirement(connect, requirement_id: str) -> dict:
    with connect() as conn:
        init_tables(conn)
        existing = conn.execute(
            "SELECT * FROM wb_main_agent WHERE requirement_id=?",
            (requirement_id,),
        ).fetchone()
        if existing:
            return _public_agent(existing)
        row = conn.execute("SELECT * FROM requirement WHERE id=?", (requirement_id,)).fetchone()
        if not row:
            raise HTTPException(404, "需求不存在")
        requirement = dict(row)
        try:
            requirement["tags"] = json.loads(requirement.get("tags") or "[]")
        except (TypeError, json.JSONDecodeError):
            requirement["tags"] = []
        if requirement.get("status") not in ("doing",):
            raise HTTPException(409, "请先领取需求并创建分支和 Worktree。")
        root, worktree, branch = _validate_bound_workspace(requirement)
        try:
            base_commit = repositories._git(worktree, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
        except Exception:
            raise HTTPException(409, "无法读取 Worktree 的基准提交。") from None
        occupied = conn.execute(
            "SELECT requirement_id FROM wb_main_agent WHERE worktree_path=?",
            (str(worktree),),
        ).fetchone()
        if occupied:
            raise HTTPException(409, "这个 Worktree 已绑定另一条需求的主 Agent。")
        repository_id = _ensure_repository_id(conn, str(root))
        agent_id = str(uuid4())
        timestamp = now()
        context = _context_packet(requirement, root, worktree, branch, base_commit)
        conn.execute(
            """
            INSERT INTO wb_main_agent(
                id, requirement_id, requirement_title, repository_id, repo_root, branch,
                worktree_path, base_commit, status, context_json, created, updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                agent_id, requirement_id, requirement["title"], repository_id, str(root), branch,
                str(worktree), base_commit, "needs_selection", json.dumps(context, ensure_ascii=False),
                timestamp, timestamp,
            ),
        )
        conn.commit()
        return _public_agent(conn.execute("SELECT * FROM wb_main_agent WHERE id=?", (agent_id,)).fetchone())


def sync_claimed_requirements(connect) -> dict:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id FROM requirement
            WHERE status='doing' AND branch<>'' AND worktree<>''
            ORDER BY updated DESC
            """
        ).fetchall()
    items = []
    errors = []
    for row in rows:
        try:
            items.append(ensure_for_requirement(connect, row["id"]))
        except HTTPException as exc:
            errors.append({"requirement_id": row["id"], "error": str(exc.detail)})
    return {"items": items, "errors": errors}


def _public_agent(row) -> dict:
    data = dict(row)
    try:
        context = json.loads(data.pop("context_json", "{}") or "{}")
    except (TypeError, json.JSONDecodeError):
        context = {}
    data["context_packet"] = context
    return data


def _messages(conn, agent_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM wb_main_agent_message WHERE agent_id=? ORDER BY rowid ASC",
        (agent_id,),
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        try:
            item["metadata"] = json.loads(item.get("metadata") or "{}")
        except (TypeError, json.JSONDecodeError):
            item["metadata"] = {}
        result.append(item)
    return result


def _latest_route_resolution(conn, agent_id: str) -> dict:
    rows = conn.execute(
        """
        SELECT metadata FROM wb_main_agent_message
        WHERE agent_id=? AND role='system'
        ORDER BY rowid DESC LIMIT 20
        """,
        (agent_id,),
    ).fetchall()
    for row in rows:
        try:
            metadata = json.loads(row["metadata"] or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        if metadata.get("event") == "route" and isinstance(metadata.get("route"), dict):
            return metadata["route"]
    return {}


def _main_executor_context(agent: dict, catalog: dict) -> dict:
    if not agent.get("executor_kind") or not agent.get("executor_id"):
        return {}
    selected = _find_executor(catalog, agent["executor_kind"], agent["executor_id"])
    return {
        "kind": agent["executor_kind"],
        "id": agent["executor_id"],
        "name": agent.get("executor_name") or (selected or {}).get("name") or agent["executor_id"],
        "model": agent.get("model") or "",
        "execution_mode": agent.get("execution_mode") or "code",
        "source": (selected or {}).get("source") or "未标注",
        "route_permissions": (selected or {}).get("route_permissions") or [],
        "worktree_access": bool((selected or {}).get("worktree_access")),
        "workspace_access": (selected or {}).get("workspace_access") or {},
        "capabilities": (selected or {}).get("capabilities") or [],
    }


def _context_summary(agent: dict, conn) -> dict:
    catalog = executor_catalog(conn, added_only=True)
    settings = _delegation_settings(conn)
    summary = dict(agent.get("context_packet") or {})
    summary["main_executor"] = _main_executor_context(agent, catalog)
    summary["delegation_rules"] = settings["delegation_rules"]
    summary["task_routes"] = _task_routes(conn, catalog)
    summary["current_route"] = _latest_route_resolution(conn, agent.get("id", ""))
    summary["available_executors"] = [
        {
            "kind": item["kind"],
            "id": item["id"],
            "name": item["name"],
            "source": item.get("source") or "未标注",
            "available": item["available"],
            "reason": item["reason"],
            "models": item.get("models") or [],
            "capabilities": item.get("capabilities") or [],
            "worktree_access": bool(item.get("worktree_access")),
            "workspace_access": item.get("workspace_access") or {},
            "route_permissions": list(item.get("route_permissions") or []),
            "billing": item.get("billing") or "",
            "strengths": item.get("strengths") or "",
            "limitations": item.get("limitations") or "",
            "aesthetic": item.get("aesthetic"),
            "cost": item.get("cost"),
            "intelligence": item.get("intelligence"),
            "main_mode": item.get("main_mode") or "code",
            "invocation": item.get("invocation") or {},
        }
        for group in ("api", "cli")
        for item in catalog.get(group, [])
    ]
    return summary


def _context_text(agent: dict, conn) -> str:
    summary = _context_summary(agent, conn)
    requirement = summary.get("requirement") or {}
    workspace = summary.get("workspace") or {}
    main_executor = summary.get("main_executor") or {}
    blocks = [
        "## 已打包需求",
        f"- 标题：{requirement.get('title') or agent.get('requirement_title') or ''}",
        f"- 需求编号：{requirement.get('id') or agent.get('requirement_id') or ''}",
        f"- 优先级：{requirement.get('priority') or 'medium'}",
        f"- 标签：{', '.join(requirement.get('tags') or []) or '无'}",
        f"- 说明与验收依据：\n{requirement.get('detail') or '未填写'}",
        "",
        "## 绑定工作区",
        f"- 仓库：{workspace.get('repo_root') or agent.get('repo_root') or ''}",
        f"- Worktree：{workspace.get('worktree_path') or agent.get('worktree_path') or ''}",
        f"- 分支：{workspace.get('branch') or agent.get('branch') or ''}",
        f"- 基准提交：{workspace.get('base_commit') or agent.get('base_commit') or ''}",
        "",
        "## 当前主 Agent 执行器",
    ]
    if main_executor:
        blocks.append(
            f"- [{main_executor.get('kind', '').upper()}] {main_executor.get('name')}"
            + (f" · 模型 {main_executor.get('model')}" if main_executor.get("model") else "")
        )
        if main_executor.get("capabilities"):
            blocks.append("- 当前能力边界：" + "；".join(main_executor["capabilities"]))
        blocks.append(f"- 来源：{main_executor.get('source') or '未标注'}")
        blocks.append(
            "- 路由权限：" + ("、".join(main_executor.get("route_permissions") or []) or "未标注")
        )
        blocks.append(
            "- 项目文件夹访问："
            + (
                (main_executor.get("workspace_access") or {}).get("label")
                or "不可访问"
            )
        )
        blocks.append(f"- 当前执行模式：{'只读' if main_executor.get('execution_mode') == 'readonly' else '可修改 Worktree'}")
    else:
        blocks.append("- 尚未选择执行器。")

    blocks.extend(["", "## 任务路由表"])
    for route in summary.get("task_routes") or []:
        preferred = route.get("preferred_detail") or {}
        fallback_names = [
            item.get("name") or item.get("id")
            for item in route.get("fallback_details") or []
        ]
        conditions = route.get("hard_conditions") or {}
        condition_text = [
            "需要访问绑定的项目文件夹" if conditions.get("worktree_access") else "",
            f"审美≥{conditions['min_aesthetic']}" if conditions.get("min_aesthetic") else "",
            "来源不同于当前实现者" if conditions.get("source_differs") else "",
        ]
        blocks.append(
            f"- {route['title']}：{_route_permission_label(route['permission'])}；"
            f"首选 {preferred.get('name') or '未配置'}；"
            f"备选 {' → '.join(fallback_names) or '无'}；"
            f"硬条件 {'、'.join(item for item in condition_text if item) or '无'}；"
            f"预期产物 {route['expected_output']}。"
        )

    current_route = summary.get("current_route") or {}
    blocks.extend(["", "## 本次路由（系统按固定规则计算）"])
    if current_route:
        selected = current_route.get("selected") or {}
        fallbacks = [
            item.get("name") or item.get("id")
            for item in current_route.get("fallbacks") or []
        ]
        skipped = [
            f"{item.get('name')}：{item.get('reason')}"
            for item in current_route.get("skipped") or []
        ]
        blocks.extend([
            f"- 任务类型：{current_route.get('task_title') or current_route.get('task_type')}",
            f"- 工作方式：{current_route.get('work_method')}",
            f"- 选用执行器：{selected.get('name') or '没有符合规则的执行器'}",
            f"- 选择原因：{current_route.get('reason')}",
            f"- 备用执行器：{' → '.join(fallbacks) or '无'}",
            f"- 未采用：{'；'.join(skipped) or '无'}",
            f"- 允许范围：{current_route.get('allowed_scope')}",
            f"- 预期产物：{current_route.get('expected_output')}",
            f"- 派发状态：{current_route.get('delegate_status')}",
        ])
    else:
        blocks.append("- 本次消息尚未生成路由结果。")

    blocks.extend(["", "## 可选执行器能力"])
    for item in summary.get("available_executors") or []:
        label = "API" if item["kind"] == "api" else "CLI Harness"
        state = "可用" if item["available"] else f"不可用：{item.get('reason') or '未就绪'}"
        capabilities = "；".join(item.get("capabilities") or [])
        permissions = "、".join(item.get("route_permissions") or []) or "未标注"
        scores = [
            f"审美 {item['aesthetic']}" if item.get("aesthetic") else "",
            f"成本 {item['cost']}" if item.get("cost") else "",
            f"智力 {item['intelligence']}" if item.get("intelligence") else "",
        ]
        score_text = "、".join(value for value in scores if value) or "未评分"
        billing = item.get("billing") or "unknown"
        blocks.append(
            f"- [{label}] {item['name']}（来源：{item.get('source') or '未标注'}，"
            f"{state}，权限：{permissions}，"
            f"项目文件夹：{(item.get('workspace_access') or {}).get('label') or '不可访问'}，"
            f"计费：{billing}，{score_text}）：{capabilities}"
        )
        if item.get("strengths"):
            blocks.append(f"  - 擅长：{item['strengths']}")
        if item.get("limitations"):
            blocks.append(f"  - 不适合：{item['limitations']}")
        invocation = item.get("invocation") or {}
        if invocation.get("readonly"):
            blocks.append(f"  - 只读调用：{invocation['readonly']}")
        if invocation.get("write"):
            blocks.append(f"  - 可写调用：{invocation['write']}")
    blocks.extend([
        "",
        "## 全局硬约束",
        summary.get("delegation_rules") or "未启用额外全局约束。",
    ])
    return "\n".join(blocks)


def _recent_dialogue(messages: list[dict], *, max_tokens: int = 12000) -> list[dict]:
    selected = []
    used = 0
    for item in reversed(messages):
        if item.get("role") not in ("user", "assistant"):
            continue
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        tokens = providers.estimate_tokens(content)
        if selected and used + tokens > max_tokens:
            break
        selected.append({"role": item["role"], "content": content})
        used += tokens
    selected.reverse()
    return selected


def _cli_prompt(agent: dict, conn, messages: list[dict]) -> str:
    recent = _recent_dialogue(messages, max_tokens=16000)
    transcript = "\n\n".join(
        f"{'用户' if item['role'] == 'user' else '主 Agent'}：\n{item['content']}"
        for item in recent
    )
    return (
        SYSTEM_RULES
        + "\n\n"
        + _context_text(agent, conn)
        + "\n\n## 最近对话\n"
        + (transcript or "暂无历史对话")
    )


def _resolve_api_executor(conn, agent: dict):
    profile = next(
        (item for item in _profile_settings(conn) if str(item.get("id") or "") == agent["executor_id"]),
        None,
    )
    if not profile:
        raise ValueError("所选 API 配置已不存在，请重新选择主 Agent 执行器。")
    connection = providers.Connection(
        protocol=profile["protocol"],
        base_url=profile["base_url"],
        model=agent.get("model") or profile.get("model") or "",
    )
    keys = key_store.list_keys(conn)
    stored = keys.get(agent["executor_id"])
    if not stored or not stored.get("token"):
        raise ValueError("所选 API 配置尚未保存密钥，请在“模型与密钥”中完成配置。")
    api_key = key_store.resolve(conn, stored["token"], connection)
    return connection, api_key


def _execute_turn(connect, database: str, agent_id: str, message_id: str, wb_scheduler) -> None:
    started = time.monotonic()
    with connect() as conn:
        row = conn.execute("SELECT * FROM wb_main_agent WHERE id=?", (agent_id,)).fetchone()
        if not row:
            return
        agent = _public_agent(row)
        messages = _messages(conn, agent_id)
        if not any(item["id"] == message_id for item in messages):
            return
        if not agent.get("executor_kind") or not agent.get("executor_id"):
            with connect() as c2:
                c2.execute(
                    "UPDATE wb_main_agent SET status='error', last_error=?, updated=? WHERE id=?",
                    ("尚未为主 Agent 选择执行器。", now(), agent_id),
                )
            return
        conn.execute(
            "UPDATE wb_main_agent SET status='running', last_error='', updated=? WHERE id=?",
            (now(), agent_id),
        )
        conn.commit()
        context_text = _context_text(agent, conn)
        dialogue = _recent_dialogue(messages)
        prompt_text = _cli_prompt(agent, conn, messages)
        executor_kind = agent["executor_kind"]
        executor_id = agent["executor_id"]
        model = agent.get("model") or ""
        worktree_path = agent["worktree_path"]
        try:
            if executor_kind == "api":
                with connect() as api_conn:
                    connection, api_key = _resolve_api_executor(api_conn, agent)
                api_messages = [
                    {"role": "system", "content": SYSTEM_RULES + "\n\n" + context_text},
                    *dialogue,
                ]
                response = providers.complete(connection, api_key, api_messages, 4096)
                content = str(response["choices"][0]["message"]["content"] or "").strip()
                metadata = {
                    "executor_kind": "api",
                    "executor_id": executor_id,
                    "model": connection.model,
                    "usage": response.get("usage") or {},
                }
            else:
                with connect() as cli_conn:
                    def on_process(proc):
                        queue_id = scheduler_module.current_queue_id.get()
                        if queue_id:
                            wb_scheduler.register_process(
                                queue_id, pid=getattr(proc, "pid", None), proc=proc,
                            )

                    result = cli_agents.execute_cli_agent(
                        executor_id,
                        prompt_text,
                        worktree_path,
                        timeout=600,
                        conn=cli_conn,
                        mode=agent.get("execution_mode") or "code",
                        model=model,
                        on_process=on_process,
                    )
                content = str(result.get("stdout") or "").strip()
                metadata = {
                    "executor_kind": "cli",
                    "executor_id": executor_id,
                    "model": model,
                    "exit_code": result.get("exit_code"),
                }
            if not content:
                raise ValueError("主 Agent 没有返回文本。")
            metadata["elapsed_ms"] = int((time.monotonic() - started) * 1000)
            with connect() as conn:
                conn.execute(
                    """
                    INSERT INTO wb_main_agent_message(id, agent_id, role, content, metadata, created)
                    VALUES(?,?,?,?,?,?)
                    """,
                    (
                        str(uuid4()), agent_id, "assistant", content,
                        json.dumps(metadata, ensure_ascii=False), now(),
                    ),
                )
                conn.execute(
                    "UPDATE wb_main_agent SET status='waiting', last_error='', updated=? WHERE id=?",
                    (now(), agent_id),
                )
                conn.commit()
        except Exception as exc:
            error = _redact(str(exc) or exc.__class__.__name__)
            metadata = {
                "executor_kind": executor_kind,
                "executor_id": executor_id,
                "model": model,
                "error": error,
                "elapsed_ms": int((time.monotonic() - started) * 1000),
            }
            with connect() as conn:
                conn.execute(
                    """
                    INSERT INTO wb_main_agent_message(id, agent_id, role, content, metadata, created)
                    VALUES(?,?,?,?,?,?)
                    """,
                    (
                        str(uuid4()), agent_id, "system", f"主 Agent 执行失败：{error}",
                        json.dumps(metadata, ensure_ascii=False), now(),
                    ),
                )
                conn.execute(
                    "UPDATE wb_main_agent SET status='error', last_error=?, updated=? WHERE id=?",
                    (error, now(), agent_id),
                )
                conn.commit()


def _validate_selection(conn, payload: ExecutorChoice) -> tuple[str, str, str, str]:
    catalog = executor_catalog(conn, added_only=True)
    selected = _find_executor(catalog, payload.kind, payload.executor_id)
    if not selected:
        raise HTTPException(409, "该执行器尚未加入主 Agent 规则表，请先到“Agent 规则”手动添加。")
    if not selected["available"]:
        raise HTTPException(409, selected.get("reason") or "所选主 Agent 执行器当前不可用。")
    if payload.kind == "api":
        model = payload.model.strip() or selected.get("selected_model") or ""
        if not model:
            raise HTTPException(422, "请选择 API 模型。")
        allowed = set(selected.get("models") or [])
        if allowed and model not in allowed:
            raise HTTPException(422, "所选模型不在该 API 配置的可用模型列表中。")
    else:
        model = payload.model.strip() or selected.get("selected_model") or ""
    return payload.kind, selected["name"], model, selected.get("main_mode") or "code"


def register(router: APIRouter, connect, database: str, wb_scheduler) -> None:
    with connect() as conn:
        init_tables(conn)
        interrupted = conn.execute(
            "SELECT id FROM wb_main_agent WHERE status IN ('queued','running')"
        ).fetchall()
        if interrupted:
            conn.execute(
                """
                UPDATE wb_main_agent
                SET status='error', last_error='服务重启导致本次主 Agent 执行中断，请重新发送。',
                    updated=?
                WHERE status IN ('queued','running')
                """,
                (now(),),
            )
            conn.commit()

    @router.get("/main-agent-rules")
    def get_main_agent_rules():
        with connect() as conn:
            catalog = executor_catalog(conn)
            return {
                "settings": _delegation_settings(conn),
                "api": [item for item in catalog["api"] if item.get("added")],
                "cli": [item for item in catalog["cli"] if item.get("added")],
                "candidates": catalog,
                "routes": _task_routes(conn, catalog),
                "tools": [PROJECT_WORKSPACE_TOOL],
            }

    @router.put("/main-agent-rules/settings")
    def update_main_agent_rules_settings(payload: DelegationSettings):
        if payload.modules is None and payload.delegation_rules is None:
            raise HTTPException(422, "请提交全局约束模块，或提交旧版派活规则。")
        if payload.modules is not None:
            raw_modules = [item.model_dump() for item in payload.modules]
            for item in raw_modules:
                if item["id"] not in DELEGATION_MODULE_IDS and item["id"] != "legacy_note":
                    raise HTTPException(422, f"未知全局约束模块：{item['id']}")
                if item["id"] == "legacy_note" and not item["text"].strip():
                    raise HTTPException(422, "旧版补充规则不能为空。")
            modules = _normalize_delegation_modules(raw_modules)
        else:
            raw_rules = (payload.delegation_rules or "").strip()
            if not raw_rules:
                raise HTTPException(422, "旧版派活规则不能为空。")
            modules = _load_delegation_modules(raw_rules)
        encoded = _encoded_delegation_modules(modules)
        with connect() as conn:
            conn.execute(
                """
                INSERT INTO wb_main_agent_settings(id,delegation_rules,updated)
                VALUES(1,?,?)
                ON CONFLICT(id) DO UPDATE SET
                    delegation_rules=excluded.delegation_rules,
                    updated=excluded.updated
                """,
                (encoded, now()),
            )
            conn.commit()
            return _delegation_settings(conn)

    @router.put("/main-agent-routes/{task_type}")
    def update_main_agent_task_route(task_type: str, payload: TaskRouteUpdate):
        if task_type not in TASK_ROUTE_TYPES:
            raise HTTPException(404, "任务类型不存在。")
        expected_output = payload.expected_output.strip()
        if not expected_output:
            raise HTTPException(422, "预期产物不能为空。")
        with connect() as conn:
            catalog = executor_catalog(conn, added_only=True)
            preferred = payload.preferred.model_dump() if payload.preferred else None
            fallbacks = [item.model_dump() for item in payload.fallbacks]
            refs = ([preferred] if preferred else []) + fallbacks
            seen = set()
            for ref in refs:
                key = (ref["kind"], ref["executor_id"])
                if key in seen and ref is not preferred:
                    raise HTTPException(422, "备选执行器不能重复。")
                if ref is not preferred and preferred and key == (
                    preferred["kind"], preferred["executor_id"],
                ):
                    raise HTTPException(422, "首选执行器不能再出现在备选列表中。")
                if not _find_executor(catalog, *key):
                    raise HTTPException(422, "任务路由只能引用已加入规则表的执行器。")
                seen.add(key)
            conditions = payload.hard_conditions.model_dump()
            conn.execute(
                """
                INSERT INTO wb_main_agent_route(
                    task_type,permission,preferred_kind,preferred_id,fallbacks,
                    hard_conditions,expected_output,updated
                ) VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(task_type) DO UPDATE SET
                    permission=excluded.permission,
                    preferred_kind=excluded.preferred_kind,
                    preferred_id=excluded.preferred_id,
                    fallbacks=excluded.fallbacks,
                    hard_conditions=excluded.hard_conditions,
                    expected_output=excluded.expected_output,
                    updated=excluded.updated
                """,
                (
                    task_type,
                    payload.permission,
                    preferred["kind"] if preferred else "",
                    preferred["executor_id"] if preferred else "",
                    json.dumps(fallbacks, ensure_ascii=False),
                    json.dumps(conditions, ensure_ascii=False),
                    expected_output,
                    now(),
                ),
            )
            conn.commit()
            return next(
                item for item in _task_routes(conn, catalog) if item["task_type"] == task_type
            )

    @router.put("/main-agent-rules/{kind}/{executor_id}")
    def update_main_agent_executor_rule(
        kind: str,
        executor_id: str,
        payload: ExecutorRuleUpdate,
    ):
        if kind not in ("api", "cli"):
            raise HTTPException(422, "执行器类型只能是 api 或 cli。")
        with connect() as conn:
            selected = _find_executor(executor_catalog(conn), kind, executor_id)
            if not selected:
                raise HTTPException(404, "执行器不存在，请刷新规则表。")
            main_mode = "readonly" if kind == "api" else payload.main_mode
            responsibilities = list(dict.fromkeys(
                item.strip() for item in payload.responsibilities if item.strip()
            ))[:8]
            conn.execute(
                """
                INSERT INTO wb_main_agent_rule(
                    kind,executor_id,enabled,source,billing,strengths,limitations,
                    aesthetic,cost,intelligence,responsibilities,main_mode,updated
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(kind,executor_id) DO UPDATE SET
                    enabled=excluded.enabled,
                    source=excluded.source,
                    billing=excluded.billing,
                    strengths=excluded.strengths,
                    limitations=excluded.limitations,
                    aesthetic=excluded.aesthetic,
                    cost=excluded.cost,
                    intelligence=excluded.intelligence,
                    responsibilities=excluded.responsibilities,
                    main_mode=excluded.main_mode,
                    updated=excluded.updated
                """,
                (
                    kind, executor_id, 1 if payload.enabled else 0, payload.source.strip(),
                    payload.billing.strip(),
                    payload.strengths.strip(), payload.limitations.strip(),
                    payload.aesthetic, payload.cost, payload.intelligence,
                    json.dumps(responsibilities, ensure_ascii=False), main_mode, now(),
                ),
            )
            conn.commit()
            return _find_executor(executor_catalog(conn), kind, executor_id)

    @router.delete("/main-agent-rules/{kind}/{executor_id}")
    def remove_main_agent_executor_rule(kind: str, executor_id: str):
        if kind not in ("api", "cli"):
            raise HTTPException(422, "执行器类型只能是 api 或 cli。")
        with connect() as conn:
            selected = _find_executor(executor_catalog(conn), kind, executor_id)
            if not selected:
                raise HTTPException(404, "执行器不存在，请刷新规则表。")
            in_use = conn.execute(
                """
                SELECT COUNT(*) FROM wb_main_agent
                WHERE executor_kind=? AND executor_id=?
                """,
                (kind, executor_id),
            ).fetchone()[0]
            if in_use:
                raise HTTPException(
                    409,
                    "该执行器仍被主 Agent 会话选用，请先切换那些会话的执行器，再移除规则。",
                )
            routed_by = _routes_referencing_executor(conn, kind, executor_id)
            if routed_by:
                raise HTTPException(
                    409,
                    f"该执行器仍被任务路由引用（{'、'.join(routed_by)}），请先修改路由表。",
                )
            conn.execute(
                "DELETE FROM wb_main_agent_rule WHERE kind=? AND executor_id=?",
                (kind, executor_id),
            )
            conn.commit()
            return {"removed": True, "kind": kind, "executor_id": executor_id}

    @router.get("/main-agents/executors")
    def list_main_agent_executors():
        with connect() as conn:
            return executor_catalog(conn, added_only=True)

    @router.get("/main-agents/task-routes")
    def list_main_agent_task_routes():
        with connect() as conn:
            return {"items": _task_routes(conn)}

    @router.get("/main-agents")
    def list_main_agents():
        with connect() as conn:
            rows = conn.execute(
                "SELECT * FROM wb_main_agent ORDER BY updated DESC, created DESC"
            ).fetchall()
            items = []
            for row in rows:
                item = _public_agent(row)
                last = conn.execute(
                    """
                    SELECT role, content, created FROM wb_main_agent_message
                    WHERE agent_id=? ORDER BY rowid DESC LIMIT 1
                    """,
                    (item["id"],),
                ).fetchone()
                item["last_message"] = dict(last) if last else None
                items.append(item)
            return {"items": items}

    @router.post("/main-agents/sync")
    def sync_main_agents():
        return sync_claimed_requirements(connect)

    @router.post("/main-agents/from-requirement/{requirement_id}")
    def create_main_agent(requirement_id: str):
        return ensure_for_requirement(connect, requirement_id)

    @router.get("/main-agents/{agent_id}")
    def get_main_agent(agent_id: str):
        with connect() as conn:
            row = conn.execute("SELECT * FROM wb_main_agent WHERE id=?", (agent_id,)).fetchone()
            if not row:
                raise HTTPException(404, "主 Agent 会话不存在")
            agent = _public_agent(row)
            agent["messages"] = _messages(conn, agent_id)
            agent["context_packet"] = _context_summary(agent, conn)
            return agent

    @router.put("/main-agents/{agent_id}/executor")
    def choose_main_agent_executor(agent_id: str, payload: ExecutorChoice):
        with connect() as conn:
            row = conn.execute("SELECT * FROM wb_main_agent WHERE id=?", (agent_id,)).fetchone()
            if not row:
                raise HTTPException(404, "主 Agent 会话不存在")
            agent = dict(row)
            if agent["status"] in ("queued", "running"):
                raise HTTPException(409, "主 Agent 正在执行，完成后再切换执行器。")
            kind, name, model, execution_mode = _validate_selection(conn, payload)
            conn.execute(
                """
                UPDATE wb_main_agent
                SET executor_kind=?, executor_id=?, executor_name=?, model=?, execution_mode=?,
                    status='waiting', last_error='', updated=?
                WHERE id=?
                """,
                (kind, payload.executor_id, name, model, execution_mode, now(), agent_id),
            )
            conn.commit()
            return _public_agent(conn.execute("SELECT * FROM wb_main_agent WHERE id=?", (agent_id,)).fetchone())

    @router.post("/main-agents/{agent_id}/messages", status_code=202)
    def send_main_agent_message(agent_id: str, payload: MessageCreate):
        with connect() as conn:
            row = conn.execute("SELECT * FROM wb_main_agent WHERE id=?", (agent_id,)).fetchone()
            if not row:
                raise HTTPException(404, "主 Agent 会话不存在")
            agent = dict(row)
            if agent["status"] in ("queued", "running"):
                raise HTTPException(409, "主 Agent 正在处理上一条消息，请等待完成。")
            if not agent["executor_kind"] or not agent["executor_id"]:
                raise HTTPException(409, "请先为主 Agent 选择一个 API 模型或 CLI Harness。")
            requirement = {"repo": agent["repo_root"], "worktree": agent["worktree_path"], "branch": agent["branch"]}
            _validate_bound_workspace(requirement)
            _, _, _, execution_mode = _validate_selection(conn, ExecutorChoice(
                kind=agent["executor_kind"], executor_id=agent["executor_id"], model=agent["model"],
            ))
            agent["execution_mode"] = execution_mode
            if payload.task_type not in TASK_ROUTE_TYPES:
                raise HTTPException(422, "未知任务类型，请刷新任务路由表。")
            catalog = executor_catalog(conn, added_only=True)
            route_result = _resolve_task_route(
                catalog,
                _task_route_map(conn),
                payload.task_type,
                override=(
                    payload.executor_override.model_dump()
                    if payload.executor_override
                    else None
                ),
                current_executor=agent,
                global_modules=_delegation_settings(conn)["modules"],
            )
            message_id = str(uuid4())
            route_message_id = str(uuid4())
            timestamp = now()
            conn.execute(
                """
                INSERT INTO wb_main_agent_message(id, agent_id, role, content, metadata, created)
                VALUES(?,?,?,?,?,?)
                """,
                (
                    message_id,
                    agent_id,
                    "user",
                    payload.content.strip(),
                    json.dumps({
                        "task_type": payload.task_type,
                        "route_message_id": route_message_id,
                    }, ensure_ascii=False),
                    timestamp,
                ),
            )
            conn.execute(
                """
                INSERT INTO wb_main_agent_message(id, agent_id, role, content, metadata, created)
                VALUES(?,?,?,?,?,?)
                """,
                (
                    route_message_id,
                    agent_id,
                    "system",
                    _route_summary_text(route_result),
                    json.dumps({
                        "event": "route",
                        "route": route_result,
                    }, ensure_ascii=False),
                    timestamp,
                ),
            )
            conn.execute(
                """
                UPDATE wb_main_agent
                SET execution_mode=?, status='queued', last_error='', updated=?
                WHERE id=?
                """,
                (execution_mode, timestamp, agent_id),
            )
            conn.commit()
        queue_item = wb_scheduler.enqueue(
            kind="main_agent",
            item_id=agent_id,
            repository_id=agent["repository_id"] or "main-agent",
            runner=lambda: _execute_turn(connect, database, agent_id, message_id, wb_scheduler),
            attempt_id=message_id,
            exclusive_write=False,
            request_id=message_id,
            summary=f"主 Agent：{agent['requirement_title']}",
        )
        with connect() as conn:
            conn.execute(
                "UPDATE wb_main_agent SET queue_id=?, updated=? WHERE id=?",
                (queue_item.get("id") or "", now(), agent_id),
            )
            conn.commit()
            return {
                "message_id": message_id,
                "route_message_id": route_message_id,
                "route": route_result,
                "queue_id": queue_item.get("id") or "",
                "status": "queued",
            }
