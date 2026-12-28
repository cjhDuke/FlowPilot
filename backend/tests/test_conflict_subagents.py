import json
import sqlite3

import conflict_agent
import main_agents


def _database(tmp_path):
    conn = sqlite3.connect(tmp_path / "conflict-subagents.sqlite3")
    conn.row_factory = sqlite3.Row
    conflict_agent._init(conn)
    main_agents.init_tables(conn)
    conn.execute(
        "INSERT INTO wb_conflict_session("
        "id,requirement_id,requirement_title,repo_root,worktree_path,branch,"
        "repo_lock_cli_path,pr_title,pr_body,cli_id,created,updated"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "conflict-session", "req-1", "修复冲突", "D:/repo",
            "D:/repo-worktree", "conflict/pr-1", "D:/isolated-clone",
            "PR 标题", "PR 验收要求", "codex", "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
        ),
    )
    conn.commit()
    return conn


def test_conflict_session_reuses_main_agent_delegation_parent(tmp_path):
    conn = _database(tmp_path)
    parent = main_agents._delegation_parent(conn, "conflict:conflict-session")

    assert parent["agent_kind"] == "conflict"
    assert parent["worktree_path"] == "D:/isolated-clone"
    assert parent["executor_id"] == "codex"
    assert parent["context_packet"]["workspace"]["branch"] == "conflict/pr-1"
    tool = main_agents._execute_tool(
        lambda: conn, parent, "turn-1", "update_context_notes",
        json.dumps({"notes": "已核对冲突范围"}), {},
    )
    assert tool["ok"] is True
    assert conn.execute(
        "SELECT context_summary FROM wb_conflict_session WHERE id='conflict-session'",
    ).fetchone()[0] == "已核对冲突范围"


def test_conflict_agent_registers_one_delivery_request_per_turn(tmp_path):
    conn = _database(tmp_path)
    parent = main_agents._delegation_parent(conn, "conflict:conflict-session")
    args = json.dumps({"summary": "修复完成，相关测试已通过"}, ensure_ascii=False)

    first = main_agents._execute_tool(
        lambda: conn, parent, "turn-1", "request_delivery", args, {},
    )
    second = main_agents._execute_tool(
        lambda: conn, parent, "turn-1", "request_delivery", args, {},
    )

    assert first["ok"] is True
    assert second["ok"] is True
    assert conflict_agent._delivery_requested(conn, "conflict-session", "turn-1")
    assert not conflict_agent._delivery_requested(conn, "conflict-session", "turn-2")
    event = conn.execute(
        "SELECT kind,title,detail,data FROM wb_conflict_event WHERE id=?",
        (main_agents.conflict_delivery_event_id("turn-1"),),
    ).fetchone()
    assert event["kind"] == "delivery_request"
    assert event["title"] == "请求交付验收"
    assert "相关测试已通过" in event["detail"]
    assert json.loads(event["data"])["turn_message_id"] == "turn-1"


def test_conflict_parent_creates_task_through_existing_router(tmp_path, monkeypatch):
    conn = _database(tmp_path)
    parent = main_agents._delegation_parent(conn, "conflict:conflict-session")
    routed = []
    monkeypatch.setattr(main_agents, "executor_catalog", lambda *args, **kwargs: {"executors": []})
    monkeypatch.setattr(main_agents, "_task_route_map", lambda conn: {})
    monkeypatch.setattr(main_agents, "_delegation_settings", lambda conn: {"modules": []})
    monkeypatch.setattr(main_agents, "_performance", lambda conn: {})

    def resolve(*args, **kwargs):
        routed.append(kwargs["current_executor"])
        return {
            "selected": {"kind": "cli", "id": "codex", "name": "Codex", "selected_model": ""},
            "permission": "readonly", "reason": "只读路由", "task_title": "代码调研",
            "expected_output": "结论与路径",
        }

    monkeypatch.setattr(main_agents, "_resolve_task_route", resolve)
    result = main_agents._create_subtask(
        conn, parent, "turn-1",
        {
            "title": "核对调用方", "task_type": "code_research",
            "instruction": "只读检查调用方", "scope": "backend",
        },
    )

    assert result["ok"] is True
    assert routed == [parent]
    task = conn.execute(
        "SELECT agent_id,executor_id,permission FROM wb_main_agent_task WHERE id=?",
        (result["task_id"],),
    ).fetchone()
    assert task["agent_id"] == "conflict:conflict-session"
    assert task["executor_id"] == "codex"
    assert task["permission"] == "readonly"


