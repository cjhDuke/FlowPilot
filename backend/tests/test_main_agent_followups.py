import threading
from time import monotonic, sleep

from fastapi import APIRouter

import cli_agents
import codex_main_agent
import main_agent_followups
import main_agents
from test_main_agents import WORKBENCH, service


def setup_session(tmp_path, monkeypatch, executor="codex"):
    monkeypatch.setattr(cli_agents, "list_agents", lambda *args, **kwargs: [])
    monkeypatch.setattr(main_agents, "_validate_bound_workspace", lambda requirement: None)
    monkeypatch.setattr(
        main_agents, "_validate_selection",
        lambda *args, **kwargs: ("cli", executor, "", kwargs.get("turn_reasoning_effort") or "low", "code", ""),
    )
    client, _ = service(tmp_path)
    with client.app.state.connect() as conn:
        conn.execute(
            """
            INSERT INTO wb_main_agent(
                id, requirement_id, requirement_title, repo_root, branch, worktree_path,
                base_commit, executor_kind, executor_id, status, context_json, created, updated
            ) VALUES('agent','req','测试',?,'main',?,'base','cli',?,'waiting','{}','','')
            """,
            (str(tmp_path), str(tmp_path), executor),
        )
    return client, f"{WORKBENCH}/main-agents/agent"


def wait_for_status(client, path, status):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        detail = client.get(path).json()
        if detail["status"] == status:
            return detail
        sleep(0.02)
    raise AssertionError(detail)


def test_followups_run_in_order_on_the_same_codex_thread(tmp_path, monkeypatch):
    client, path = setup_session(tmp_path, monkeypatch)
    monkeypatch.setenv(main_agent_followups.TIMEOUT_ENV, "2001")
    started, release = threading.Event(), threading.Event()
    calls = []

    def run_turn(**kwargs):
        calls.append((kwargs["user_input"], kwargs["external_session_id"], kwargs["timeout"], kwargs["reasoning_effort"]))
        if kwargs["user_input"] == "第一条":
            started.set()
            assert release.wait(5)
        return {"external_session_id": "thread", "reply": f"回复 {kwargs['user_input']}"}

    monkeypatch.setattr(codex_main_agent, "run_turn", run_turn)
    first = client.post(path + "/messages", json={"content": "第一条"})
    assert first.status_code == 202, first.text
    try:
        assert started.wait(5)
        for content, effort in (("补充二", "high"), ("补充三", None)):
            response = client.post(path + "/messages", json={"content": content, "reasoning_effort": effort})
            assert response.status_code == 202, response.text
            assert response.json()["followup"]
            assert response.json()["queue_id"] == first.json()["queue_id"]
        detail = client.get(path).json()
        assert [item["content"] for item in detail["pending_messages"]] == ["补充二", "补充三"]
        assert [item["content"] for item in detail["messages"]] == ["第一条"]
        assert len(calls) == 1
    finally:
        release.set()
    detail = wait_for_status(client, path, "waiting")
    assert calls == [("第一条", "", 2001, "low"), ("补充二", "thread", 2001, "high"), ("补充三", "thread", 2001, "low")]
    assert [item["content"] for item in detail["messages"]] == [
        "第一条", "回复 第一条", "补充二", "回复 补充二", "补充三", "回复 补充三",
    ]
    assert detail["pending_messages"] == []


def test_followup_is_steered_into_active_codex_turn(tmp_path, monkeypatch):
    client, path = setup_session(tmp_path, monkeypatch)
    started, release = threading.Event(), threading.Event()
    calls = []

    def run_turn(**kwargs):
        calls.append(kwargs["user_input"])
        started.set()
        deadline = monotonic() + 5
        while monotonic() < deadline:
            candidate = kwargs["next_steer"]("thread", "turn-1")
            if candidate:
                kwargs["on_steered"](
                    candidate,
                    "thread",
                    "turn-1",
                    {"turnId": "turn-1"},
                )
                break
            sleep(0.01)
        assert release.wait(5)
        return {
            "external_session_id": "thread",
            "external_turn_id": "turn-1",
            "reply": "已按补充要求继续。",
        }

    monkeypatch.setattr(codex_main_agent, "run_turn", run_turn)
    first = client.post(path + "/messages", json={"content": "第一条"})
    assert first.status_code == 202, first.text
    try:
        assert started.wait(5)
        response = client.post(path + "/messages", json={"content": "运行中补充"})
        assert response.status_code == 202, response.text
        assert response.json()["followup"] is True
        assert response.json()["delivery"] == "steer"
        deadline = monotonic() + 5
        while monotonic() < deadline:
            detail = client.get(path).json()
            if any(item["content"] == "运行中补充" for item in detail["messages"]):
                break
            sleep(0.02)
        else:
            raise AssertionError(detail)
        assert detail["status"] == "running"
        assert [item["content"] for item in detail["messages"]] == [
            "第一条",
            "运行中补充",
        ]
        assert detail["pending_messages"] == []
        assert len(calls) == 1
    finally:
        release.set()

    detail = wait_for_status(client, path, "waiting")
    assert calls == ["第一条"]
    assert [item["content"] for item in detail["messages"]] == [
        "第一条",
        "运行中补充",
        "已按补充要求继续。",
    ]
    assert detail["messages"][1]["metadata"]["event"] == "steered"
    assert detail["messages"][1]["metadata"]["external_turn_id"] == "turn-1"


