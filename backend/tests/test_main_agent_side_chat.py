from contextlib import nullcontext
import json
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

import codex_main_agent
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

    def run_turn(**kwargs):
        calls.append(kwargs)
        return {"reply": f"侧聊回复 {len(calls)}", "external_session_id": "transient-thread"}

    monkeypatch.setattr(codex_main_agent, "run_turn", run_turn)
    with TestClient(app) as client:
        yield client, db, calls
    db.close()


PATH = "/main-agents/a/side-chat"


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

    for call in calls:
        assert call["mode"] == "readonly"
        assert call["ephemeral"] is True
        assert call["tools"] == []
        assert not call.get("conversation_only")
        assert not call.get("external_session_id")
        assert call["model"] == "test-model"
        assert call["reasoning_effort"] == "high"
        assert "main-session" not in call["user_input"]

    first_payload = json.loads(calls[0]["user_input"])
    second_payload = json.loads(calls[1]["user_input"])
    assert first_payload["requirement_title"] == "中文需求"
    assert first_payload["content"] == "用中文回答"
    assert first_payload["side_chat_history"] == []
    assert first_payload["main_context"]["dialogue"] == [
        {"role": "user", "content": "仅主会话的消息"},
    ]
    assert "仅主会话的工作记忆" in first_payload["main_context"]["context_text"]
    assert "中文需求" in first_payload["main_context"]["context_text"]
    assert second_payload["main_context"] == first_payload["main_context"]
    assert "侧聊创建后新增的主会话消息" not in calls[1]["user_input"]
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
    db.execute("UPDATE wb_main_agent SET executor_id='agy' WHERE id='a'")
    assert client.post(PATH, json={"content": "问题"}).status_code == 409
    db.execute("UPDATE wb_main_agent SET executor_id='codex', archived_at='now' WHERE id='a'")
    assert client.post(PATH, json={"content": "问题"}).status_code == 409
    assert calls == []


def test_side_chat_can_retry_after_runtime_error_without_partial_messages(side_chat, monkeypatch):
    client, db, run_calls = side_chat
    before_side = list(db.iterdump())
    run_turn = codex_main_agent.run_turn

    def fail(**kwargs):
        raise codex_main_agent.MainAgentTurnError("执行失败，api_key=private-value")

    monkeypatch.setattr(codex_main_agent, "run_turn", fail)
    response = client.post(PATH, json={"content": "问题"})
    assert response.status_code == 502
    assert "private-value" not in response.text
    assert list(db.iterdump()) == before_side

    monkeypatch.setattr(codex_main_agent, "run_turn", run_turn)
    assert client.post(PATH, json={"content": "问题"}).json() == {"reply": "侧聊回复 1"}
    assert len(run_calls) == 1
    assert db.execute(
        "SELECT COUNT(*) FROM wb_main_agent_side_chat_message WHERE agent_id='a'"
    ).fetchone()[0] == 2
