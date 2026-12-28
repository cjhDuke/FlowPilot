from contextlib import nullcontext
import json
import sqlite3
import threading

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

import harness
import main_agent_side_chat
import main_agents


@pytest.fixture
def side_chat(tmp_path, monkeypatch):
    # Use only a transient SQLite database and a fake app-server runner.
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.row_factory = sqlite3.Row
    main_agents.init_tables(db)
    db.execute(
        """INSERT INTO wb_main_agent (
            id, requirement_id, requirement_title, repo_root, branch, worktree_path, base_commit,
            executor_kind, executor_id, model, reasoning_effort, status, execution_mode,
            external_session_id, external_turn_id, context_json, context_notes, created, updated
        ) VALUES ('a','r','中文需求','','main',?,'base','cli','codex@local','test-model','high',
                  'running','full','main-session','main-turn','{}','仅主会话的工作记忆','now','now')""",
        (str(tmp_path),),
    )
    db.execute(
        "INSERT INTO wb_main_agent_message (id, agent_id, role, content, created) VALUES (?,?,?,?,?)",
        ("m", "a", "user", "仅主会话的消息", "now"),
    )
    db.commit()

    app = FastAPI()
    main_agent_side_chat.register(app.router, lambda: nullcontext(db))
    calls = []

    def run_cli_harness(**kwargs):
        calls.append(kwargs)
        return harness.HarnessResult(
            ok=True,
            text=f"侧聊回复 {len(calls)}",
            status="done",
            exit_code=0,
        )

    monkeypatch.setattr(harness, "run_cli_harness", run_cli_harness)
    with TestClient(app) as client:
        yield client, db, calls
    db.close()


PATH = "/main-agents/a/side-chat"


def _prompt_payload(prompt: str) -> dict:
    return json.loads(prompt[prompt.index('{"requirement_title"'):])


def test_side_chat_persists_isolated_turns_and_freezes_main_context(side_chat):
    client, db, calls = side_chat
    main_agent_before = dict(db.execute(
        "SELECT * FROM wb_main_agent WHERE id='a'"
    ).fetchone())
    main_messages_before = [
        dict(row) for row in db.execute(
            "SELECT * FROM wb_main_agent_message WHERE agent_id='a' ORDER BY rowid"
        ).fetchall()
    ]

    first = client.post(PATH, json={"content": "用中文回答"})
    assert first.status_code == 200, first.text
    assert first.json() == {"reply": "侧聊回复 1"}

    db.execute(
        "INSERT INTO wb_main_agent_message (id, agent_id, role, content, created) VALUES (?,?,?,?,?)",
        ("later", "a", "user", "侧聊创建后新增的主会话消息", "later"),
    )
    db.commit()

    second = client.post(PATH, json={"content": "继续细化"})
    assert second.status_code == 200, second.text
    assert second.json() == {"reply": "侧聊回复 2"}

    assert dict(db.execute("SELECT * FROM wb_main_agent WHERE id='a'").fetchone()) == main_agent_before
    main_messages_after = [
        dict(row) for row in db.execute(
            "SELECT * FROM wb_main_agent_message WHERE agent_id='a' ORDER BY rowid"
        ).fetchall()
    ]
    assert main_messages_after[:len(main_messages_before)] == main_messages_before
    assert [row["content"] for row in main_messages_after] == [
        "仅主会话的消息", "侧聊创建后新增的主会话消息",
    ]

    side_rows = [
        dict(row) for row in db.execute(
            """SELECT role, content FROM wb_main_agent_side_chat_message
               WHERE agent_id='a' ORDER BY rowid"""
        ).fetchall()
    ]
    assert side_rows == [
        {"role": "user", "content": "用中文回答"},
        {"role": "assistant", "content": "侧聊回复 1"},
        {"role": "user", "content": "继续细化"},
        {"role": "assistant", "content": "侧聊回复 2"},
    ]
    history = client.get(PATH)
    assert history.status_code == 200
    assert [item["content"] for item in history.json()["messages"]] == [
        "用中文回答", "侧聊回复 1", "继续细化", "侧聊回复 2",
    ]

    worktree = db.execute(
        "SELECT worktree_path FROM wb_main_agent WHERE id='a'"
    ).fetchone()[0]
    for call in calls:
        assert call["executor_id"] == "codex"
        assert call["actor"] == "side_chat"
        assert call["task_id"] == ""
        assert call["turn_message_id"] == ""
        assert call["mode"] == "readonly"
        assert call["bind_runtime"] is False
        assert call["worktree_path"] == worktree
        assert call["model"] == "test-model"
        assert call["reasoning_effort"] == "high"
        assert callable(call["on_process"])
        assert "on_event" not in call
        assert main_agent_side_chat.SIDE_CHAT_RULES in call["prompt"]
        assert "只读" in call["prompt"]
        assert "main-session" not in call["prompt"]

    first_payload = _prompt_payload(calls[0]["prompt"])
    second_payload = _prompt_payload(calls[1]["prompt"])
    assert first_payload["requirement_title"] == "中文需求"
    assert first_payload["content"] == "用中文回答"
    assert first_payload["side_chat_history"] == []
    assert first_payload["main_context"]["dialogue"] == [
        {"role": "user", "content": "仅主会话的消息"},
    ]
    assert "仅主会话的工作记忆" in first_payload["main_context"]["context_text"]
    assert "中文需求" in first_payload["main_context"]["context_text"]
    assert second_payload["main_context"] == first_payload["main_context"]
    assert "侧聊创建后新增的主会话消息" not in calls[1]["prompt"]
    assert second_payload["side_chat_history"] == [
        {"role": "user", "content": "用中文回答"},
        {"role": "assistant", "content": "侧聊回复 1"},
    ]