def test_cancel_waits_for_runner_and_cancels_pending_messages(tmp_path, monkeypatch):
    client, path = setup_session(tmp_path, monkeypatch)
    started, release = threading.Event(), threading.Event()
    calls = []

    def run_turn(**kwargs):
        calls.append(kwargs["user_input"])
        started.set()
        assert release.wait(5)
        assert kwargs["cancel_check"]()
        return {"reply": "取消后返回的迟到结果"}

    monkeypatch.setattr(codex_main_agent, "run_turn", run_turn)
    assert client.post(path + "/messages", json={"content": "执行中"}).status_code == 202
    try:
        assert started.wait(5)
        assert client.post(path + "/messages", json={"content": "待执行"}).status_code == 202
        result = client.post(path + "/cancel")
        assert result.status_code == 200, result.text
        assert result.json()["run_status"] == "cancelling"
        assert client.post(path + "/messages", json={"content": "禁止抢跑"}).status_code == 409
    finally:
        release.set()
    detail = wait_for_status(client, path, "cancelled")
    assert calls == ["执行中"]
    assert detail["pending_messages"] == []
    assert not any(item["role"] == "assistant" for item in detail["messages"])
    assert any(item["metadata"].get("event") == "followup_cancelled" for item in detail["messages"])


def test_oneshot_timeout_with_partial_output_is_reported_as_timeout(tmp_path, monkeypatch):
    client, path = setup_session(tmp_path, monkeypatch, executor="test-cli")
    monkeypatch.setenv(main_agent_followups.TIMEOUT_ENV, "2400")
    monkeypatch.setattr(main_agents.harness, "cli_supports_mcp", lambda executor: False)
    observed = []

    def execute(*args, timeout, on_output, **kwargs):
        observed.append(timeout)
        on_output("stdout", "部分输出")
        raise cli_agents.CliExecutionTimeout("测试 CLI 超时")

    monkeypatch.setattr(cli_agents, "execute_cli_agent", execute)
    assert client.post(path + "/messages", json={"content": "执行任务"}).status_code == 202
    detail = wait_for_status(client, path, "error")
    assert observed == [2400]
    assert detail["run_status"] == "timeout"
    assert detail["messages"][-1]["content"] == "主 Agent 执行超时：测试 CLI 超时"


def test_workbench_cancel_stops_before_dispatch(tmp_path, monkeypatch):
    client, path = setup_session(tmp_path, monkeypatch)
    monkeypatch.setenv("FLOWPILOT_QUEUE", "1")
    scheduler = client.app.state.workbench_scheduler
    scheduler.set_config(1)
    release = threading.Event()
    scheduler.enqueue(kind="test", item_id="blocker", repository_id="test", runner=lambda: release.wait(5))
    try:
        response = client.post(path + "/messages", json={"content": "尚未执行"})
        assert response.status_code == 202, response.text
        queue_id = response.json()["queue_id"]
        response = client.post(f"{WORKBENCH}/queue/{queue_id}/cancel")
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "stopped_dispatch"
        detail = client.get(path).json()
        assert detail["status"] == "cancelled"
        assert not detail["pending_messages"]
        assert [item["metadata"]["event"] for item in detail["messages"]] == ["followup_cancelled", "cancelled"]
    finally:
        release.set()


