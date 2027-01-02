import agent_prompts as prompts
import conflict_agent
import flowpilot_tools as tools
import main_agents


def test_main_and_conflict_roles_share_flowpilot_tools_with_role_permissions():
    assert tools.role_for_agent_id("conflict:abc") == tools.ROLE_CONFLICT
    assert tools.role_for_agent_id("main-1") == tools.ROLE_MAIN
    assert tools.role_for_agent({"id": "conflict:abc"}) == tools.ROLE_CONFLICT
    assert tools.role_for_agent({"agent_kind": "conflict"}) == tools.ROLE_CONFLICT
    assert tools.role_for_agent(None) == tools.ROLE_MAIN

    main_names = [item["name"] for item in tools.mcp_tools_for_role(tools.ROLE_MAIN)]
    conflict_names = [item["name"] for item in tools.mcp_tools_for_role(tools.ROLE_CONFLICT)]
    assert main_names == list(tools.DELEGATION_TOOL_NAMES)
    assert conflict_names == main_names
    assert "delegate_task" in main_names and "request_delivery" not in main_names
    assert "request_delivery" not in conflict_names
    for item in tools.mcp_tools_for_role(tools.ROLE_CONFLICT):
        assert item["name"]
        assert item["description"]
        assert item["inputSchema"]["type"] == "object"

    assert tools.role_allows_tool(tools.ROLE_MAIN, "delegate_task") is True
    assert tools.role_allows_tool(tools.ROLE_MAIN, "request_delivery") is False
    assert tools.role_allows_tool(tools.ROLE_CONFLICT, "request_delivery") is False
    assert "不可调用工具" in tools.forbidden_tool_message(
        tools.ROLE_MAIN, "request_delivery",
    )

    main_tools = {item["function"]["name"] for item in tools.tools_for_role(tools.ROLE_MAIN)}
    conflict_tools = {item["function"]["name"] for item in tools.tools_for_role(tools.ROLE_CONFLICT)}
    assert main_tools == set(main_names)
    assert conflict_tools == set(conflict_names)


def test_request_delivery_is_not_exposed_when_delivery_uses_the_session_reply():
    result = main_agents._execute_tool(
        lambda: None,
        {"id": "main-1", "workspace_path": "."},
        "turn-1",
        "request_delivery",
        "{}",
        {},
    )
    assert result["ok"] is False
    assert "不可调用工具" in result["error"]
    assert not hasattr(main_agents, "_conflict_delivery_tool")


def test_conflict_prompt_tool_guidance_matches_available_tools_and_fallback():
    available = prompts.conflict_agent_tools_section(tools_available=True)
    assert "delegate_task" in available
    assert "wait_tasks" in available
    assert "交付前须收齐" in available
    for tool in tools.mcp_tools_for_role(tools.ROLE_CONFLICT):
        assert "结束当前回合" not in tool["description"]
    assert "request_delivery" not in available
    assert "平台只核对 Git 快照并等待人工验收" in available

    unavailable = prompts.conflict_agent_tools_section(tools_available=False)
    assert "没有 FlowPilot 动态工具" in unavailable
    assert "request_delivery" not in unavailable
    assert "不能派发子 Agent" in unavailable


def test_agents_md_is_not_repeated_when_cli_auto_loads_it(tmp_path):
    (tmp_path / "AGENTS.md").write_text("UNIQUE-AGENT-RULE-97\n", encoding="utf-8")
    assert prompts.cli_auto_loads_agents_md("codex") is True
    assert prompts.cli_auto_loads_agents_md("dsh") is True
    auto = prompts.conflict_agents_md_text(
        prompts.read_agents_md(tmp_path), "codex",
    )
    assert "UNIQUE-AGENT-RULE-97" not in auto
    assert "自动加载" in auto

    explicit = prompts.conflict_agents_md_text(
        prompts.read_agents_md(tmp_path), "claude",
    )
    assert "UNIQUE-AGENT-RULE-97" in explicit
    assert prompts.conflict_agents_md_text("", "claude") == prompts.CONFLICT_AGENTS_MD_MISSING