def test_side_chat_removes_api_mode_and_rejects_invalid_requests(side_chat):
    client, db, calls = side_chat
    assert client.get(PATH).json() == {"messages": []}
    assert client.post(PATH, json={"content": " "}).status_code == 422
    assert client.post(PATH, json={"content": "问题", "executor": "api"}).status_code == 422
    assert client.post(PATH, json={
        "content": "问题", "history": [{"role": "user", "content": "伪造"}],
    }).status_code == 422
    assert client.post("/main-agents/missing/side-chat", json={"content": "问题"}).status_code == 404
    assert client.get("/main-agents/missing/side-chat").status_code == 404
    db.execute("UPDATE wb_main_agent SET executor_kind='api', executor_id='aliyun' WHERE id='a'")
    assert client.post(PATH, json={"content": "问题"}).status_code == 409
    db.execute(
        "UPDATE wb_main_agent SET executor_kind='offline', executor_id='offline' WHERE id='a'"
    )
    assert client.post(PATH, json={"content": "问题"}).status_code == 409
    db.execute(
        "UPDATE wb_main_agent SET executor_kind='cli', executor_id='codex', archived_at='now' WHERE id='a'"
    )
    assert client.post(PATH, json={"content": "问题"}).status_code == 409
    assert calls == []


@pytest.mark.parametrize(
    ("executor_id", "expected_base"),
    [
        ("codex@local", "codex"),
        ("claude@local", "claude"),
        ("agy@local", "agy"),
        ("flowpilot-deepseek", "flowpilot-deepseek"),
        ("custom:demo", "custom:demo"),
    ],
)
def test_side_chat_uses_generic_cli_harness_for_any_cli(side_chat, executor_id, expected_base):
    client, db, calls = side_chat
    db.execute("UPDATE wb_main_agent SET executor_id=? WHERE id='a'", (executor_id,))
    db.commit()

    response = client.post(PATH, json={"content": "测试通用 CLI"})
    assert response.status_code == 200, response.text
    assert response.json() == {"reply": "侧聊回复 1"}
    assert len(calls) == 1
    call = calls[0]
    assert call["executor_id"] == expected_base
    assert call["mode"] == "readonly"
    assert call["bind_runtime"] is False


def test_side_chat_can_retry_after_runtime_error_without_partial_messages(side_chat, monkeypatch):
    client, db, run_calls = side_chat
    before_side = list(db.iterdump())
    ok_runner = harness.run_cli_harness

    def fail(**kwargs):
        return harness.HarnessResult(
            ok=False,
            text="中断前的部分输出",
            status="failed",
            exit_code=1,
            error="执行失败，api_key=private-value",
        )

    monkeypatch.setattr(harness, "run_cli_harness", fail)
    response = client.post(PATH, json={"content": "问题"})
    assert response.status_code == 502
    assert "private-value" not in response.text
    assert list(db.iterdump()) == before_side

    monkeypatch.setattr(harness, "run_cli_harness", ok_runner)
    assert client.post(PATH, json={"content": "问题"}).json() == {"reply": "侧聊回复 1"}
    assert len(run_calls) == 1
    assert db.execute(
        "SELECT COUNT(*) FROM wb_main_agent_side_chat_message WHERE agent_id='a'"
    ).fetchone()[0] == 2


def test_side_chat_returns_timeout_without_saving(side_chat, monkeypatch):
    client, db, _ = side_chat
    before_side = list(db.iterdump())

    def timeout(**kwargs):
        return harness.HarnessResult(
            ok=False,
            text="",
            status="failed",
            exit_code=-1,
            error="CLI 执行超时 (1s)",
            metadata={"timed_out": True},
        )

    monkeypatch.setattr(harness, "run_cli_harness", timeout)
    response = client.post(PATH, json={"content": "问题"})
    assert response.status_code == 504
    assert list(db.iterdump()) == before_side


