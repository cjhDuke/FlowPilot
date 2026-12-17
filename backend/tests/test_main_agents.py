import json
import subprocess
from time import sleep
from uuid import uuid4

from fastapi.testclient import TestClient

import git_tree
import cli_agents
import key_store
import main_agents
import providers
from main import create_app


BASE = "http://127.0.0.1:8131"
WORKBENCH = "/api/workbench"


def git(root, *args):
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def repo_with_worktree(tmp_path, branch="requirement/main-agent-link"):
    root = tmp_path / "repo"
    worktree = tmp_path / "worktree"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "FlowPilot Test")
    git(root, "config", "user.email", "flowpilot@example.test")
    (root / "README.md").write_text("# test\n", encoding="utf-8")
    git(root, "add", "README.md")
    git(root, "commit", "-m", "initial")
    git(root, "worktree", "add", "-b", branch, str(worktree), "main")
    return root, worktree, branch


def service(tmp_path):
    database = tmp_path / "main-agents.sqlite3"
    client = TestClient(create_app(database), base_url=BASE)
    session = client.get(
        "/api/workbench/session",
        headers={"Origin": BASE},
    )
    assert session.status_code == 200
    client.headers.update({
        "Origin": BASE,
        "X-Workbench-Token": session.json()["token"],
    })
    return client, database


