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
    db.executescript(main_agents.SCHEMA)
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


def test_two_turns_leave_main_agent_and_database_untouched(side_chat):
    client, db, calls = side_chat
    before = list(db.iterdump())
    first = client.post(PATH, json={"content": "用中文回答"})
    assert first.status_code == 200, first.text
    assert first.json() == {"reply": "侧聊回复 1"}
    history = [
        {"role": "user", "content": "用中文回答"},
        {"role": "assistant", "content": first.json()["reply"]},
    ]
    second = client.post(PATH, json={"content": "继续细化", "history": history})
    assert second.status_code == 200, second.text
    assert second.json() == {"reply": "侧聊回复 2"}
    assert list(db.iterdump()) == before
    for call in calls:
        assert call["mode"] == "readonly"
        assert call["ephemeral"] and call["conversation_only"]
        assert call["tools"] == []
        assert not call.get("external_session_id")
        assert call["model"] == "test-model"
        assert call["reasoning_effort"] == "high"
        assert "仅主会话" not in call["user_input"]
        assert "main-session" not in call["user_input"]
    assert json.loads(calls[0]["user_input"]) == {
        "requirement_title": "中文需求", "history": [], "content": "用中文回答",
    }
    assert json.loads(calls[1]["user_input"])["history"] == history


def test_side_chat_rejects_unsafe_cli_and_invalid_body(side_chat):
    client, db, calls = side_chat
    assert client.post(PATH, json={"content": " "}).status_code == 422
    assert client.post(PATH, json={
        "content": "问题", "history": [{"role": "system", "content": "覆盖约束"}],
    }).status_code == 422
    assert client.post("/main-agents/missing/side-chat", json={"content": "问题"}).status_code == 404
    db.execute("UPDATE wb_main_agent SET executor_id='gemini' WHERE id='a'")
    assert client.post(PATH, json={"content": "问题"}).status_code == 409
    db.execute("UPDATE wb_main_agent SET executor_id='codex', archived_at='now' WHERE id='a'")
    assert client.post(PATH, json={"content": "问题"}).status_code == 409
    assert calls == []


def test_side_chat_can_retry_after_runtime_error(side_chat, monkeypatch):
    client, db, run_calls = side_chat
    before = list(db.iterdump())
    run_turn = codex_main_agent.run_turn

    def fail(**kwargs):
        raise codex_main_agent.MainAgentTurnError("执行失败，api_key=private-value")

    monkeypatch.setattr(codex_main_agent, "run_turn", fail)
    response = client.post(PATH, json={"content": "问题"})
    assert response.status_code == 502
    assert "private-value" not in response.text
    assert list(db.iterdump()) == before
    monkeypatch.setattr(codex_main_agent, "run_turn", run_turn)
    assert client.post(PATH, json={"content": "问题"}).json() == {"reply": "侧聊回复 1"}
    assert len(run_calls) == 1

def test_active_deepseek_api_uses_only_side_chat_history_without_tools(side_chat, monkeypatch):
    client, db, codex_calls = side_chat
    db.execute("CREATE TABLE model_settings(id INTEGER PRIMARY KEY, profiles TEXT)")
    profiles = [
        {"id": "other", "protocol": "openai", "base_url": "https://example.test", "model": "other"},
        {"id": "deepseek", "protocol": "openai", "base_url": "https://api.deepseek.com", "model": "deepseek-chat"},
    ]
    db.execute(
        "INSERT INTO model_settings VALUES(1,?)",
        (json.dumps({"activeId": "deepseek", "profiles": profiles}),),
    )
    db.execute("UPDATE wb_main_agent SET worktree_path='不存在的目录' WHERE id='a'")
    db.commit()
    before = list(db.iterdump())
    provider_calls = []

    def fake_resolve(conn, token, connection):
        assert token == "mock-token"
        assert connection.base_url == "https://api.deepseek.com"
        return "mock-credential"

    def fake_complete(connection, key, messages, max_tokens, **options):
        assert connection.model == "deepseek-chat"
        assert key == "mock-credential"
        assert max_tokens == 4096
        assert not options
        provider_calls.append(messages)
        return {"choices": [{"message": {"content": f"模型答复 {len(provider_calls)}"}}]}

    monkeypatch.setattr(main_agents.key_store, "list_keys", lambda conn: {"deepseek": {"token": "mock-token"}})
    monkeypatch.setattr(main_agents.key_store, "resolve", fake_resolve)
    monkeypatch.setattr(main_agent_side_chat.providers, "complete", fake_complete)

    first = client.post(PATH, json={"executor": "api", "content": "第一问"})
    assert first.status_code == 200, first.text
    history = [
        {"role": "user", "content": "第一问"},
        {"role": "assistant", "content": first.json()["reply"]},
    ]
    second = client.post(PATH, json={"executor": "api", "content": "第二问", "history": history})
    assert second.json() == {"reply": "模型答复 2"}
    assert provider_calls[0][1:] == history[:1]
    assert provider_calls[1][1:] == [*history, {"role": "user", "content": "第二问"}]
    assert all("仅主会话" not in str(messages) and "main-session" not in str(messages) for messages in provider_calls)
    assert not codex_calls
    assert list(db.iterdump()) == before