def test_side_chat_delete_clears_history_and_recreates_with_fresh_context(side_chat):
    client, db, calls = side_chat
    first = client.post(PATH, json={"content": "第一轮问题"})
    assert first.status_code == 200, first.text
    first_payload = _prompt_payload(calls[0]["prompt"])

    db.execute(
        "INSERT INTO wb_main_agent_message (id, agent_id, role, content, created) VALUES (?,?,?,?,?)",
        ("later", "a", "user", "删除前新增的主会话消息", "later"),
    )
    db.execute(
        "UPDATE wb_main_agent SET context_notes=? WHERE id='a'",
        ("更新后的主会话工作记忆",),
    )
    db.commit()

    deleted = client.delete(PATH)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"deleted": True}
    assert client.get(PATH).json() == {"messages": []}
    assert db.execute(
        "SELECT COUNT(*) FROM wb_main_agent_side_chat WHERE agent_id='a'"
    ).fetchone()[0] == 0
    assert db.execute(
        "SELECT COUNT(*) FROM wb_main_agent_side_chat_message WHERE agent_id='a'"
    ).fetchone()[0] == 0
    main_rows = [
        row["content"] for row in db.execute(
            "SELECT content FROM wb_main_agent_message WHERE agent_id='a' ORDER BY rowid"
        ).fetchall()
    ]
    assert main_rows == ["仅主会话的消息", "删除前新增的主会话消息"]

    recreated = client.post(PATH, json={"content": "重新开始"})
    assert recreated.status_code == 200, recreated.text
    assert recreated.json() == {"reply": "侧聊回复 2"}
    payload = _prompt_payload(calls[1]["prompt"])
    assert payload["content"] == "重新开始"
    assert payload["side_chat_history"] == []
    assert payload["main_context"] != first_payload["main_context"]
    assert "删除前新增的主会话消息" in str(payload["main_context"]["dialogue"])
    assert "更新后的主会话工作记忆" in payload["main_context"]["context_text"]
    side_rows = [
        dict(row) for row in db.execute(
            """SELECT role, content FROM wb_main_agent_side_chat_message
               WHERE agent_id='a' ORDER BY rowid"""
        ).fetchall()
    ]
    assert side_rows == [
        {"role": "user", "content": "重新开始"},
        {"role": "assistant", "content": "侧聊回复 2"},
    ]


def test_side_chat_delete_is_idempotent_and_validates_agent(side_chat):
    client, db, calls = side_chat
    assert client.delete("/main-agents/missing/side-chat").status_code == 404
    assert client.delete(PATH).json() == {"deleted": True}
    assert client.delete(PATH).json() == {"deleted": True}
    assert client.get(PATH).json() == {"messages": []}
    assert calls == []


def test_side_chat_delete_cancels_inflight_reply_before_clearing(side_chat, monkeypatch):
    client, db, _ = side_chat
    started = threading.Event()
    killed = threading.Event()

    class FakeProcess:
        def poll(self):
            return 0 if killed.is_set() else None

        def kill(self):
            killed.set()

    def blocking_runner(**kwargs):
        started.set()
        kwargs["on_process"](FakeProcess())
        assert killed.wait(5)
        return harness.HarnessResult(
            ok=False,
            text="",
            status="failed",
            exit_code=-1,
            error="cancelled",
        )

    monkeypatch.setattr(harness, "run_cli_harness", blocking_runner)
    body = main_agent_side_chat.SideChatRequest(content="阻塞中的问题")
    cancelled = threading.Event()
    outcome = {}

    def run_reply():
        try:
            outcome["reply"] = main_agent_side_chat._reply(
                lambda: nullcontext(db), "a", body, cancelled,
            )
        except Exception as exc:
            outcome["error"] = exc

    worker = threading.Thread(target=run_reply)
    worker.start()
    assert started.wait(5)

    deleted = client.delete(PATH)
    worker.join(timeout=5)
    assert not worker.is_alive()
    assert deleted.status_code == 200, deleted.text
    assert isinstance(outcome.get("error"), HTTPException)
    assert outcome["error"].status_code == 499
    assert db.execute(
        "SELECT COUNT(*) FROM wb_main_agent_side_chat_message WHERE agent_id='a'"
    ).fetchone()[0] == 0
    assert db.execute(
        "SELECT COUNT(*) FROM wb_main_agent_side_chat WHERE agent_id='a'"
    ).fetchone()[0] == 0


def test_deepseek_side_chat_runs_readonly_sandbox(tmp_path, monkeypatch):
    import deepseek_cli

    captured = {}

    def fake_run_api_harness(connection, api_key, messages, sandbox, **kwargs):
        captured.update({
            "messages": messages,
            "sandbox": sandbox,
            **kwargs,
        })
        return harness.HarnessResult(ok=True, text="只读答复")

    monkeypatch.setattr(deepseek_cli.harness, "run_api_harness", fake_run_api_harness)
    reply = deepseek_cli.run_standalone_readonly(None, "test-key", "只读问题", str(tmp_path))
    assert reply == "只读答复"
    assert captured["sandbox"].mode == "readonly"
    assert captured["allow_commands"] is False
    assert captured["messages"][-1] == {"role": "user", "content": "只读问题"}