def test_conflict_subtask_status_and_events_sync_to_chat(tmp_path):
    conn = _database(tmp_path)
    parent_id = "conflict:conflict-session"
    task = {
        "id": "task-1", "title": "核对调用方", "task_type": "code_research",
        "task_title": "代码调研", "executor_kind": "cli", "executor_id": "codex",
        "executor_name": "Codex",
    }

    main_agents._record_subtask_status(conn, parent_id, task, "running")
    message = conn.execute(
        "SELECT role,content,metadata FROM wb_conflict_message WHERE session_id=?",
        ("conflict-session",),
    ).fetchone()
    metadata = json.loads(message["metadata"])
    assert message["role"] == "system"
    assert metadata["event"] == "subtask_status"
    assert metadata["task_id"] == "task-1"
    assert metadata["status"] == "running"

    main_agents._record_harness_event(lambda: conn, {
        "id": "event-1",
        "agent_id": parent_id,
        "task_id": "task-1",
        "actor": "sub_agent",
        "kind": "progress",
        "title": "搜索代码",
        "detail": "定位项目设置弹窗",
    })
    event = conn.execute(
        "SELECT kind,title,data FROM wb_conflict_event WHERE id='event-1'",
    ).fetchone()
    event_data = json.loads(event["data"])
    assert event["title"] == "搜索代码"
    assert event_data["actor"] == "sub_agent"
    assert event_data["task_id"] == "task-1"


def test_conflict_subtask_detail_returns_only_its_trace(tmp_path):
    conn = _database(tmp_path)
    parent_id = "conflict:conflict-session"
    conn.execute(
        "INSERT INTO wb_main_agent_task("
        "id,agent_id,title,task_type,instruction,scope,permission,executor_kind,"
        "executor_id,executor_name,status,result,created,updated,finished"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "task-detail", parent_id, "核对调用方", "code_research",
            "只读检查调用方", "backend", "readonly", "cli", "codex", "Codex",
            "done", "调用方检查完成", "2026-01-01T00:00:00Z",
            "2026-01-01T00:01:00Z", "2026-01-01T00:01:00Z",
        ),
    )
    main_agents._record_harness_event(lambda: conn, {
        "id": "task-detail-command",
        "agent_id": parent_id,
        "task_id": "task-detail",
        "actor": "sub_agent",
        "kind": "command",
        "title": "运行定向测试",
        "detail": "pytest -q backend/tests/test_conflict_subagents.py",
    })
    main_agents._record_harness_event(lambda: conn, {
        "id": "other-task-command",
        "agent_id": parent_id,
        "task_id": "task-other",
        "actor": "sub_agent",
        "kind": "command",
        "title": "其他子任务",
        "detail": "pytest -q",
    })
    conn.commit()

    detail = conflict_agent._session_task_detail(conn, "conflict-session", "task-detail")

    assert detail["task"]["id"] == "task-detail"
    assert detail["task"]["instruction"] == "只读检查调用方"
    assert detail["task"]["result"] == "调用方检查完成"
    assert [event["id"] for event in detail["events"]] == ["task-detail-command"]
    assert detail["events"][0]["data"]["task_id"] == "task-detail"
    assert detail["more"] is False
    assert conflict_agent._session_task_detail(conn, "conflict-session", "missing") is None


def test_finished_conflict_turn_closes_unfinished_children(tmp_path):
    conn = _database(tmp_path)
    parent_id = "conflict:conflict-session"
    conn.execute(
        "INSERT INTO wb_main_agent_task("
        "id,agent_id,title,task_type,instruction,executor_kind,executor_id,"
        "status,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            "task-2", parent_id, "检查接口", "code_research", "只读检查",
            "cli", "codex", "running", "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
        ),
    )
    killed = []

    class FakeProcess:
        pid = None

        def poll(self):
            return None if not killed else 0

        def kill(self):
            killed.append(True)

        def wait(self, timeout=None):
            return 0

    active = main_agents._register_active_subtask("task-2", parent_id)
    active["proc"] = FakeProcess()

    parent = main_agents._delegation_parent(conn, parent_id)
    blocked = main_agents._execute_tool(
        lambda: conn, parent, "turn-2", "request_delivery", "{}", {},
    )
    assert not blocked["ok"] and "wait_tasks" in blocked["error"]
    assert not conflict_agent._delivery_requested(conn, "conflict-session", "turn-2")
    assert not killed

    changed = main_agents.settle_conflict_subtasks(
        conn, parent_id, "父 Agent 本轮已结束",
    )
    row = conn.execute(
        "SELECT status,error FROM wb_main_agent_task WHERE id='task-2'",
    ).fetchone()

    assert changed == 1
    assert killed == [True]
    assert active["cancel"].is_set()
    assert row["status"] == "cancelled"
    assert row["error"] == "父 Agent 本轮已结束"
    messages = [
        json.loads(item["metadata"])
        for item in conn.execute(
            "SELECT metadata FROM wb_conflict_message WHERE session_id=?",
            ("conflict-session",),
        )
    ]
    assert sum(item.get("event") == "subtask_status" for item in messages) == 1