def insert_claimed_requirement(client, root, worktree, branch, title="接通主 Agent"):
    with client.app.state.connect() as conn:
        requirement_id = str(uuid4())
        conn.execute(
            """
            INSERT INTO requirement(
                id,title,detail,status,priority,assignee,tags,project_repo,repo,
                branch,worktree,position,created,updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                requirement_id, title, "验证需求、分支和 Worktree 被完整打包。",
                "doing", "high", "tester", json.dumps(["主 Agent", "上下文"], ensure_ascii=False),
                str(root), str(root), branch, str(worktree), 1000,
                "2026-12-17T00:00:00+00:00", "2026-12-17T00:00:00+00:00",
            ),
        )
        conn.commit()
    return requirement_id


def configure_api_executor(client, monkeypatch):
    profile_id = "deepseek-test"
    settings = {
        "activeId": profile_id,
        "profiles": [{
            "id": profile_id,
            "name": "DeepSeek Test",
            "protocol": "openai",
            "base_url": "https://api.deepseek.com",
            "model": "deepseek-test",
            "models": ["deepseek-test", "deepseek-lite"],
            "custom": False,
        }],
    }
    with client.app.state.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO model_settings(id,profiles) VALUES(1,?)",
            (json.dumps(settings, ensure_ascii=False),),
        )
        conn.commit()
    monkeypatch.setattr(
        key_store,
        "list_keys",
        lambda conn: {profile_id: {"token": "fpkey_test", "protocol": "openai", "base_url": "https://api.deepseek.com"}},
    )
    return profile_id


def test_claim_packages_requirement_and_creates_waiting_session(tmp_path, monkeypatch):
    client, _ = service(tmp_path)
    root, worktree, branch = repo_with_worktree(tmp_path)
    card = client.post(
        "/api/kanban",
        json={
            "title": "领取后进入主 Agent",
            "detail": "分支和 Worktree 创建后，不能自动调用模型，只等待用户发送。",
            "project_repo": str(root),
        },
    ).json()

    monkeypatch.setattr(
        git_tree,
        "claim_worktree",
        lambda repo=None, branch="", path="": {
            "repo": str(root),
            "branch": branch,
            "path": str(worktree),
        },
    )
    response = client.post(
        f"/api/kanban/{card['id']}/claim",
        json={"branch": branch, "path": str(worktree)},
    )
    assert response.status_code == 200, response.text
    claimed = response.json()
    assert claimed["status"] == "doing"
    assert claimed["main_agent_id"]
    assert claimed["main_agent_status"] == "needs_selection"

    agent = client.get(f"{WORKBENCH}/main-agents/{claimed['main_agent_id']}").json()
    assert agent["status"] == "needs_selection"
    assert agent["branch"] == branch
    assert agent["worktree_path"] == str(worktree)
    assert agent["messages"] == []
    assert agent["context_packet"]["requirement"]["title"] == "领取后进入主 Agent"
    assert "不能自动调用模型" in agent["context_packet"]["requirement"]["detail"]
    assert agent["context_packet"]["workspace"]["branch"] == branch

    repeated = main_agents.ensure_for_requirement(client.app.state.connect, card["id"])
    assert repeated["id"] == claimed["main_agent_id"]
    with client.app.state.connect() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM wb_main_agent WHERE requirement_id=?",
            (card["id"],),
        ).fetchone()[0]
    assert count == 1


def test_api_main_agent_receives_requirement_workspace_and_executor_roles(tmp_path, monkeypatch):
    client, _ = service(tmp_path)
    root, worktree, branch = repo_with_worktree(tmp_path)
    requirement_id = insert_claimed_requirement(client, root, worktree, branch)
    agent = client.post(f"{WORKBENCH}/main-agents/from-requirement/{requirement_id}").json()
    profile_id = configure_api_executor(client, monkeypatch)

    rulebook_before_add = client.get(f"{WORKBENCH}/main-agent-rules").json()
    assert rulebook_before_add["api"] == []
    assert rulebook_before_add["cli"] == []
    assert any(item["id"] == profile_id for item in rulebook_before_add["candidates"]["api"])
    assert client.get(f"{WORKBENCH}/main-agents/executors").json() == {"api": [], "cli": []}

    configured_api = client.put(
        f"{WORKBENCH}/main-agent-rules/api/{profile_id}",
        json={
            "enabled": True,
            "source": "DeepSeek",
            "billing": "api",
            "strengths": "需求拆解与文本审查",
            "limitations": "不能直接修改工作区",
            "aesthetic": 7,
            "cost": 6,
            "intelligence": 8,
            "responsibilities": ["规划", "审查"],
            "main_mode": "readonly",
        },
    )
    assert configured_api.status_code == 200, configured_api.text
    assert configured_api.json()["added"] is True
    assert configured_api.json()["source"] == "DeepSeek"

    catalog = client.get(f"{WORKBENCH}/main-agents/executors").json()
    api_item = next(item for item in catalog["api"] if item["id"] == profile_id)
    assert api_item["available"] is True
    assert "deepseek-test" in api_item["models"]
    assert api_item["workspace_access"]["ready"] is False
    assert "统一项目文件夹工具尚未实现" in api_item["workspace_access"]["reason"]
    assert catalog["cli"] == [], "未手动加入的 CLI 不应出现在主 Agent 选择区"

    selected = client.put(
        f"{WORKBENCH}/main-agents/{agent['id']}/executor",
        json={"kind": "api", "executor_id": profile_id, "model": "deepseek-lite"},
    )
    assert selected.status_code == 200, selected.text
    assert selected.json()["status"] == "waiting"
    assert selected.json()["model"] == "deepseek-lite"

    saved_rules = client.put(
        f"{WORKBENCH}/main-agent-rules/settings",
        json={"modules": [
            {"id": "workspace_scope", "enabled": False},
            {"id": "visual_threshold", "enabled": True, "min_score": 8},
        ]},
    )
    assert saved_rules.status_code == 200, saved_rules.text
    visual_module = next(
        item for item in saved_rules.json()["modules"] if item["id"] == "visual_threshold"
    )
    assert visual_module["min_score"] == 8
    saved_cli = client.put(
        f"{WORKBENCH}/main-agent-rules/cli/codex",
        json={
            "enabled": True,
            "source": "OpenAI",
            "billing": "membership",
            "strengths": "复杂代码修改与定位",
            "limitations": "不擅长纯视觉判断",
            "aesthetic": 6,
            "cost": 4,
            "intelligence": 9,
            "responsibilities": ["主实现", "复杂问题修复"],
            "main_mode": "readonly",
        },
    )
    assert saved_cli.status_code == 200, saved_cli.text
    assert saved_cli.json()["billing"] == "membership"
    assert saved_cli.json()["main_mode"] == "readonly"
    assert saved_cli.json()["source"] == "OpenAI"
    rulebook = client.get(f"{WORKBENCH}/main-agent-rules").json()
    assert "审美评分不低于 8" in rulebook["settings"]["delegation_rules"]
    assert "只读任务使用只读模式" not in rulebook["settings"]["delegation_rules"]
    codex_rule = next(item for item in rulebook["cli"] if item["id"] == "codex")
    assert codex_rule["strengths"] == "复杂代码修改与定位"
    assert codex_rule["intelligence"] == 9
    assert codex_rule["invocation"]["readonly"]
    assert codex_rule["invocation"]["write"]
    assert codex_rule["workspace_access"]["ready"] is True
    assert rulebook["tools"][0]["id"] == "project_workspace"
    assert rulebook["tools"][0]["status"] == "not_implemented"
    assert len(rulebook["tools"][0]["requirements"]) >= 6
    route_saved = client.put(
        f"{WORKBENCH}/main-agent-routes/independent_review",
        json={
            "permission": "readonly",
            "preferred": {"kind": "cli", "executor_id": "codex"},
            "fallbacks": [],
            "hard_conditions": {
                "worktree_access": False,
                "source_differs": True,
                "min_aesthetic": None,
            },
            "expected_output": "问题清单",
        },
    )
    assert route_saved.status_code == 200, route_saved.text

    captured = []
    connection = providers.Connection(
        protocol="openai",
        base_url="https://api.deepseek.com",
        model="deepseek-lite",
    )
    monkeypatch.setattr(
        main_agents,
        "_resolve_api_executor",
        lambda conn, agent_row: (connection, "ephemeral-key"),
    )

    def complete(conn, api_key, messages, max_tokens, **options):
        captured.append((conn, api_key, messages, max_tokens))
        return {
            "choices": [{"message": {"content": "已收到需求包，建议先调研后实现。"}}],
            "usage": {"total_tokens": 321},
        }

    monkeypatch.setattr(providers, "complete", complete)
    sent = client.post(
        f"{WORKBENCH}/main-agents/{agent['id']}/messages",
        json={
            "content": "独立审查当前实现，不要直接提交。",
            "task_type": "independent_review",
        },
    )
    assert sent.status_code == 202, sent.text

    detail = None
    for _ in range(120):
        detail = client.get(f"{WORKBENCH}/main-agents/{agent['id']}").json()
        if detail["status"] == "waiting" and any(
            item["role"] == "assistant" for item in detail["messages"]
        ):
            break
        sleep(.05)
    assert detail
    assistant_message = next(
        item for item in reversed(detail["messages"]) if item["role"] == "assistant"
    )
    assert assistant_message["content"].startswith("已收到需求包")
    route_message = next(
        item for item in detail["messages"]
        if item["metadata"].get("event") == "route"
    )
    route = route_message["metadata"]["route"]
    assert route["task_type"] == "independent_review"
    assert route["selected"]["name"] == "Codex CLI"
    assert route["selection_source"] == "preferred"
    assert route["delegate_enabled"] is False

    connection_arg, api_key, messages, max_tokens = captured[0]
    assert connection_arg.model == "deepseek-lite"
    assert api_key == "ephemeral-key"
    assert max_tokens == 4096
    system = messages[0]["content"]
    assert "接通主 Agent" in system
    assert str(worktree) in system
    assert branch in system
    assert "任务路由表" in system
    assert "本次路由（系统按固定规则计算）" in system
    assert "可选执行器能力" in system
    assert "选用执行器：Codex CLI" in system
    assert "来源：DeepSeek" in system
    assert "来源：OpenAI" in system
    assert "尚未启用 delegate_task" in system
    assert "现有执行器" not in system
    assert "模型 API 推理" in system
    assert "CLI Harness" in system
    assert "模型 API 没有终端工具" in system
    assert "用户可见页面优先选择审美评分不低于 8" in system
    assert "只读任务使用只读模式" not in system
    assert "需求拆解与文本审查" in system
    assert "复杂代码修改与定位" in system
    assert "不擅长纯视觉判断" in system
    assert "计费：membership" in system
    assert messages[-1] == {
        "role": "user",
        "content": "独立审查当前实现，不要直接提交。",
    }


def test_rulebook_is_opt_in_and_blocks_removing_a_selected_executor(tmp_path, monkeypatch):
    client, _ = service(tmp_path)
    root, worktree, branch = repo_with_worktree(tmp_path)
    requirement_id = insert_claimed_requirement(client, root, worktree, branch)
    agent = client.post(f"{WORKBENCH}/main-agents/from-requirement/{requirement_id}").json()
    profile_id = configure_api_executor(client, monkeypatch)
    payload = {
        "enabled": True,
        "billing": "api",
        "strengths": "需求拆解",
        "limitations": "不能直接修改工作区",
        "aesthetic": None,
        "cost": 6,
        "intelligence": 8,
        "responsibilities": ["规划"],
        "main_mode": "readonly",
    }

    missing = client.put(
        f"{WORKBENCH}/main-agents/{agent['id']}/executor",
        json={"kind": "api", "executor_id": profile_id, "model": "deepseek-test"},
    )
    assert missing.status_code == 409
    assert "尚未加入" in missing.json()["detail"]

    added = client.put(f"{WORKBENCH}/main-agent-rules/api/{profile_id}", json=payload)
    assert added.status_code == 200, added.text
    listed = client.get(f"{WORKBENCH}/main-agents/executors").json()
    assert [item["id"] for item in listed["api"]] == [profile_id]
    assert listed["cli"] == []

    removed = client.delete(f"{WORKBENCH}/main-agent-rules/api/{profile_id}")
    assert removed.status_code == 200, removed.text
    assert client.get(f"{WORKBENCH}/main-agents/executors").json() == {"api": [], "cli": []}
    candidates = client.get(f"{WORKBENCH}/main-agent-rules").json()["candidates"]
    assert any(item["id"] == profile_id for item in candidates["api"])

    assert client.put(
        f"{WORKBENCH}/main-agent-rules/api/{profile_id}",
        json=payload,
    ).status_code == 200
    selected = client.put(
        f"{WORKBENCH}/main-agents/{agent['id']}/executor",
        json={"kind": "api", "executor_id": profile_id, "model": "deepseek-test"},
    )
    assert selected.status_code == 200, selected.text

    blocked = client.delete(f"{WORKBENCH}/main-agent-rules/api/{profile_id}")
    assert blocked.status_code == 409
    assert "仍被主 Agent 会话选用" in blocked.json()["detail"]


def test_delegation_rules_are_stored_as_modules(tmp_path):
    client, _ = service(tmp_path)
    saved = client.put(
        f"{WORKBENCH}/main-agent-rules/settings",
        json={"modules": [
            {"id": "workspace_scope", "enabled": True},
            {"id": "cross_review", "enabled": False},
            {"id": "visual_threshold", "enabled": True, "min_score": 9},
            {"id": "cost_difficulty", "enabled": False},
            {"id": "failure_retry", "enabled": True},
        ]},
    )
    assert saved.status_code == 200, saved.text
    settings = saved.json()
    modules = {item["id"]: item for item in settings["modules"]}
    assert modules["cross_review"]["enabled"] is False
    assert modules["visual_threshold"]["min_score"] == 9
    assert "审美评分不低于 9" in settings["delegation_rules"]
    assert "几个审查报告冲突时" not in settings["delegation_rules"]
    assert "不重复调用同一失败命令" in settings["delegation_rules"]

    reloaded = client.get(f"{WORKBENCH}/main-agent-rules").json()["settings"]
    assert reloaded["modules"] == settings["modules"]


def test_task_routes_filter_hard_conditions_and_keep_fallback_order(tmp_path, monkeypatch):
    client, _ = service(tmp_path)
    profile_id = configure_api_executor(client, monkeypatch)

    def fake_cli(executor_id, name):
        return {
            "id": executor_id,
            "name": name,
            "binary": executor_id,
            "installed": True,
            "custom": True,
            "version": "1.0",
            "description": f"{name} test harness",
            "args_template": ["--write", "{prompt}"],
            "readonly_args": ["--readonly", "{prompt}"],
            "profile": {
                "enabled": True,
                "preferred_roles": ["coding"],
                "strengths": {"coding": 8},
                "model_override": "",
            },
        }

    monkeypatch.setattr(
        cli_agents,
        "list_agents",
        lambda conn=None, probe_versions=False: [
            fake_cli("fake-anthropic", "Anthropic Harness"),
            fake_cli("fake-openai", "OpenAI Harness"),
        ],
    )
    settings = [
        (
            "api", profile_id,
            {"source": "DeepSeek", "aesthetic": 6, "cost": 2, "intelligence": 7,
             "main_mode": "readonly"},
        ),
        (
            "cli", "fake-anthropic",
            {"source": "Anthropic", "aesthetic": 8, "cost": 6, "intelligence": 8,
             "main_mode": "code"},
        ),
        (
            "cli", "fake-openai",
            {"source": "OpenAI", "aesthetic": 5, "cost": 2, "intelligence": 9,
             "main_mode": "code"},
        ),
    ]
    for kind, executor_id, values in settings:
        response = client.put(
            f"{WORKBENCH}/main-agent-rules/{kind}/{executor_id}",
            json={
                "enabled": True,
                "billing": "api" if kind == "api" else "membership",
                "strengths": "测试能力",
                "limitations": "",
                "responsibilities": [],
                **values,
            },
        )
        assert response.status_code == 200, response.text

    routebook = client.get(f"{WORKBENCH}/main-agent-rules").json()
    assert len(routebook["routes"]) == 6
    assert {item["task_type"] for item in routebook["routes"]} == main_agents.TASK_ROUTE_TYPES
    api_workspace_route = client.put(
        f"{WORKBENCH}/main-agent-routes/implementation_general",
        json={
            "permission": "code",
            "preferred": {"kind": "api", "executor_id": profile_id},
            "fallbacks": [],
            "hard_conditions": {
                "worktree_access": True,
                "source_differs": False,
                "min_aesthetic": None,
            },
            "expected_output": "代码与测试结果",
        },
    )
    assert api_workspace_route.status_code == 200, api_workspace_route.text
    with client.app.state.connect() as conn:
        api_unavailable = main_agents._resolve_task_route(
            main_agents.executor_catalog(conn, added_only=True),
            main_agents._task_route_map(conn),
            "implementation_general",
            current_executor={"executor_kind": "api", "executor_id": profile_id},
        )
    assert api_unavailable["selected"] is None
    assert any(
        "统一项目文件夹工具尚未实现" in item["reason"]
        for item in api_unavailable["skipped"]
    )

    frontend_route = client.put(
        f"{WORKBENCH}/main-agent-routes/frontend_visual",
        json={
            "permission": "code",
            "preferred": {"kind": "cli", "executor_id": "fake-openai"},
            "fallbacks": [{"kind": "cli", "executor_id": "fake-anthropic"}],
            "hard_conditions": {
                "worktree_access": True,
                "source_differs": False,
                "min_aesthetic": 7,
            },
            "expected_output": "页面与验证结果",
        },
    )
    assert frontend_route.status_code == 200, frontend_route.text
    review_route = client.put(
        f"{WORKBENCH}/main-agent-routes/independent_review",
        json={
            "permission": "readonly",
            "preferred": {"kind": "api", "executor_id": profile_id},
            "fallbacks": [{"kind": "cli", "executor_id": "fake-anthropic"}],
            "hard_conditions": {
                "worktree_access": False,
                "source_differs": True,
                "min_aesthetic": None,
            },
            "expected_output": "问题清单",
        },
    )
    assert review_route.status_code == 200, review_route.text

    with client.app.state.connect() as conn:
        catalog = main_agents.executor_catalog(conn, added_only=True)
        routes = main_agents._task_route_map(conn)
        current = {"executor_kind": "api", "executor_id": profile_id}
        frontend = main_agents._resolve_task_route(
            catalog, routes, "frontend_visual", current_executor=current,
        )
        review = main_agents._resolve_task_route(
            catalog, routes, "independent_review", current_executor=current,
        )
        explicit = main_agents._resolve_task_route(
            catalog,
            routes,
            "frontend_visual",
            override={"kind": "cli", "executor_id": "fake-anthropic"},
            current_executor=current,
        )
        global_limited = main_agents._resolve_task_route(
            catalog,
            routes,
            "frontend_visual",
            current_executor=current,
            global_modules=[{
                "id": "visual_threshold",
                "enabled": True,
                "min_score": 9,
            }],
        )

    assert frontend["selected"]["id"] == "fake-anthropic"
    assert frontend["selection_source"] == "fallback"
    assert any("审美评分未达到 7" in item["reason"] for item in frontend["skipped"])
    assert review["selected"]["id"] == "fake-anthropic"
    assert review["selection_source"] == "fallback"
    assert any("来源与当前实现者相同" in item["reason"] for item in review["skipped"])
    assert explicit["selected"]["id"] == "fake-anthropic"
    assert explicit["selection_source"] == "explicit"
    assert global_limited["selected"] is None

    no_silent_switch = client.put(
        f"{WORKBENCH}/main-agent-routes/frontend_visual",
        json={
            "permission": "code",
            "preferred": {"kind": "cli", "executor_id": "fake-openai"},
            "fallbacks": [],
            "hard_conditions": {
                "worktree_access": True,
                "source_differs": False,
                "min_aesthetic": 7,
            },
            "expected_output": "页面与验证结果",
        },
    )
    assert no_silent_switch.status_code == 200, no_silent_switch.text
    with client.app.state.connect() as conn:
        unresolved = main_agents._resolve_task_route(
            main_agents.executor_catalog(conn, added_only=True),
            main_agents._task_route_map(conn),
            "frontend_visual",
            current_executor=current,
        )
    assert unresolved["selected"] is None
    assert "不要擅自改选" in unresolved["reason"]

    blocked = client.delete(f"{WORKBENCH}/main-agent-rules/cli/fake-anthropic")
    assert blocked.status_code == 409
    assert "仍被任务路由引用" in blocked.json()["detail"]

    invalid = client.put(
        f"{WORKBENCH}/main-agent-routes/requirement_planning",
        json={
            "permission": "readonly",
            "preferred": {"kind": "cli", "executor_id": "missing"},
            "fallbacks": [],
            "hard_conditions": {},
            "expected_output": "方案与任务拆分",
        },
    )
    assert invalid.status_code == 422


def test_sync_claimed_requirements_is_visible_for_existing_cards(tmp_path):
    client, _ = service(tmp_path)
    root, worktree, branch = repo_with_worktree(tmp_path)
    requirement_id = insert_claimed_requirement(
        client, root, worktree, branch, title="此前已经领取的需求",
    )
    synced = client.post(f"{WORKBENCH}/main-agents/sync")
    assert synced.status_code == 200, synced.text
    assert synced.json()["errors"] == []
    item = next(item for item in synced.json()["items"] if item["requirement_id"] == requirement_id)
    listed = client.get(f"{WORKBENCH}/main-agents").json()["items"]
    assert any(entry["id"] == item["id"] for entry in listed)


def test_cli_rule_controls_main_agent_execution_mode(tmp_path, monkeypatch):
    client, _ = service(tmp_path)
    root, worktree, branch = repo_with_worktree(tmp_path)
    requirement_id = insert_claimed_requirement(client, root, worktree, branch)
    agent = client.post(f"{WORKBENCH}/main-agents/from-requirement/{requirement_id}").json()

    monkeypatch.setattr(
        cli_agents,
        "list_agents",
        lambda conn=None, probe_versions=False: [{
            "id": "fake-harness",
            "name": "Fake Harness",
            "binary": "fake-harness",
            "installed": True,
            "custom": False,
            "version": "1.0",
            "description": "测试用 CLI",
            "args_template": ["--write", "{prompt}"],
            "readonly_args": ["--readonly", "{prompt}"],
            "profile": {
                "enabled": True,
                "preferred_roles": ["review"],
                "strengths": {"review": 5},
                "model_override": "",
            },
        }],
    )
    configured = client.put(
        f"{WORKBENCH}/main-agent-rules/cli/fake-harness",
        json={
            "enabled": True,
            "billing": "membership",
            "strengths": "独立代码审查",
            "limitations": "不做视觉实现",
            "aesthetic": 4,
            "cost": 3,
            "intelligence": 8,
            "responsibilities": ["审查"],
            "main_mode": "readonly",
        },
    )
    assert configured.status_code == 200, configured.text
    assert configured.json()["invocation"]["readonly"].endswith("--readonly <任务说明>")
    assert configured.json()["invocation"]["write"].endswith("--write <任务说明>")

    selected = client.put(
        f"{WORKBENCH}/main-agents/{agent['id']}/executor",
        json={"kind": "cli", "executor_id": "fake-harness", "model": ""},
    )
    assert selected.status_code == 200, selected.text
    assert selected.json()["execution_mode"] == "readonly"

    calls = []

    def execute(executor, prompt, cwd, timeout=300, conn=None, *, mode="code", **kwargs):
        calls.append({
            "executor": executor,
            "prompt": prompt,
            "cwd": cwd,
            "mode": mode,
        })
        return {"stdout": "审查完成", "stderr": "", "exit_code": 0, "ok": True}

    monkeypatch.setattr(cli_agents, "execute_cli_agent", execute)
    sent = client.post(
        f"{WORKBENCH}/main-agents/{agent['id']}/messages",
        json={"content": "审查当前需求涉及的文件。"},
    )
    assert sent.status_code == 202, sent.text
    detail = None
    for _ in range(120):
        detail = client.get(f"{WORKBENCH}/main-agents/{agent['id']}").json()
        if detail["status"] == "waiting" and len(detail["messages"]) >= 2:
            break
        sleep(.05)
    assert detail and detail["messages"][-1]["content"] == "审查完成"
    assert calls[0]["executor"] == "fake-harness"
    assert calls[0]["mode"] == "readonly"
    assert calls[0]["cwd"] == str(worktree)
    assert "独立代码审查" in calls[0]["prompt"]
    assert "不做视觉实现" in calls[0]["prompt"]
