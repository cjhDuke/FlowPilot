import json
import sqlite3
import subprocess
from contextlib import closing, contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import github_issues
import kanban
import providers
from main import create_app


AUTH = {"Authorization": "Bearer ephemeral-test-key"}
CONNECTION = {
    "protocol": "openai",
    "base_url": "https://gateway.example.com/v1",
    "model": "split-model",
}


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


@pytest.fixture
def api_service(tmp_path):
    database = tmp_path / "kanban-api.sqlite3"
    with TestClient(create_app(database)) as client:
        yield client, database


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


def test_agent_decomposition_creates_only_atomic_backlog_cards(api_service, monkeypatch):
    client, database = api_service
    calls = []
    project_repo = str(database.parent / "project-a")

    def complete(connection, key, messages, max_tokens, **options):
        calls.append((connection.model_dump(), key, messages, max_tokens, options))
        reply = {
            "items": [
                {
                    "title": "实现看板 Agent 选择器",
                    "detail": "在选择器中列出已配置的 Agent，并显示供应商与模型；验收标准为只展示可用于推理的配置。",
                    "priority": "high",
                    "tags": ["前端"],
                },
                {
                    "title": "接通一次性需求拆解接口",
                    "detail": "调用所选 Agent 生成自包含原子需求并写入待办；不保存父需求或模型对话。",
                    "priority": "low",
                    "tags": ["后端", "看板"],
                },
            ]
        }
        return {"choices": [{"message": {"content": "```json\n" + json.dumps(reply, ensure_ascii=False) + "\n```"}}]}

    monkeypatch.setattr(providers, "complete", complete)
    raw_title = "不应保存的父需求原文-9471"
    response = client.post("/api/kanban/decompose", headers=AUTH, json={
        "title": raw_title,
        "detail": "需要完成前端选择器和后端拆解接口。",
        "priority": "high",
        "assignee": "Codex",
        "tags": ["看板", "协作"],
        "project_repo": project_repo,
        "connection": CONNECTION,
    })

    assert response.status_code == 201
    items = response.json()["items"]
    assert [item["title"] for item in items] == ["实现看板 Agent 选择器", "接通一次性需求拆解接口"]
    assert all(item["status"] == "backlog" for item in items)
    assert [item["position"] for item in items] == [1000, 2000]
    assert all(item["assignee"] == "Codex" for item in items)
    assert items[0]["tags"] == ["看板", "协作", "前端"]
    assert items[1]["tags"] == ["看板", "协作", "后端"]
    assert items[0]["priority"] == "high" and items[1]["priority"] == "low"
    assert all(item["project_repo"] == project_repo for item in items)
    assert len(calls) == 1
    connection, key, messages, max_tokens, options = calls[0]
    assert connection["model"] == "split-model" and key == "ephemeral-test-key"
    assert [message["role"] for message in messages] == ["system", "user"]
    assert json.loads(messages[-1]["content"])["requirement"]["title"] == raw_title
    assert max_tokens == 4096 and options["response_format"] == {"type": "json_object"}
    stored = client.get("/api/kanban").json()
    assert len(stored) == 2
    assert raw_title.encode("utf-8") not in database.read_bytes()
    assert b"ephemeral-test-key" not in database.read_bytes()


def test_agent_decomposition_requires_key_and_rejects_invalid_reply(api_service, monkeypatch):
    client, _ = api_service
    calls = []

    def complete(*args, **kwargs):
        calls.append((args, kwargs))
        return {"choices": [{"message": {"content": '{"items":[]}'}}]}

    monkeypatch.setattr(providers, "complete", complete)
    body = {
        "title": "拆分需求",
        "detail": "",
        "connection": CONNECTION,
    }
    assert client.post("/api/kanban/decompose", json=body).status_code == 401
    assert calls == []
    response = client.post("/api/kanban/decompose", headers=AUTH, json=body)
    assert response.status_code == 422
    assert "未写入看板" in response.json()["detail"]
    assert client.get("/api/kanban").json() == []


def test_decode_decomposition_normalizes_duplicates_and_tags():
    items = kanban.decode_decomposition(json.dumps({
        "items": [
            {"title": " 原子需求 ", "detail": " 自包含说明 ", "priority": "unknown", "tags": [" UI ", "", 3]},
            {"title": "原子需求", "detail": "自包含说明", "priority": "high", "tags": ["重复"]},
        ],
    }, ensure_ascii=False), "low")
    assert len(items) == 1
    assert items[0].title == "原子需求"
    assert items[0].detail == "自包含说明"
    assert items[0].priority == "low"
    assert items[0].tags == ["UI"]