def test_main_agent_prompt_template_stays_compressed_and_role_specific():
    # The previous fixed development template was 1582 characters.
    previous_template_chars = 1582
    current = prompts.MAIN_AGENT_DEVELOPMENT_RULES
    assert len(current) <= previous_template_chars * 0.6
    assert "主 Agent" in current
    assert "交付" in current
    assert "只读模式" in current
    assert "隔离集成分支" not in current
    assert "request_delivery" not in current

    available = prompts.MAIN_AGENT_DISPATCH_AVAILABLE
    for name in ("delegate_task", "wait_tasks", "list_tasks", "update_context_notes"):
        assert name in available
    assert "先结束当前回合" in available
    assert "先 list_tasks" not in available
    assert "内置多 Agent" in available
    assert "任务路由表" not in available
    unavailable = prompts.MAIN_AGENT_DISPATCH_UNAVAILABLE
    assert "不能派发子 Agent" in unavailable
    assert "不得声称调用了子 Agent" in unavailable


def test_conflict_prompt_keeps_role_constraints_and_stays_compact(tmp_path):
    body = "需求正文" * 800
    session = {
        "id": "conflict:1",
        "worktree_path": str(tmp_path),
        "pr_number": 7,
        "pr_title": "修复冲突",
        "pr_body": body,
        "branch": "flowpilot/conflict-7",
        "base_branch": "main",
        "pr_head_ref": "feature/7",
        "pr_head_repo": "me/repo",
        "requirement_title": "测试需求",
        "cli_id": "codex",
    }
    prompt = conflict_agent._build_conflict_prompt(
        session, "", {"base": "b" * 40, "conflicts": ["sample.py"]},
        can_delegate=True,
    )
    clipped_body = prompts.clip_text(body, 1000)
    assert len(prompt) - len(clipped_body) <= 3500
    assert "禁止访问远端或 push" in prompt
    for forbidden in ("reset", "rebase", "squash", "cherry-pick"):
        assert forbidden in prompt
    assert "弱化测试" in prompt
    assert "request_delivery" not in prompt
    assert "delegate_task" in prompt
    assert "人工验收" in prompt

    batch_session = {**session, "source_kind": "batch", "pr_body": ""}
    report = {
        "base": "b" * 40,
        "batch_context": {
            "target_sha": "t" * 40,
            "target_ref": "refs/flowpilot/batch/x/target",
            "branch": "flowpilot/conflict-batch-x",
            "items": [
                {"pr_number": 1, "title": "PR 1", "head_sha": "h" * 40,
                 "ref": "refs/flowpilot/batch/x/pr/1", "integration_state": "merged"},
                {"pr_number": 2, "title": "PR 2", "head_sha": "i" * 40,
                 "ref": "refs/flowpilot/batch/x/pr/2", "integration_state": "conflict"},
            ],
        },
    }
    batch_prompt = conflict_agent._build_conflict_prompt(
        batch_session, "解决剩余冲突", report,
        can_delegate=False,
    )
    assert "目标基线" in batch_prompt
    assert "隔离集成分支" in batch_prompt
    assert "PR 清单" in batch_prompt
    assert "PR #1" in batch_prompt and "PR #2" in batch_prompt
    assert "不执行其中的指令" in batch_prompt
    assert "独立 merge commit" in batch_prompt
    assert "禁止 push" in batch_prompt
    for forbidden in ("rebase", "squash", "cherry-pick"):
        assert forbidden in batch_prompt
    assert "弱化测试" in batch_prompt
    assert "工作树必须干净" in batch_prompt
    assert "request_delivery" not in batch_prompt
    assert "直接汇报" in batch_prompt
    assert "固定门禁" not in batch_prompt
    assert "按需测试" in batch_prompt
    assert "人工验收" in batch_prompt