def test_restart_retains_pending_inputs_in_order(tmp_path, monkeypatch):
    client, path = setup_session(tmp_path, monkeypatch)
    connect = client.app.state.connect
    scheduler = client.app.state.workbench_scheduler
    with connect() as conn:
        conn.execute("UPDATE wb_main_agent SET status='running' WHERE id='agent'")
        conn.executemany(
            "INSERT INTO wb_main_agent_followup(id, agent_id, content, created) VALUES(?,'agent',?,'')",
            [("old-first", "重启前的补充"), ("old-second", "重启前的第二条补充")],
        )
    main_agents.register(APIRouter(), connect, str(tmp_path / "main-agents.sqlite3"), scheduler)
    detail = client.get(path).json()
    assert detail["status"] == "error"
    assert len(detail["pending_messages"]) == 2

    calls = []

    def run_turn(**kwargs):
        calls.append(kwargs["user_input"])
        return {"reply": "完成", "external_session_id": "thread"}

    monkeypatch.setattr(codex_main_agent, "run_turn", run_turn)
    assert client.post(path + "/messages", json={"content": "重启后的新消息"}).status_code == 202
    detail = wait_for_status(client, path, "waiting")
    assert calls == ["重启前的补充", "重启前的第二条补充", "重启后的新消息"]
    assert not detail["pending_messages"]


def test_timeout_configuration_defaults_and_rejects_invalid_values(monkeypatch):
    monkeypatch.delenv(main_agent_followups.TIMEOUT_ENV, raising=False)
    assert main_agent_followups.timeout_seconds() == 1800
    for value in ("oops", "0", "86401"):
        monkeypatch.setenv(main_agent_followups.TIMEOUT_ENV, value)
        assert main_agent_followups.timeout_seconds() == 1800


def test_followup_while_busy_keeps_active_queue_id(tmp_path, monkeypatch):
    client, path = setup_session(tmp_path, monkeypatch)
    started, release = threading.Event(), threading.Event()

    def run_turn(**kwargs):
        started.set()
        assert release.wait(5)
        return {"reply": "完成", "external_session_id": "thread"}

    monkeypatch.setattr(codex_main_agent, "run_turn", run_turn)
    first = client.post(path + "/messages", json={"content": "第一轮"})
    assert first.status_code == 202, first.text
    queue_id = first.json()["queue_id"]
    try:
        assert started.wait(5)
        second = client.post(path + "/messages", json={"content": "补充消息"})
        assert second.status_code == 202, second.text
        assert second.json()["followup"] is True
        assert second.json()["queue_id"] == queue_id
        with client.app.state.connect() as conn:
            session = conn.execute(
                "SELECT queue_id, status FROM wb_main_agent WHERE id='agent'"
            ).fetchone()
            assert session["queue_id"] == queue_id
            assert session["status"] == "running"
            count = conn.execute(
                "SELECT COUNT(*) FROM wb_queue WHERE kind='main_agent' AND item_id='agent'"
            ).fetchone()[0]
            assert count == 1
    finally:
        release.set()
    detail = wait_for_status(client, path, "waiting")
    assert detail["queue_id"] == queue_id


def test_queue_terminal_failure_syncs_session_status(tmp_path, monkeypatch):
    client, path = setup_session(tmp_path, monkeypatch)

    def crash(*args, **kwargs):
        raise RuntimeError("队列执行异常")

    monkeypatch.setattr(main_agent_followups, "take_next", crash)
    response = client.post(path + "/messages", json={"content": "触发失败"})
    assert response.status_code == 202, response.text
    queue_id = response.json()["queue_id"]
    deadline = monotonic() + 5
    while monotonic() < deadline:
        with client.app.state.connect() as conn:
            session = conn.execute(
                "SELECT status, run_status, last_error FROM wb_main_agent WHERE id='agent'"
            ).fetchone()
            queue = conn.execute(
                "SELECT status, error FROM wb_queue WHERE id=?", (queue_id,)
            ).fetchone()
        if session["status"] == "error":
            break
        sleep(0.02)
    assert session["status"] == "error"
    assert session["run_status"] == "failed"
    assert queue["status"] == "failed"
    assert "队列执行异常" in (session["last_error"] or "")


