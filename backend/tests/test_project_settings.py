import sqlite3
import subprocess
from contextlib import closing, contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import git_tree
import kanban


def test_inspect_project_folder_states(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", str(repo)], check=True, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert git_tree.inspect_project_folder(str(repo))["is_git_repo"]
    empty = tmp_path / "empty"
    empty.mkdir()
    assert git_tree.inspect_project_folder(str(empty))["is_empty"]
    full = tmp_path / "full"
    full.mkdir()
    (full / "file").touch()
    state = git_tree.inspect_project_folder(str(full))
    assert state["exists"] and not state["is_empty"] and not state["is_git_repo"]
    missing = git_tree.inspect_project_folder(str(tmp_path / "missing"))
    assert not missing["exists"] and not missing["is_empty"]
    with pytest.raises(git_tree.GitError, match="路径不合法"):
        git_tree.inspect_project_folder("bad\x00path")


def test_init_repository_idempotent_and_errors(tmp_path):
    path = tmp_path / "newrepo"
    first = git_tree.init_repository(str(path))
    assert first["initialized"] and git_tree.overview(str(path))["path"] == str(path)
    second = git_tree.init_repository(str(path))
    assert not second["initialized"]
    assert git_tree.init_repository(str(path))["path"] == str(path)
    with pytest.raises(git_tree.GitError, match="上级目录不可用"):
        git_tree.init_repository(str(tmp_path / "absent" / "child"))


@pytest.fixture
def api(tmp_path, monkeypatch):
    database = tmp_path / "db.sqlite3"

    @contextmanager
    def connect():
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    app = FastAPI()
    with connect() as conn:
        kanban.init(conn)
    kanban.register(app, connect)
    import main
    main.register_routes if False else None
    # The settings endpoints live in create_app; use its database-backed route setup.
    from main import create_app
    client = TestClient(create_app(database))
    yield client, connect
    client.close()


def test_project_folder_apis(api, tmp_path, monkeypatch):
    client, _ = api
    monkeypatch.setattr(git_tree, "pick_folder_dialog", lambda **kwargs: "")
    assert client.post("/api/kanban/projects/pick-folder").json()["cancelled"]
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", str(repo)], check=True, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    monkeypatch.setattr(git_tree, "pick_folder_dialog", lambda **kwargs: str(repo))
    assert client.post("/api/kanban/projects/pick-folder").json()["is_git_repo"]
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(git_tree, "pick_folder_dialog", lambda **kwargs: str(empty))
    assert client.post("/api/kanban/projects/pick-folder").json()["is_empty"]
    assert client.post("/api/kanban/projects/inspect", json={"path": str(empty)}).json()["exists"]


def test_settings_only_initializes_when_requested(api, tmp_path):
    client, _ = api
    folder = tmp_path / "plain"
    folder.mkdir()
    rejected = client.put("/api/kanban/settings", json={"repo": str(folder), "init_git": False})
    assert rejected.status_code == 422
    assert not (folder / ".git").exists()
    saved = client.put("/api/kanban/settings", json={"repo": str(folder), "init_git": True})
    assert saved.status_code == 200
    assert saved.json()["repo"] == str(folder)
    assert (folder / ".git").is_dir()
