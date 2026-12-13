import sqlite3
from contextlib import closing, contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import kanban


@pytest.fixture
def service(tmp_path):
    database = tmp_path / "kanban.sqlite3"

    @contextmanager
    def connect():
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    def make_app():
        app = FastAPI()
        with connect() as conn:
            kanban.init(conn)
        kanban.register(app, connect)
        return TestClient(app)

    return make_app


def test_crud_move_and_persistence(service):
    with service() as client:
        first = client.post("/api/kanban", json={
            "title": "分支拓扑", "detail": "展示上游与 worktree",
            "status": "doing", "priority": "high", "assignee": "Codex",
            "tags": ["Git", "UI", "Git"],
        })
        assert first.status_code == 201
        card = first.json()
        assert card["tags"] == ["Git", "UI"]
        assert card["position"] == 1000

        second = client.post("/api/kanban", json={"title": "验收清单"}).json()
        assert second["status"] == "backlog"

        updated = client.patch(f"/api/kanban/{second['id']}", json={
            "status": "review", "priority": "medium", "assignee": "Claude Code",
        })
        assert updated.status_code == 200
        assert updated.json()["status"] == "review"
        assert updated.json()["assignee"] == "Claude Code"

        moved = client.patch(f"/api/kanban/{card['id']}", json={
            "status": "done", "position": 500,
        })
        assert moved.status_code == 200
        assert moved.json()["status"] == "done"

        items = client.get("/api/kanban").json()
        assert {item["title"] for item in items} == {"分支拓扑", "验收清单"}
        assert all(item["position"] == 1000 for item in items)

    with service() as restarted:
        items = restarted.get("/api/kanban").json()
        assert {item["title"] for item in items} == {"分支拓扑", "验收清单"}
        assert next(item for item in items if item["title"] == "分支拓扑")["tags"] == ["Git", "UI"]


def test_reorder_within_column_and_delete(service):
    with service() as client:
        one = client.post("/api/kanban", json={"title": "一"}).json()
        two = client.post("/api/kanban", json={"title": "二"}).json()
        three = client.post("/api/kanban", json={"title": "三"}).json()
        assert [item["title"] for item in client.get("/api/kanban").json()] == ["一", "二", "三"]

        moved = client.patch(f"/api/kanban/{three['id']}", json={"position": -1000})
        assert moved.status_code == 200
        assert [item["title"] for item in client.get("/api/kanban").json()] == ["三", "一", "二"]

        assert client.delete(f"/api/kanban/{two['id']}").status_code == 204
        assert [item["title"] for item in client.get("/api/kanban").json()] == ["三", "一"]
        assert client.delete(f"/api/kanban/{two['id']}").status_code == 404


@pytest.mark.parametrize("body", [
    {"title": ""},
    {"title": "测试", "status": "unknown"},
    {"title": "测试", "priority": "urgent"},
    {"title": "测试", "api_key": "secret"},
    {"title": "测试", "tags": ["x"] * 11},
])
def test_validation(service, body):
    with service() as client:
        assert client.post("/api/kanban", json=body).status_code == 422
        assert client.get("/api/kanban").json() == []
