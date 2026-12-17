import sqlite3
from contextlib import closing, contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import memory


@pytest.fixture
def service(tmp_path):
    database = tmp_path / "memory.sqlite3"

    @contextmanager
    def connect():
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn

    def make_app():
        app = FastAPI()
        with connect() as conn:
            memory.init(conn)
        memory.register(app, connect)
        return TestClient(app)

    with connect() as conn:
        conn.execute("CREATE TABLE project(id TEXT PRIMARY KEY)")

    return make_app, connect


def test_upsert_dedupes_and_lists(service):
    make_app, connect = service
    with connect() as conn:
        conn.execute("INSERT INTO project(id) VALUES(?)", ("p1",))
    client = make_app()
    item = {"category": "preference", "content": "报告用 Markdown", "project_id": "p1"}
    assert client.put("/api/memory", json=item).status_code == 204
    assert client.put("/api/memory", json=item).status_code == 204
    listed = client.get("/api/memory", params={"project_id": "p1"}).json()
    assert len(listed) == 1
    assert listed[0]["content"] == "报告用 Markdown"
    assert listed[0]["category"] == "preference"


def test_user_level_visible_across_projects(service):
    make_app, _ = service
    client = make_app()
    client.put("/api/memory", json={"category": "preference", "content": "偏好用中文"})
    assert [m["content"] for m in client.get("/api/memory").json()] == ["偏好用中文"]
    listed = client.get("/api/memory", params={"project_id": "other"}).json()
    assert any(m["content"] == "偏好用中文" for m in listed)


def test_delete_and_404(service):
    make_app, _ = service
    client = make_app()
    client.put("/api/memory", json={"category": "fact", "content": "项目是校园器材系统"})
    item = client.get("/api/memory").json()[0]
    assert client.delete(f"/api/memory/{item['id']}").status_code == 204
    assert client.get("/api/memory").json() == []
    assert client.delete(f"/api/memory/{item['id']}").status_code == 404


def test_rejects_unknown_category(service):
    make_app, _ = service
    client = make_app()
    assert client.put("/api/memory", json={"category": "bad", "content": "x"}).status_code == 422


def test_retrieve_matches_keywords(service):
    _, connect = service
    with connect() as conn:
        memory.init(conn)
        memory.upsert(conn, memory.MemoryItem(category="preference", content="报告用 Markdown"))
        memory.upsert(conn, memory.MemoryItem(category="fact", content="项目是校园器材系统"))
        assert memory.retrieve(conn, None, "帮我写报告") == ["报告用 Markdown"]
        assert memory.retrieve(conn, None, "校园") == ["项目是校园器材系统"]
        assert memory.retrieve(conn, None, "无关内容") == []


def test_retrieve_scopes_to_project(service):
    _, connect = service
    with connect() as conn:
        memory.init(conn)
        conn.execute("INSERT INTO project(id) VALUES(?)", ("p1",))
        memory.upsert(conn, memory.MemoryItem(category="convention", content="需求用 R1 编号", project_id="p1"))
        memory.upsert(conn, memory.MemoryItem(category="preference", content="偏好中文输出"))
        # 项目内：能取到项目级 + 用户级
        assert memory.retrieve(conn, "p1", "需求编号") == ["需求用 R1 编号"]
        # 无项目：只有用户级
        assert "需求用 R1 编号" not in memory.retrieve(conn, None, "需求编号")


def test_chat_injects_memory_into_context(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    import planner
    import providers

    seen = []

    async def stream(connection, key, messages, max_tokens):
        seen.append(messages)
        yield "好的"

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)

    async def scenario():
        output = planner.chat(SimpleNamespace(connection=None, key="k"), "你好", [], [], None, ["偏好用中文"])
        return [item async for item in output]

    asyncio.run(scenario())
    assert "偏好用中文" in seen[0][0]["content"]


def test_format_context():
    assert memory.format_context([]) == ""
    assert "报告用 Markdown" in memory.format_context(["报告用 Markdown"])
    assert memory.format_context(["甲", "乙"]).count("- ") == 2


def test_generate_injects_memory(monkeypatch):
    import planner

    captured = {}

    def fake_completion(api_key, messages, max_tokens, **opts):
        captured["system"] = messages[0]["content"]
        raise RuntimeError("stop")

    monkeypatch.setattr(planner, "chat_completion", fake_completion)
    try:
        planner.generate(None, "整理文档", [], ["报告用 Markdown"])
    except RuntimeError:
        pass
    assert "报告用 Markdown" in captured["system"]


def test_assess_injects_memory(monkeypatch):
    import agents
    from document_tools import Task, TaskList

    captured = {}

    def fake_structured(text, instruction, schema, api_key, max_tokens=8192):
        captured["instruction"] = instruction
        raise RuntimeError("stop")

    monkeypatch.setattr(agents, "structured", fake_structured)
    raw = TaskList(items=[Task(source="原文依据", task="任务")]).model_dump_json()
    try:
        agents.assess("risk", raw, "DeepSeek", None, "risk", ["报告用 Markdown"])
    except RuntimeError:
        pass
    assert "报告用 Markdown" in captured["instruction"]


def test_extract_and_summarize_inject_memory(monkeypatch):
    import document_tools

    captured = {}

    def fake_structured(text, instruction, schema, api_key, max_tokens=8192):
        captured["instruction"] = instruction
        raise RuntimeError("stop")

    monkeypatch.setattr(document_tools, "structured", fake_structured)
    for fn, text in ((document_tools.extract, "R1 登录系统"), (document_tools.summarize, "# 第一章\n内容")):
        try:
            fn(text, None, ["偏好中文"])
        except RuntimeError:
            pass
        assert "偏好中文" in captured["instruction"], fn.__name__
