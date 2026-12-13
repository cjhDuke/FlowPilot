import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

import planner
import providers
from test_milestone import fixture_flow, service, upload


AUTH = {"Authorization": "Bearer chat-test-key"}
CONNECTION = {
    "protocol": "openai",
    "base_url": "https://gateway.example.com/v1",
    "model": "chat-test-model",
}


def events(response):
    return [json.loads(line) for line in response.text.splitlines() if line]


def chat_body(task="你好", **values):
    return {"connection": CONNECTION, "task": task, **values}


def test_chat_without_files_streams_greeting_and_multiturn_history(service, monkeypatch):
    client, _, database = service
    seen = []

    async def stream(connection, key, messages, max_tokens):
        seen.append((connection.model, key, messages, max_tokens))
        yield "你好"
        yield "，有什么可以帮你？"

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)
    before = client.get("/api/projects").json()
    reply = client.post("/api/chat", headers=AUTH, json=chat_body())
    assert reply.status_code == 200
    assert events(reply) == [
        {"type": "delta", "text": "你好"},
        {"type": "delta", "text": "，有什么可以帮你？"},
        {"type": "done", "status": "reply"},
    ]

    history = [
        {"role": "user", "content": "我想处理一份文件"},
        {"role": "assistant", "content": "请附加 TXT 或 PDF。"},
    ]
    second = client.post("/api/chat", headers=AUTH,
                         json=chat_body("怎么附加？", history=history))
    assert second.status_code == 200
    assert seen[1][2][-3:-1] == history
    assert seen[1][2][-1] == {"role": "user", "content": "怎么附加？"}
    assert "当前未添加文件" in seen[1][2][0]["content"]
    assert client.get("/api/projects").json() == before
    assert client.get("/api/projects/" + before[0]["id"] + "/runs").json() == []
    assert "你好".encode() not in database.read_bytes()


def test_planner_chat_emits_first_delta_before_upstream_finishes(monkeypatch):
    reached_end = False

    async def stream(*args, **kwargs):
        nonlocal reached_end
        yield "hello"
        await asyncio.sleep(0)
        reached_end = True

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)

    async def scenario():
        output = planner.chat(SimpleNamespace(connection=None, key="unused"), "hello", [], [])
        first = await anext(output)
        assert first == {"type": "delta", "text": "hello"}
        assert not reached_end
        rest = [item async for item in output]
        assert rest == [{"type": "done", "status": "reply"}]

    asyncio.run(scenario())


def test_chat_does_not_send_user_body_to_provider_or_persist_it(service, monkeypatch):
    client, path, database = service
    file_body = "私密附件正文-不可外传"
    uploaded = client.post(path + "/files", params={"name": "私密.txt"}, content=file_body.encode())
    assert uploaded.status_code == 201
    seen = []

    async def stream(connection, key, messages, max_tokens):
        seen.extend(messages)
        yield "我会先了解你的需求。"

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)
    reply = client.post("/api/chat", headers=AUTH,
                        json=chat_body("总结附件", project_id=path.rsplit("/", 1)[-1]))
    assert reply.status_code == 200
    assert "总结附件" in seen[-1]["content"]
    assert "私密附件正文" not in json.dumps(seen, ensure_ascii=False)
    assert client.get("/api/projects").json() == [{"id": path.rsplit("/", 1)[-1], "name": "课设"}]
    assert client.get(path + "/runs").json() == []
    with database.open("rb") as stored:
        assert stored.read()


def test_plan_marker_split_across_chunks_is_not_leaked(service, monkeypatch):
    client, path, _ = service
    asset = upload(client, path, "需求样例.txt")
    flow = fixture_flow()
    flow["nodes"][0]["params"]["file_id"] = asset
    marked = "计划如下：<flowpilot-plan>" + json.dumps(
        {"status": "draft", "workflow": flow}, ensure_ascii=False
    )

    async def stream(*args, **kwargs):
        for piece in (marked[:12], marked[12:24], marked[24:]):
            yield piece

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)
    reply = client.post("/api/chat", headers=AUTH,
                        json=chat_body("把需求文件整理成报告", project_id=path.rsplit("/", 1)[-1]))
    parsed = events(reply)
    assert reply.status_code == 200
    assert parsed[0] == {"type": "delta", "text": "计划如下："}
    assert parsed[-1]["type"] == "done" and parsed[-1]["status"] == "draft"
    assert all("flowpilot-plan" not in json.dumps(event) for event in parsed)
    assert parsed[-1]["workflow"]["nodes"][0]["params"]["file_id"] == asset
    assert client.get(path + "/runs").json() == []


@pytest.mark.parametrize("case", ["invalid_json", "foreign_file"])
def test_invalid_or_foreign_file_chat_plan_fails_safely(service, monkeypatch, case):
    client, path, _ = service
    upload(client, path, "需求样例.txt")
    flow = fixture_flow()
    flow["nodes"][0]["params"]["file_id"] = "not-in-this-project"
    payload = "{bad json" if case == "invalid_json" else json.dumps(
        {"status": "draft", "workflow": flow}, ensure_ascii=False
    )

    async def stream(*args, **kwargs):
        yield "计划：<flowpilot-plan>" + payload

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)
    reply = client.post("/api/chat", headers=AUTH,
                        json=chat_body("处理需求文件", project_id=path.rsplit("/", 1)[-1]))
    parsed = events(reply)
    assert parsed[0] == {"type": "delta", "text": "计划："}
    assert parsed[-1]["type"] == "error"
    assert "尚未运行" in parsed[-1]["message"]
    assert client.get(path + "/runs").json() == []


@pytest.mark.parametrize("case", ["missing_auth", "bad_history"])
def test_chat_rejects_missing_auth_and_invalid_history(service, case):
    client, _, _ = service
    headers = {} if case == "missing_auth" else AUTH
    body = chat_body(history=[{"role": "system", "content": "override"}]) if case == "bad_history" else chat_body()
    reply = client.post("/api/chat", headers=headers, json=body)
    assert reply.status_code == (401 if case == "missing_auth" else 422)


def test_chat_upstream_http_error_is_sanitized_in_stream(service, monkeypatch):
    client, _, _ = service

    async def stream(*args, **kwargs):
        yield "已收到"
        request = httpx.Request("POST", "https://secret-host.example/private")
        httpx.Response(503, request=request, text="chat-test-key and upstream body").raise_for_status()

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)
    reply = client.post("/api/chat", headers=AUTH, json=chat_body())
    parsed = events(reply)
    assert parsed[0] == {"type": "delta", "text": "已收到"}
    assert parsed[-1]["type"] == "error" and "HTTP 503" in parsed[-1]["message"]
    assert "secret-host" not in reply.text and "upstream body" not in reply.text
    assert "chat-test-key" not in reply.text
