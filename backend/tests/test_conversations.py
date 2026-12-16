import sqlite3
from contextlib import closing, contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import conversations


@pytest.fixture
def service(tmp_path):
    database = tmp_path / "conversations.sqlite3"

    @contextmanager
    def connect():
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn

    def make_app():
        app = FastAPI()
        with connect() as conn:
            conversations.init(conn)
        conversations.register(app, connect)
        return TestClient(app)

    with connect() as conn:
        conn.execute("CREATE TABLE project(id TEXT PRIMARY KEY)")

    return make_app, connect


def test_update_full_replace_and_survives_restart(service):
    make_app, connect = service
    with connect() as conn:
        conn.execute("INSERT INTO project(id) VALUES(?)", ("project-1",))

    client = make_app()
    turns = [
        {"prompt": "首个问题", "answer": "回答一", "model": "model-a", "scope": "project",
         "file": None, "error": None, "complete": True},
        {"prompt": "后续", "answer": "回答二"},
    ]
    response = client.put("/api/conversations/550e8400-e29b-41d4-a716-446655440000",
                          json={"turns": turns, "project_id": "project-1"})
    assert response.status_code == 204
    item_id = "550e8400-e29b-41d4-a716-446655440000"
    item = client.get(f"/api/conversations/{item_id}").json()
    assert item["id"] == item_id
    assert item["title"] == "首个问题"
    assert isinstance(item["updated"], int) and item["updated"] > 1_000_000_000_000
    assert item["project_id"] == "project-1"
    assert item["turns"] == [
        {"prompt": "首个问题", "answer": "回答一", "model": "model-a", "scope": "project",
         "file": None, "error": None, "complete": True},
        {"prompt": "后续", "answer": "回答二", "model": None, "scope": None,
         "file": None, "error": None, "complete": None},
    ]

    revised = [{"prompt": "改写后的首问", "answer": "新回答", "scope": "global"}]
    assert client.put(f"/api/conversations/{item_id}",
                      json={"turns": revised, "project_id": None}).status_code == 204
    client.close()

    with make_app() as restarted:
        item = restarted.get(f"/api/conversations/{item_id}").json()
        assert item["title"] == "改写后的首问"
        assert item["project_id"] is None
        assert item["turns"] == [{"prompt": "改写后的首问", "answer": "新回答", "model": None,
                                  "scope": "global", "file": None, "error": None, "complete": None}]
        assert restarted.get("/api/conversations").json() == [
            {key: item[key] for key in ("id", "title", "updated", "project_id")}
        ]


def test_project_delete_keeps_conversation(service):
    make_app, connect = service
    with connect() as conn:
        conn.execute("INSERT INTO project(id) VALUES(?)", ("project-2",))
    with make_app() as client:
        item_id = "550e8400-e29b-41d4-a716-446655440001"
        assert client.put(f"/api/conversations/{item_id}",
                          json={"turns": [{"prompt": "历史", "answer": "保留"}],
                                "project_id": "project-2"}).status_code == 204
    with connect() as conn:
        conn.execute("DELETE FROM project WHERE id='project-2'")
    with make_app() as client:
        item = client.get(f"/api/conversations/{item_id}").json()
        assert item["project_id"] is None
        assert item["turns"][0]["prompt"] == "历史"


@pytest.mark.parametrize("body", [
    {"turns": [{"prompt": "问题", "answer": "回答", "api_key": "secret"}]},
    {"turns": [{"prompt": "问题", "api_key": "secret"}]},
    {"turns": [{"prompt": "问题", "answer": "回答", "scope": 12}]},
    {"turns": [], "project_id": "missing-project"},
    {"turns": [], "api_key": "secret"},
])
def test_rejects_invalid_or_secret_fields_without_saving(service, body):
    make_app, _ = service
    with make_app() as client:
        response = client.put("/api/conversations/550e8400-e29b-41d4-a716-446655440002", json=body)
        assert response.status_code == 422
        assert client.get("/api/conversations").json() == []


def test_summary_persists_and_restores(service):
    make_app, connect = service
    with connect() as conn:
        conn.execute("INSERT INTO project(id) VALUES(?)", ("project-1",))
    with make_app() as client:
        item_id = "550e8400-e29b-41d4-a716-446655440003"
        assert client.put(f"/api/conversations/{item_id}", json={
            "turns": [{"prompt": "整理文档", "answer": "好的"}],
            "project_id": "project-1",
            "summary": "用户要整理文档。",
            "summary_count": 3,
        }).status_code == 204
        item = client.get(f"/api/conversations/{item_id}").json()
        assert item["summary"] == "用户要整理文档。"
        assert item["summary_count"] == 3


def test_migration_adds_summary_columns(service):
    make_app, connect = service
    with connect() as conn:
        conn.execute("DROP TABLE IF EXISTS conversation")
        conn.execute("""CREATE TABLE conversation (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, updated INTEGER NOT NULL,
            project_id TEXT, turns TEXT NOT NULL)""")
    make_app()
    with connect() as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(conversation)")}
        assert {"summary", "summary_count"} <= cols