def _git(repo, *args):
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _claim_repository(tmp_path):
    remote = tmp_path / "remote.git"
    created = subprocess.run(
        ["git", "init", "--bare", "-b", "main", str(remote)],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert created.returncode == 0, created.stderr
    repo = tmp_path / "demo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "FlowPilot Test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("initial\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "initial")
    _git(repo, "remote", "add", "origin", str(remote))
    _git(repo, "push", "-u", "origin", "main")
    return repo, remote


def test_claim_requires_matching_main_then_creates_branch_and_worktree(api_service, tmp_path):
    client, _ = api_service
    repo, remote = _claim_repository(tmp_path)
    legacy = client.post("/api/kanban", json={"title": "未绑定项目的旧需求"}).json()
    target = tmp_path / "claimed-worktree"
    assert client.post(f"/api/kanban/{legacy['id']}/claim", json={
        "path": str(target),
    }).status_code == 409
    configured = client.put("/api/kanban/settings", json={"repo": str(repo)})
    assert configured.status_code == 200
    assert configured.json()["repo"] == str(repo)
    assert client.get("/api/kanban/settings").json()["repo"] == str(repo)
    assert client.put("/api/kanban/settings", json={
        "repo": str(tmp_path / "missing"),
    }).status_code == 422
    card = client.post("/api/kanban", json={
        "title": "领取后创建 worktree", "project_repo": str(repo),
    }).json()

    other = tmp_path / "other"
    cloned = subprocess.run(
        ["git", "clone", str(remote), str(other)],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert cloned.returncode == 0, cloned.stderr
    _git(other, "config", "user.name", "FlowPilot Test")
    _git(other, "config", "user.email", "test@example.com")
    (other / "remote.txt").write_text("remote advance\n", encoding="utf-8")
    _git(other, "add", "remote.txt")
    _git(other, "commit", "-m", "advance remote main")
    _git(other, "push", "origin", "main")

    blocked = client.post(f"/api/kanban/{card['id']}/claim", json={
        "path": str(target),
    })
    assert blocked.status_code == 422
    assert "本地 main" in blocked.json()["detail"]
    assert target.exists() is False
    assert next(item for item in client.get("/api/kanban").json()
                if item["id"] == card["id"])["status"] == "backlog"

    _git(repo, "merge", "--ff-only", "origin/main")
    claimed = client.post(f"/api/kanban/{card['id']}/claim", json={
        "path": str(target), "branch": "feature/agent-named",
    })
    assert claimed.status_code == 200, claimed.text
    saved = claimed.json()
    assert saved["status"] == "doing"
    assert saved["repo"] == str(repo)
    assert saved["branch"] == "feature/agent-named"
    assert saved["worktree"] == str(target)
    assert target.is_dir()
    assert _git(target, "rev-parse", "HEAD") == _git(repo, "rev-parse", "main")
    assert _git(target, "branch", "--show-current") == saved["branch"]
    assert client.post(f"/api/kanban/{card['id']}/claim", json={
        "path": str(target),
    }).status_code == 409


def test_boards_switch_by_project_and_keep_empty_projects(api_service, tmp_path):
    client, _ = api_service
    first_root = tmp_path / "first"
    second_root = tmp_path / "second"
    first_root.mkdir()
    second_root.mkdir()
    first, _ = _claim_repository(first_root)
    second, _ = _claim_repository(second_root)
    assert client.put("/api/kanban/settings", json={"repo": str(first)}).status_code == 200
    assert client.put("/api/kanban/settings", json={"repo": str(second)}).status_code == 200
    client.post("/api/kanban", json={"title": "项目一需求", "project_repo": str(first)})
    client.post("/api/kanban", json={"title": "项目二需求", "project_repo": str(second)})
    assert [item["title"] for item in client.get(
        "/api/kanban", params={"repo": str(first)}).json()] == ["项目一需求"]
    assert [item["title"] for item in client.get(
        "/api/kanban", params={"repo": str(second)}).json()] == ["项目二需求"]
    projects = client.get("/api/kanban/projects").json()["items"]
    assert str(first) in projects and str(second) in projects


def test_legacy_cards_inherit_the_only_claimed_project():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute(
        """CREATE TABLE requirement (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL, priority TEXT NOT NULL, assignee TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '[]', repo TEXT NOT NULL DEFAULT '',
            branch TEXT NOT NULL DEFAULT '', worktree TEXT NOT NULL DEFAULT '',
            position REAL NOT NULL DEFAULT 0, created TEXT NOT NULL, updated TEXT NOT NULL
        )"""
    )
    stamp = "2026-01-01T00:00:00+00:00"
    connection.executemany(
        "INSERT INTO requirement VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("claimed", "已领取", "", "doing", "medium", "", "[]", r"D:\repo\qixi", "feat/a", r"D:\wt", 1000, stamp, stamp),
            ("backlog", "未领取", "", "backlog", "medium", "", "[]", "", "", "", 2000, stamp, stamp),
        ],
    )
    kanban.init(connection)
    rows = {row["id"]: row["project_repo"] for row in connection.execute(
        "SELECT id,project_repo FROM requirement")}
    assert rows == {"claimed": r"D:\repo\qixi", "backlog": r"D:\repo\qixi"}


def test_agent_names_are_one_shot_and_normalized(api_service, monkeypatch):
    client, database = api_service
    card = client.post("/api/kanban", json={
        "title": "Agent 命名分支与 worktree",
        "detail": "只生成名称，不改需求状态。",
    }).json()
    calls = []

    def complete(connection, key, messages, max_tokens, **options):
        calls.append((connection.model_dump(), key, messages, max_tokens, options))
        return {"choices": [{"message": {"content": json.dumps({
            "branch": "feat/ Agent Split!!",
            "worktree_name": "Agent Split 42",
        })}}]}

    monkeypatch.setattr(providers, "complete", complete)
    response = client.post(
        f"/api/kanban/{card['id']}/suggest-names", headers=AUTH,
        json={"connection": CONNECTION},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "branch": "feat/agent-split",
        "worktree_name": "agent-split-42",
    }
    assert len(calls) == 1
    connection, key, messages, max_tokens, options = calls[0]
    assert connection["model"] == "split-model" and key == "ephemeral-test-key"
    assert max_tokens == 300 and options["response_format"] == {"type": "json_object"}
    sent = json.loads(messages[-1]["content"])["requirement"]
    assert sent == {"title": card["title"], "detail": card["detail"]}
    stored = next(item for item in client.get("/api/kanban").json() if item["id"] == card["id"])
    assert stored["status"] == "backlog" and stored["branch"] == ""
    assert b"agent-split-42" not in database.read_bytes()


def test_init_migrates_status_check_and_adds_github_columns():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute(
        """CREATE TABLE requirement (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL CHECK(status IN ('backlog','doing','review','done')),
            priority TEXT NOT NULL CHECK(priority IN ('high','medium','low')),
            assignee TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '[]',
            repo TEXT NOT NULL DEFAULT '', branch TEXT NOT NULL DEFAULT '',
            worktree TEXT NOT NULL DEFAULT '', position REAL NOT NULL DEFAULT 0,
            created TEXT NOT NULL, updated TEXT NOT NULL
        )"""
    )
    stamp = "2026-01-01T00:00:00+00:00"
    connection.execute(
        "INSERT INTO requirement VALUES('old','旧需求','','backlog','medium','','[]','','','',1000,?,?)",
        (stamp, stamp),
    )
    kanban.init(connection)
    connection.execute(
        """INSERT INTO requirement
           (id,title,detail,status,priority,assignee,tags,position,created,updated)
           VALUES('ready','待合并','','ready','medium','','[]',2000,?,?)""",
        (stamp, stamp),
    )
    row = connection.execute(
        "SELECT source,github_repo,github_number,github_url FROM requirement WHERE id='ready'"
    ).fetchone()
    assert row["source"] == "local"
    assert row["github_repo"] == "" and row["github_number"] is None and row["github_url"] == ""
    assert connection.execute("SELECT COUNT(*) FROM requirement").fetchone()[0] == 2


def test_github_board_sync_maps_issues_and_preserves_local_links(api_service, tmp_path, monkeypatch):
    client, database = api_service
    repo, _ = _claim_repository(tmp_path)
    local = client.post("/api/kanban", json={
        "title": "本机需求", "project_repo": str(repo),
    })
    assert local.status_code == 201
    saved = client.put("/api/kanban/settings", json={
        "repo": str(repo), "source": "github",
    })
    assert saved.status_code == 200
    assert saved.json()["source"] == "github"
    assert client.get("/api/kanban", params={"repo": str(repo)}).json() == []

    review_raw = {
        "number": 1, "title": "待验收需求", "body": "### 验收标准\n\n- [ ] 可同步",
        "state": "open",
        "labels": [{"name": "fp:review"}, {"name": "priority:high"}, {"name": "UI"}],
        "assignees": [{"login": "octocat"}],
        "html_url": "https://github.com/acme/demo/issues/1",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    done_raw = {
        "number": 2, "title": "已完成需求", "body": "", "state": "closed",
        "labels": [{"name": "priority:low"}], "assignees": [{"login": "octocat"}],
        "html_url": "https://github.com/acme/demo/issues/2",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    repo_info = {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"}

    def pull(conn, repo_path, remote="upstream"):
        return {"repository": repo_info, "issues": [
            github_issues.normalize_issue(review_raw, "acme/demo"),
            github_issues.normalize_issue(done_raw, "acme/demo"),
        ]}

    monkeypatch.setattr(github_issues, "pull_issues", pull)
    first = client.post("/api/kanban/github/sync", json={})
    assert first.status_code == 200, first.text
    assert first.json()["repository"] == "acme/demo"
    assert first.json()["imported"] == 2 and first.json()["updated"] == 0

    items = client.get("/api/kanban", params={"repo": str(repo)}).json()
    by_title = {item["title"]: item for item in items}
    review = by_title["待验收需求"]
    assert review["source"] == "github"
    assert review["status"] == "review"
    assert review["priority"] == "high"
    assert review["assignee"] == "octocat"
    assert review["tags"] == ["UI"]
    assert review["github_number"] == 1
    assert review["github_url"] == "https://github.com/acme/demo/issues/1"
    assert review["project_repo"] == str(repo)
    assert by_title["已完成需求"]["status"] == "done"

    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE requirement SET branch=?,worktree=? WHERE github_number=1",
            ("feat/online-pool", str(tmp_path / "wt")),
        )
    review_raw["title"] = "待验收需求（更新）"
    second = client.post("/api/kanban/github/sync", json={})
    assert second.status_code == 200, second.text
    assert second.json()["updated"] == 1 and second.json()["unchanged"] == 1
    updated = next(
        item for item in client.get("/api/kanban", params={"repo": str(repo)}).json()
        if item["github_number"] == 1
    )
    assert updated["title"] == "待验收需求（更新）"
    assert updated["branch"] == "feat/online-pool"
    assert updated["worktree"] == str(tmp_path / "wt")

    restored = client.put("/api/kanban/settings", json={
        "repo": str(repo), "source": "local",
    })
    assert restored.status_code == 200
    assert [item["title"] for item in client.get(
        "/api/kanban", params={"repo": str(repo)}).json()] == ["本机需求"]


def test_github_board_settings_report_selected_remote_target(api_service, tmp_path):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    _git(repo, "remote", "set-url", "origin", "https://github.com/acme/demo.git")
    _git(repo, "remote", "add", "upstream", "https://github.com/other/demo.git")
    saved = client.put("/api/kanban/settings", json={
        "repo": str(repo), "source": "github", "github_remote": "origin",
    })
    assert saved.status_code == 200, saved.text
    target = saved.json()["github_target"]
    assert target["full_name"] == "acme/demo"
    assert target["remote"] == "origin"
    assert saved.json()["github_remote"] == "origin"
    switched = client.put("/api/kanban/settings", json={
        "repo": str(repo), "source": "github", "github_remote": "upstream",
    })
    assert switched.status_code == 200, switched.text
    assert switched.json()["github_target"]["full_name"] == "other/demo"
    assert switched.json()["github_target"]["remote"] == "upstream"
    loaded = client.get("/api/kanban/settings").json()
    assert loaded["github_remote"] == "upstream"
    assert loaded["github_target"]["full_name"] == "other/demo"


def test_github_board_writes_go_through_issue_api(api_service, tmp_path, monkeypatch):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    saved = client.put("/api/kanban/settings", json={
        "repo": str(repo), "source": "github",
    })
    assert saved.status_code == 200
    monkeypatch.setattr(github_issues, "current_login", lambda conn: "octocat")
    creates = []

    def create_issue(conn, repo_path, card, remote="upstream"):
        creates.append(card)
        return github_issues.normalize_issue({
            "number": 5, "title": card["title"], "body": card["detail"], "state": "open",
            "labels": [{"name": "fp:doing"}, {"name": "priority:medium"}],
            "assignees": [{"login": card["assignee"]}],
            "html_url": "https://github.com/acme/demo/issues/5",
            "created_at": "2026-12-17T08:00:00Z",
            "updated_at": "2026-12-17T09:00:00Z",
        }, "acme/demo")

    monkeypatch.setattr(github_issues, "create_issue", create_issue)
    created = client.post("/api/kanban", json={
        "title": "新需求", "detail": "说明", "status": "doing", "project_repo": str(repo),
    })
    assert created.status_code == 201, created.text
    card = created.json()
    assert card["source"] == "github" and card["github_number"] == 5
    assert card["status"] == "doing" and card["assignee"] == "octocat"
    assert creates[0]["assignee"] == "octocat"

    updates = []

    def update_issue(conn, repo_path, card_data, remote="upstream"):
        updates.append(card_data)
        return github_issues.normalize_issue({
            "number": 5, "title": card_data["title"], "body": card_data["detail"],
            "state": "open",
            "labels": [{"name": "fp:ready"}, {"name": "priority:high"}, {"name": "UI"}],
            "assignees": [{"login": card_data["assignee"]}],
            "html_url": "https://github.com/acme/demo/issues/5",
            "created_at": "2026-12-17T08:00:00Z",
            "updated_at": "2026-12-17T10:00:00Z",
        }, "acme/demo")

    monkeypatch.setattr(github_issues, "update_issue", update_issue)
    patched = client.patch(f"/api/kanban/{card['id']}", json={
        "status": "ready", "priority": "high", "tags": ["UI"],
    })
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["status"] == "ready" and body["priority"] == "high" and body["tags"] == ["UI"]
    assert updates[-1]["github_number"] == 5 and updates[-1]["status"] == "ready"

    pushed = len(updates)
    moved = client.patch(f"/api/kanban/{card['id']}", json={"position": 500})
    assert moved.status_code == 200 and len(updates) == pushed
    deleted = client.delete(f"/api/kanban/{card['id']}")
    assert deleted.status_code == 409
    assert "GitHub" in deleted.json()["detail"]


def test_github_board_claim_assigns_current_user_before_worktree(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    client.put("/api/kanban/settings", json={"repo": str(repo), "source": "github"})
    raw = {
        "number": 9, "title": "领取测试", "body": "", "state": "open",
        "labels": [{"name": "priority:medium"}], "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/9",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"},
        "issues": [github_issues.normalize_issue(raw, "acme/demo")],
    })
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200
    card = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]
    assert card["status"] == "backlog" and card["assignee"] == ""

    updates = []
    monkeypatch.setattr(github_issues, "current_login", lambda conn: "octocat")

    def update_issue(conn, repo_path, card_data, remote="upstream"):
        updates.append(card_data)
        return github_issues.normalize_issue({
            "number": 9, "title": card_data["title"], "body": card_data["detail"],
            "state": "open",
            "labels": [{"name": "fp:doing"}, {"name": "priority:medium"}],
            "assignees": [{"login": card_data["assignee"] or "octocat"}],
            "html_url": "https://github.com/acme/demo/issues/9",
            "created_at": "2026-12-17T08:00:00Z",
            "updated_at": "2026-12-17T10:00:00Z",
        }, "acme/demo")

    monkeypatch.setattr(github_issues, "update_issue", update_issue)
    target = tmp_path / "github-claim-worktree"
    claimed = client.post(f"/api/kanban/{card['id']}/claim", json={
        "path": str(target), "branch": "feat/github-claim",
    })
    assert claimed.status_code == 200, claimed.text
    saved = claimed.json()
    assert saved["status"] == "doing" and saved["assignee"] == "octocat"
    assert target.is_dir()
    assert updates[0]["status"] == "doing" and updates[0]["assignee"] == "octocat"


def test_github_board_decomposition_creates_issues(api_service, tmp_path, monkeypatch):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    client.put("/api/kanban/settings", json={"repo": str(repo), "source": "github"})
    created = []

    def create_issue(conn, repo_path, card, remote="upstream"):
        number = len(created) + 1
        created.append(card)
        return github_issues.normalize_issue({
            "number": number, "title": card["title"], "body": card["detail"],
            "state": "open",
            "labels": [{"name": "priority:medium"}, *[{"name": tag} for tag in card["tags"]]],
            "assignees": [],
            "html_url": f"https://github.com/acme/demo/issues/{number}",
            "created_at": "2026-12-17T08:00:00Z",
            "updated_at": "2026-12-17T09:00:00Z",
        }, "acme/demo")

    monkeypatch.setattr(github_issues, "create_issue", create_issue)

    def complete(connection, key, messages, max_tokens, **options):
        return {"choices": [{"message": {"content": json.dumps({"items": [
            {"title": "第一条", "detail": "可独立验收", "priority": "medium", "tags": ["UI"]},
            {"title": "第二条", "detail": "也可独立验收", "priority": "low", "tags": []},
        ]})}}]}

    monkeypatch.setattr(providers, "complete", complete)
    response = client.post("/api/kanban/decompose", headers=AUTH, json={
        "title": "拆成两条", "detail": "说明", "project_repo": str(repo),
        "connection": CONNECTION,
    })
    assert response.status_code == 201, response.text
    items = response.json()["items"]
    assert len(items) == 2 and len(created) == 2
    assert all(item["source"] == "github" and item["github_number"] for item in items)
    assert items[0]["tags"] == ["UI"]