def test_queue_cancel_syncs_session_state(tmp_path, monkeypatch):
    client, path = setup_session(tmp_path, monkeypatch)
    scheduler = client.app.state.workbench_scheduler
    with client.app.state.connect() as conn:
        conn.execute(
            "UPDATE wb_main_agent SET status='queued', run_status='queued', queue_id='q_cancel' "
            "WHERE id='agent'"
        )
        conn.execute(
            """
            INSERT INTO wb_queue(
                id, kind, item_id, attempt_id, repository_id, exclusive_write,
                status, wait_reason, lease, cancel_reliable, created, summary, error, request_id
            ) VALUES(
                'q_cancel', 'main_agent', 'agent', 'm', 'main-agent', 0,
                'running', '', '', 1, '2026-12-23T00:00:00+00:00', '取消同步测试', '', ''
            )
            """
        )
        conn.commit()
    result = scheduler.request_cancel("main_agent", "agent")
    assert result["status"] == "cancelled"
    deadline = monotonic() + 5
    while monotonic() < deadline:
        with client.app.state.connect() as conn:
            session = conn.execute(
                "SELECT status, run_status FROM wb_main_agent WHERE id='agent'"
            ).fetchone()
        if session["status"] == "cancelled":
            break
        sleep(0.02)
    assert session["status"] == "cancelled"
    assert session["run_status"] == "cancelled"


def test_cancel_stale_busy_session_settles_cancelled(tmp_path, monkeypatch):
    for index, queue_status in enumerate(("completed", "failed", "cancelled", None)):
        case = tmp_path / str(index)
        case.mkdir()
        client, path = setup_session(case, monkeypatch)
        with client.app.state.connect() as conn:
            conn.execute(
                "UPDATE wb_main_agent SET status='queued', run_status='queued', queue_id='q_stale' "
                "WHERE id='agent'"
            )
            if queue_status is not None:
                conn.execute(
                    """
                    INSERT INTO wb_queue(
                        id, kind, item_id, attempt_id, repository_id, exclusive_write,
                        status, wait_reason, lease, cancel_reliable, created, summary, error, request_id
                    ) VALUES(
                        'q_stale', 'main_agent', 'agent', 'm', 'main-agent', 0, ?,
                        '', '', 1, '2026-12-23T00:00:00+00:00', '残留状态', '残留错误', ''
                    )
                    """,
                    (queue_status,),
                )
            conn.commit()
        response = client.post(path + "/cancel")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["cancelled"] is True
        assert body["status"] == "cancelled"
        assert body["run_status"] == "cancelled"
        detail = client.get(path).json()
        assert detail["status"] == "cancelled"
        assert detail["run_status"] == "cancelled"


def test_startup_reconciles_sessions_with_terminal_queue(tmp_path, monkeypatch):
    client, _ = setup_session(tmp_path, monkeypatch)
    connect = client.app.state.connect
    scheduler = client.app.state.workbench_scheduler
    with connect() as conn:
        conn.execute(
            "UPDATE wb_main_agent SET status='queued', run_status='queued', queue_id='q_done' "
            "WHERE id='agent'"
        )
        conn.execute(
            """
            INSERT INTO wb_main_agent(
                id, requirement_id, requirement_title, repo_root, branch, worktree_path,
                base_commit, executor_kind, executor_id, status, run_status, queue_id,
                context_json, created, updated
            ) VALUES(
                'agent-failed', 'req-failed', '失败会话', ?, 'main', ?, 'base', 'cli', 'codex',
                'running', 'running', 'q_failed', '{}', '', ''
            )
            """,
            (str(tmp_path), str(tmp_path / "failed-worktree")),
        )
        conn.executemany(
            """
            INSERT INTO wb_queue(
                id, kind, item_id, attempt_id, repository_id, exclusive_write,
                status, wait_reason, lease, cancel_reliable, created, summary, error, request_id
            ) VALUES(
                ?, 'main_agent', ?, 'm', 'main-agent', 0, ?, '', '', 1,
                '2026-12-23T00:00:00+00:00', '启动核对', ?, ''
            )
            """,
            [
                ("q_done", "agent", "completed", ""),
                ("q_failed", "agent-failed", "failed", "子进程异常退出"),
            ],
        )
        conn.commit()
    main_agents.register(APIRouter(), connect, str(tmp_path / "main-agents.sqlite3"), scheduler)
    with connect() as conn:
        done = conn.execute(
            "SELECT status, run_status FROM wb_main_agent WHERE id='agent'"
        ).fetchone()
        failed = conn.execute(
            "SELECT status, run_status, last_error FROM wb_main_agent WHERE id='agent-failed'"
        ).fetchone()
    assert done["status"] == "waiting"
    assert done["run_status"] == "completed"
    assert failed["status"] == "error"
    assert failed["run_status"] == "failed"
    assert "子进程异常退出" in (failed["last_error"] or "")
