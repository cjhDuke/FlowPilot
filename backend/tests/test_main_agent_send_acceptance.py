import threading
from time import monotonic, sleep

from fastapi.testclient import TestClient

import main_agents
import scheduler as scheduler_module
from test_main_agents import BASE, WORKBENCH, repo_with_worktree, service


def insert_session(client, agent_id, repo_root, worktree_path, branch):
    with client.app.state.connect() as conn:
        conn.execute(
            """
            INSERT INTO wb_main_agent(
                id, requirement_id, requirement_title, repo_root, branch, worktree_path,
                base_commit, executor_kind, executor_id, execution_mode, status,
                context_json, created, updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                agent_id,
                "req-" + agent_id,
                "发送并发测试",
                str(repo_root),
                branch,
                str(worktree_path),
                "base",
                "cli",
                "codex",
                "code",
                "waiting",
                "{}",
                "2026-12-24T00:00:00+00:00",
                "2026-12-24T00:00:00+00:00",
            ),
        )
        conn.commit()


def wait_for_terminal(client, path):
    deadline = monotonic() + 8
    detail = None
    while monotonic() < deadline:
        detail = client.get(path).json()
        if detail["status"] in ("error", "waiting"):
            return detail
        sleep(0.02)
    raise AssertionError(detail)


def allow_selection(monkeypatch, executor="codex"):
    monkeypatch.setattr(
        main_agents,
        "_validate_selection",
        lambda *args, **kwargs: ("cli", executor, "", "low", "code", ""),
    )


def test_send_accepts_before_git_validation_and_keeps_failed_message(tmp_path, monkeypatch):
    monkeypatch.setattr(main_agents.desktop_notify, "notify_main_agent_finished", lambda *args, **kwargs: None)
    allow_selection(monkeypatch)
    client, _ = service(tmp_path)
    root, worktree, _ = repo_with_worktree(tmp_path)
    insert_session(client, "git-invalid", root, worktree, "wrong-branch")
    path = f"{WORKBENCH}/main-agents/git-invalid"
    content = "校验失败后仍应保留的消息"

    response = client.post(path + "/messages", json={"content": content})

    assert response.status_code == 202, response.text
    assert response.json()["message_id"]
    detail = wait_for_terminal(client, path)
    assert detail["status"] == "error"
    assert any(item["role"] == "user" and item["content"] == content for item in detail["messages"])
    errors = [
        item["content"]
        for item in detail["messages"]
        if item["role"] == "system" and item.get("metadata", {}).get("event") == "run_error"
    ]
    assert errors
    assert "工作区校验失败" in errors[-1]
    assert "Worktree 当前分支" in errors[-1]


def test_blocked_session_enqueue_does_not_block_another_session(tmp_path, monkeypatch):
    monkeypatch.setattr(main_agents.desktop_notify, "notify_main_agent_finished", lambda *args, **kwargs: None)
    allow_selection(monkeypatch)
    client, _ = service(tmp_path)
    missing_one = tmp_path / "missing-one"
    missing_two = tmp_path / "missing-two"
    insert_session(client, "first-session", missing_one, missing_one, "main")
    insert_session(client, "second-session", missing_two, missing_two, "main")

    started = threading.Event()
    release = threading.Event()
    enqueue_queue_id = {}
    original_enqueue = scheduler_module.WorkbenchScheduler.enqueue

    def blocking_enqueue(self, *args, **kwargs):
        if kwargs.get("item_id") == "first-session":
            enqueue_queue_id["value"] = kwargs.get("queue_id")
            with client.app.state.connect() as conn:
                stored = conn.execute(
                    "SELECT queue_id FROM wb_main_agent WHERE id='first-session'"
                ).fetchone()["queue_id"]
            assert stored == kwargs.get("queue_id")
            assert stored
            started.set()
            if not release.wait(2):
                raise AssertionError("测试未释放第一会话的入队操作")
        return original_enqueue(self, *args, **kwargs)

    monkeypatch.setattr(scheduler_module.WorkbenchScheduler, "enqueue", blocking_enqueue)
    second_client = TestClient(client.app, base_url=BASE)
    second_client.headers.update(
        {
            "Origin": BASE,
            "X-Workbench-Token": client.headers["X-Workbench-Token"],
        }
    )
    first_result = {}

    def send_first():
        first_result["response"] = client.post(
            f"{WORKBENCH}/main-agents/first-session/messages",
            json={"content": "第一会话消息"},
        )

    worker = threading.Thread(target=send_first)
    worker.start()
    assert started.wait(5)
    try:
        with client.app.state.connect() as conn:
            saved = conn.execute(
                "SELECT COUNT(*) FROM wb_main_agent_followup WHERE agent_id='first-session'"
            ).fetchone()[0]
            queued = conn.execute(
                "SELECT status, queue_id FROM wb_main_agent WHERE id='first-session'"
            ).fetchone()
        assert saved == 1
        assert queued["status"] == "queued"
        assert queued["queue_id"] == enqueue_queue_id["value"]

        started_at = monotonic()
        second_response = second_client.post(
            f"{WORKBENCH}/main-agents/second-session/messages",
            json={"content": "第二会话消息"},
        )
        elapsed = monotonic() - started_at

        assert second_response.status_code == 202, second_response.text
        assert elapsed < 1
    finally:
        release.set()
        worker.join(5)
    assert not worker.is_alive()
    assert first_result["response"].status_code == 202, first_result["response"].text

    assert wait_for_terminal(client, f"{WORKBENCH}/main-agents/first-session")["status"] == "error"
    assert wait_for_terminal(client, f"{WORKBENCH}/main-agents/second-session")["status"] == "error"


def test_unavailable_executor_fails_during_execution_and_keeps_message(tmp_path, monkeypatch):
    monkeypatch.setattr(main_agents.desktop_notify, "notify_main_agent_finished", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        main_agents,
        "executor_catalog",
        lambda *args, **kwargs: {
            "api": [],
            "cli": [{
                "kind": "cli",
                "id": "codex",
                "name": "Codex",
                "available": False,
                "as_main": True,
                "reason": "执行器当前不可用",
            }],
        },
    )
    client, _ = service(tmp_path)
    root, worktree, _ = repo_with_worktree(tmp_path)
    insert_session(client, "disabled-executor", root, worktree, "main")
    with client.app.state.connect() as conn:
        conn.execute(
            """
            INSERT INTO wb_main_agent_rule(
                kind, executor_id, display_name, enabled, main_mode, updated
            ) VALUES('cli', 'codex', 'Codex', 1, 'code', '')
            """
        )
        conn.commit()
    path = f"{WORKBENCH}/main-agents/disabled-executor"
    content = "执行器不可用时仍保留的消息"

    response = client.post(path + "/messages", json={"content": content})

    assert response.status_code == 202, response.text
    detail = wait_for_terminal(client, path)
    assert detail["status"] == "error"
    assert any(
        item["role"] == "user" and item["content"] == content
        for item in detail["messages"]
    )
    errors = [
        item["content"]
        for item in detail["messages"]
        if item["role"] == "system"
        and item.get("metadata", {}).get("event") == "run_error"
    ]
    assert errors
    assert "执行器校验失败" in errors[-1]
    assert "执行器当前不可用" in errors[-1]


def test_unconfigured_executor_fails_during_execution_and_keeps_message(tmp_path, monkeypatch):
    monkeypatch.setattr(main_agents.desktop_notify, "notify_main_agent_finished", lambda *args, **kwargs: None)
    client, _ = service(tmp_path)
    root, worktree, _ = repo_with_worktree(tmp_path)
    insert_session(client, "missing-rule", root, worktree, "main")
    path = f"{WORKBENCH}/main-agents/missing-rule"
    content = "执行器规则缺失时仍应保留的消息"

    response = client.post(path + "/messages", json={"content": content})

    assert response.status_code == 202, response.text
    detail = wait_for_terminal(client, path)
    assert detail["status"] == "error"
    assert any(
        item["role"] == "user" and item["content"] == content
        for item in detail["messages"]
    )
    errors = [
        item["content"]
        for item in detail["messages"]
        if item["role"] == "system"
        and item.get("metadata", {}).get("event") == "run_error"
    ]
    assert errors
    assert "执行器校验失败" in errors[-1]
