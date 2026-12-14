import json
import sqlite3

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

import checks


@pytest.fixture
def api(tmp_path):
    db = tmp_path / "checks.db"

    def connect():
        class Connection:
            def __enter__(self):
                self.conn = sqlite3.connect(db)
                self.conn.row_factory = sqlite3.Row
                self.conn.execute("PRAGMA foreign_keys=ON")
                return self.conn

            def __exit__(self, *exc):
                self.conn.commit() if exc[0] is None else self.conn.rollback()
                self.conn.close()

        return Connection()

    with connect() as conn:
        conn.execute("CREATE TABLE wb_repo(id TEXT PRIMARY KEY, root TEXT UNIQUE)")
        conn.executemany("INSERT INTO wb_repo VALUES(?,?)", [("r1", "/one"), ("r2", "/two")])
    app = FastAPI()
    router = APIRouter(prefix="/api/workbench")
    checks.register(router, connect)
    app.include_router(router)
    return TestClient(app), connect


def item(**overrides):
    value = {"id": "unit_test", "name": "单元测试", "requirement": "运行单元测试",
             "kind": "test", "argv": ["python", "-m", "pytest"], "cwd": ".", "timeout": 60}
    value.update(overrides)
    return value


def test_history_isolated_and_optimistic(api):
    client, connect = api
    path = "/api/workbench/repositories/r1/checks"
    assert client.get(path).json() == {"revision": 0, "items": []}
    first = client.put(path, json={"revision": 0, "items": [item() ]})
    assert first.status_code == 200 and first.json()["revision"] == 1
    assert client.put(path, json={"revision": 0, "items": []}).status_code == 409
    second = client.put(path, json={"revision": 1, "items": []})
    assert second.json() == {"revision": 2, "items": []}
    assert client.get(path).json() == second.json()
    assert client.get("/api/workbench/repositories/r2/checks").json() == {"revision": 0, "items": []}
    with connect() as conn:
        assert [row[0] for row in conn.execute("SELECT revision FROM wb_checklist WHERE repo_id='r1' ORDER BY revision")] == [1, 2]
        assert conn.execute("SELECT count(*) FROM wb_checklist WHERE repo_id='r2'").fetchone()[0] == 0


@pytest.mark.parametrize("payload", [
    {"id": "bad id"}, {"name": "   "}, {"requirement": "\t"}, {"timeout": True},
    {"timeout": 0}, {"timeout": 601}, {"cwd": "dir/CON"}, {"cwd": ".git"}, {"cwd": "a:b"}, {"argv": ["  "]}, {"cwd": "../outside"}, {"cwd": "/tmp"},
    {"cwd": "a\\b"}, {"kind": "manual", "argv": ["echo"]},
    {"kind": "build", "argv": []}, {"required": 1}, {"unknown": "field"},
])
def test_rejects_invalid_items(api, payload):
    client, _ = api
    candidate = item(**payload)
    assert client.put("/api/workbench/repositories/r1/checks",
                      json={"revision": 0, "items": [candidate]}).status_code == 422


def test_limits_items_and_requires_bound_repo(api):
    client, _ = api
    assert client.put("/api/workbench/repositories/r1/checks", json={
        "revision": 0, "items": [item(id=f"i{i}") for i in range(21)]
    }).status_code == 422
    assert client.get("/api/workbench/repositories/missing/checks").status_code == 404
    assert client.put("/api/workbench/repositories/missing/checks", json={
        "revision": 0, "items": []
    }).status_code == 404


def test_manual_and_defaults(api):
    client, _ = api
    response = client.put("/api/workbench/repositories/r1/checks", json={
        "revision": 0, "items": [{"id": "manual", "name": "人工确认",
                                    "requirement": "检查结果", "kind": "manual"}]
    })
    assert response.status_code == 200
    saved = response.json()["items"][0]
    assert saved["required"] is True and saved["cwd"] == "." and saved["timeout"] == 60
    assert saved["argv"] == []


def test_load_returns_latest_dictionary(api):
    _, connect = api
    with connect() as conn:
        assert checks.load(conn, "r1") == {"revision": 0, "items": []}
        conn.execute("INSERT INTO wb_checklist VALUES(?,?,?)", ("r1", 1, json.dumps({"revision": 1, "items": []})))
        assert checks.load(conn, "r1") == {"revision": 1, "items": []}
