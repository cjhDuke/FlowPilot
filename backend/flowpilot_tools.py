"""Role-aware FlowPilot tool registry shared by main and conflict agents."""
from __future__ import annotations

ROLE_MAIN = "main"
ROLE_CONFLICT = "conflict"
ROLES = (ROLE_MAIN, ROLE_CONFLICT)

CONFLICT_PARENT_PREFIX = "conflict:"
CONFLICT_DELIVERY_EVENT_PREFIX = "conflict-delivery-request:"
DELIVERY_REQUEST_MARKER = "<<<FLOWPILOT_REQUEST_DELIVERY>>>"

DELEGATION_TOOL_NAMES = (
    "delegate_task",
    "wait_tasks",
    "list_tasks",
    "update_context_notes",
    "read_attachment",
)
DELIVERY_TOOL_NAME = "request_delivery"
ROLE_TOOL_NAMES = {
    ROLE_MAIN: DELEGATION_TOOL_NAMES,
    ROLE_CONFLICT: (*DELEGATION_TOOL_NAMES, DELIVERY_TOOL_NAME),
}

# FlowPilot routes collaboration through its own tools; Codex built-ins stay off.
CODEX_DISABLED_FEATURES = (
    "multi_agent",
    "multi_agent_v2",
    "in_app_browser",
    "apps",
    "plugins",
    "hooks",
    "memories",
    "sleep_tool",
    "incremental_tools",
    "incremental_tools_legacy",
)
CODEX_MULTI_AGENT_FEATURES = ("multi_agent", "multi_agent_v2")


def role_for_agent_id(agent_id: object) -> str:
    value = str(agent_id or "")
    if value.startswith(CONFLICT_PARENT_PREFIX):
        return ROLE_CONFLICT
    return ROLE_MAIN


def role_for_agent(agent: dict | None) -> str:
    if not isinstance(agent, dict):
        return ROLE_MAIN
    if str(agent.get("agent_kind") or "") == ROLE_CONFLICT:
        return ROLE_CONFLICT
    return role_for_agent_id(agent.get("id"))


def role_tool_names(role: str = ROLE_MAIN) -> tuple[str, ...]:
    return ROLE_TOOL_NAMES.get(role, ROLE_TOOL_NAMES[ROLE_MAIN])


def role_allows_tool(role: str, name: str) -> bool:
    return str(name or "") in role_tool_names(role)


def _openai_tools_for_role(role: str) -> list[dict]:
    import main_agents

    allowed = set(role_tool_names(role))
    tools = [
        item for item in main_agents._delegation_tools()
        if str((item.get("function") or {}).get("name") or "") in allowed
    ]
    if DELIVERY_TOOL_NAME in allowed:
        tools.append(main_agents._conflict_delivery_tool())
    return tools


def tools_for_role(role: str = ROLE_MAIN) -> list[dict]:
    """Return OpenAI-style function tools available to the given role."""
    return _openai_tools_for_role(role)


def mcp_tools_for_role(role: str = ROLE_MAIN) -> list[dict]:
    """Return MCP tools/list entries for the given role."""
    result = []
    for item in _openai_tools_for_role(role):
        function = item.get("function") or {}
        name = str(function.get("name") or "")
        if not name:
            continue
        result.append({
            "name": name,
            "description": str(function.get("description") or ""),
            "inputSchema": function.get("parameters") or {
                "type": "object",
                "properties": {},
            },
        })
    return result


def tool_names_for_role(role: str = ROLE_MAIN) -> tuple[str, ...]:
    return tuple(str(item.get("name") or "") for item in mcp_tools_for_role(role))


def forbidden_tool_message(role: str, name: str) -> str:
    if name == DELIVERY_TOOL_NAME and role != ROLE_CONFLICT:
        return "只有冲突处理 Agent 可以请求交付验收。"
    return f"当前角色（{role}）不可调用工具：{name}"
