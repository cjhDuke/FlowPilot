import json
import sqlite3
import subprocess
import threading
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import github_issues
import github_issue_attachments
import github_issue_sync
import github_pr
import git_tree
import kanban
import main_agents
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
            "status": "ready", "priority": "medium", "assignee": "Claude Code",
        })
        assert updated.status_code == 200
        assert updated.json()["status"] == "ready"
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
                    "detail": "调用所选 Agent 生成自包含子需求并写入待办；不保存父需求或模型对话。验收方式：提交需求后卡片出现在待办。",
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
    system_prompt = messages[0]["content"]
    assert "按可验收的功能点拆分" in system_prompt
    assert "不要事无巨细" in system_prompt
    assert "各自的 worktree 和分支" in system_prompt
    assert "不需要考虑文件冲突" in system_prompt
    assert "怎么验收" in system_prompt
    assert '"requirement"' in system_prompt and '"acceptance"' in system_prompt
    assert '"key"' in system_prompt and "existing_task_keys" in system_prompt
    assert "1A、1B" in system_prompt and "2A" in system_prompt
    assert "看到什么" in system_prompt
    assert "怎么操作" in system_prompt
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
            {"title": " 原子需求 ", "detail": " 自包含说明；验收方式：按步骤操作得到预期结果 ", "priority": "unknown", "tags": [" UI ", "", 3]},
            {"title": "原子需求", "detail": "自包含说明；验收方式：按步骤操作得到预期结果", "priority": "high", "tags": ["重复"]},
        ],
    }, ensure_ascii=False), "low")
    assert len(items) == 1
    assert items[0].title == "原子需求"
    assert items[0].detail == "自包含说明；验收方式：按步骤操作得到预期结果"
    assert items[0].priority == "low"
    assert items[0].tags == ["UI"]


def test_decode_decomposition_composes_concise_requirement_and_acceptance():
    items = kanban.decode_decomposition(json.dumps({
        "items": [{
            "title": "看板支持删除需求",
            "requirement": "本地模式下可以删除不需要的需求。",
            "acceptance": "打开本地需求点击删除并确认，卡片从看板消失。",
            "priority": "high",
            "tags": ["看板"],
        }],
    }, ensure_ascii=False))
    assert len(items) == 1
    assert items[0].detail == (
        "需求：本地模式下可以删除不需要的需求。\n"
        "验收：打开本地需求点击删除并确认，卡片从看板消失。"
    )


def test_decode_decomposition_rejects_items_without_acceptance():
    with pytest.raises(kanban.DecompositionError) as error:
        kanban.decode_decomposition(json.dumps({
            "items": [{
                "title": "只有实现描述",
                "detail": "新增一个字段并调整内部函数。",
            }],
        }, ensure_ascii=False))
    assert "验收方式" in str(error.value)


def test_decode_decomposition_rejects_structured_item_without_steps():
    with pytest.raises(kanban.DecompositionError) as error:
        kanban.decode_decomposition(json.dumps({
            "items": [{
                "title": "只有一句需求",
                "requirement": "用户能使用某个功能。",
                "acceptance": [],
            }],
        }, ensure_ascii=False))
    assert "验收" in str(error.value)


def test_decode_decomposition_computes_parallel_and_serial_stages():
    items = kanban.decode_decomposition(json.dumps({
        "items": [
            {
                "key": "1A",
                "title": "实现主功能",
                "requirement": "用户能使用主功能。",
                "acceptance": ["打开页面点击主功能 → 看到结果。"],
            },
            {
                "key": "2A",
                "title": "补充独立入口",
                "requirement": "用户可以打开独立入口。",
                "acceptance": ["进入独立入口 → 页面正常打开。"],
            },
            {
                "key": "1B",
                "title": "主功能串联导出",
                "requirement": "主功能的结果可以导出。",
                "acceptance": ["完成主功能操作后点击导出 → 得到结果文件。"],
            },
        ],
    }, ensure_ascii=False))
    stages = {item.plan_key: item.stage for item in items}
    assert stages == {"1A": 1, "2A": 1, "1B": 2}
    assert next(item for item in items if item.plan_key == "1B").depends_on == ["1A"]


def test_decode_decomposition_accepts_keyed_items_object():
    item = {
        "title": "可见功能",
        "requirement": "用户能看到结果。",
        "acceptance": ["打开页面 → 看到结果。"],
    }
    items = kanban.decode_decomposition(json.dumps({
        "1A": item,
        "2A": {**item, "title": "并行功能"},
        "1B": {**item, "title": "后续功能"},
    }, ensure_ascii=False))
    assert [entry.plan_key for entry in items] == ["1A", "2A", "1B"]
    assert {entry.plan_key: entry.stage for entry in items} == {"1A": 1, "2A": 1, "1B": 2}


def test_decode_decomposition_allows_more_than_eight_items():
    items = kanban.decode_decomposition(json.dumps({
        "items": [
            {
                "key": f"{index}A",
                "title": f"功能 {index}",
                "requirement": f"用户能使用功能 {index}。",
                "acceptance": f"打开功能 {index}，看到结果。",
            }
            for index in range(1, 11)
        ],
    }, ensure_ascii=False))
    assert len(items) == 10
    assert [item.plan_key for item in items] == [f"{index}A" for index in range(1, 11)]


def test_generate_decomposition_retries_once_after_invalid_reply(monkeypatch):
    calls = []
    valid = {"items": [{
        "key": "1A",
        "title": "可见功能",
        "requirement": "用户能看到结果。",
        "acceptance": ["打开页面 → 看到结果。"],
        "priority": "medium", "tags": [],
    }]}
    replies = [
        {"choices": [{"message": {"content": '{"items":[]}'}}]},
        {"choices": [{"message": {"content": json.dumps(valid, ensure_ascii=False)}}]},
    ]

    def complete(*args, **kwargs):
        calls.append(args)
        return replies[len(calls) - 1]

    monkeypatch.setattr(providers, "complete", complete)

    class Session:
        connection = "connection"
        key = "key"

    class Body:
        title = "拆解测试"
        detail = "说明"
        priority = "medium"
        tags = []

    items = kanban.generate_decomposition(Session(), Body(), existing_keys=["1A", "1B"])
    assert len(calls) == 2
    assert items[0].plan_key == "1A"
    assert "上一次输出无法写入看板" in calls[1][2][1]["content"]
    first_payload = json.loads(calls[0][2][1]["content"])
    assert first_payload["existing_task_keys"] == ["1A", "1B"]


def test_decode_decomposition_rejects_invalid_numbered_chains():
    base = {
        "title": "功能",
        "requirement": "用户能看到结果。",
        "acceptance": ["打开页面 → 看到结果。"],
    }
    with pytest.raises(kanban.DecompositionError):
        kanban.decode_decomposition(json.dumps({"items": [
            {**base, "key": "1B"},
        ]}, ensure_ascii=False))
    with pytest.raises(kanban.DecompositionError):
        kanban.decode_decomposition(json.dumps({"items": [
            {**base, "key": "1A"},
            {**base, "title": "功能 2", "key": "1A"},
        ]}, ensure_ascii=False))
    with pytest.raises(kanban.DecompositionError):
        kanban.decode_decomposition(json.dumps({"items": [
            {**base, "key": "S1"},
        ]}, ensure_ascii=False))


def test_claim_blocks_dependent_subrequirement_until_done(api_service):
    client, database = api_service
    with sqlite3.connect(database) as conn:
        now = kanban._now()
        for item_id, key, stage, depends_on in (
            ("dep-1a", "1A", 1, "[]"),
            ("dep-1b", "1B", 2, '["1A"]'),
        ):
            conn.execute(
                """INSERT INTO requirement(
                     id,title,detail,status,priority,assignee,tags,plan_group,plan_key,
                     stage,depends_on,position,created,updated
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    item_id, f"子需求 {key}", "需求：示例。\n\n验收：\n1. 操作 → 结果。",
                    "backlog", "medium", "", "[]", "group-1", key, stage, depends_on,
                    1000.0 if key == "1A" else 2000.0, now, now,
                ),
            )
        conn.commit()
    blocked = client.post("/api/kanban/dep-1b/claim", json={
        "branch": "requirement/dep-1b", "path": "",
    })
    assert blocked.status_code == 409
    assert "1A" in blocked.json()["detail"]
    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE requirement SET status='done' WHERE id='dep-1a'")
        conn.commit()
    unblocked = client.post("/api/kanban/dep-1b/claim", json={
        "branch": "requirement/dep-1b", "path": "",
    })
    assert unblocked.status_code == 409
    assert "先完成 1A" not in unblocked.json()["detail"]


def test_plan_keys_ignore_completed_requirements(api_service):
    client, database = api_service
    with sqlite3.connect(database) as conn:
        conn.row_factory = sqlite3.Row
        now = kanban._now()
        for item_id, key, status, position in (
            ("key-1a", "1A", "done", 1000.0),
            ("key-1b", "1B", "backlog", 2000.0),
            ("key-2a", "2A", "doing", 3000.0),
        ):
            conn.execute(
                """INSERT INTO requirement(
                     id,title,detail,status,priority,assignee,tags,plan_group,plan_key,
                     stage,depends_on,position,created,updated
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    item_id, key, "需求：示例。\n\n验收：\n1. 操作 → 结果。",
                    status, "medium", "", "[]", "group-1", key, 1, "[]",
                    position, now, now,
                ),
            )
        conn.commit()

        class Body:
            project_repo = ""

        assert kanban.plan_keys_for_board(conn, Body()) == ["1B", "2A"]


def test_remap_plan_keys_avoids_occupied_track_numbers():
    items = kanban.decode_decomposition(json.dumps({
        "items": [
            {
                "key": "1A", "title": "任务一",
                "requirement": "用户能看到任务一。",
                "acceptance": ["打开任务一 → 看到结果。"],
            },
            {
                "key": "1B", "title": "任务二",
                "requirement": "用户能看到任务二。",
                "acceptance": ["完成任务一后打开任务二 → 看到结果。"],
            },
            {
                "key": "2A", "title": "任务三",
                "requirement": "用户能看到任务三。",
                "acceptance": ["打开任务三 → 看到结果。"],
            },
        ],
    }, ensure_ascii=False))
    remapped = kanban._remap_plan_keys(items, ["1A", "1B"])
    assert [item.plan_key for item in remapped] == ["2A", "2B", "3A"]
    assert remapped[1].depends_on == ["2A"]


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


def _github_test_issue(number, title=None, **overrides):
    issue = {
        "number": number,
        "title": title or f"GitHub Issue {number}",
        "body": f"远端说明 {number}",
        "state": "open",
        "labels": [
            {"name": "fp:approved"},
            {"name": "priority:medium"},
        ],
        "assignees": [],
        "html_url": f"https://github.com/acme/demo/issues/{number}",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    issue.update(overrides)
    return issue


def _fork_claim_repository(tmp_path):
    upstream = tmp_path / "fork-upstream.git"
    created = subprocess.run(
        ["git", "init", "--bare", "-b", "main", str(upstream)],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert created.returncode == 0, created.stderr
    seed = tmp_path / "fork-seed"
    seeded = subprocess.run(
        ["git", "clone", str(upstream), str(seed)],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert seeded.returncode == 0, seeded.stderr
    _git(seed, "config", "user.name", "FlowPilot Test")
    _git(seed, "config", "user.email", "test@example.com")
    (seed / "README.md").write_text("initial\n", encoding="utf-8")
    _git(seed, "add", "README.md")
    _git(seed, "commit", "-m", "initial")
    _git(seed, "push", "-u", "origin", "main")
    fork = tmp_path / "fork.git"
    forked = subprocess.run(
        ["git", "clone", "--bare", str(upstream), str(fork)],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert forked.returncode == 0, forked.stderr
    repo = tmp_path / "fork-demo"
    cloned = subprocess.run(
        ["git", "clone", str(fork), str(repo)],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert cloned.returncode == 0, cloned.stderr
    _git(repo, "config", "user.name", "FlowPilot Test")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "remote", "add", "upstream", str(upstream))
    writer = tmp_path / "fork-upstream-writer"
    writable = subprocess.run(
        ["git", "clone", str(upstream), str(writer)],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert writable.returncode == 0, writable.stderr
    _git(writer, "config", "user.name", "FlowPilot Test")
    _git(writer, "config", "user.email", "test@example.com")
    return repo, fork, writer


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

    original = _git(repo, "rev-parse", "main")
    readme = repo / "README.md"
    readme.write_text("local edits", encoding="utf-8")
    blocked = client.post(f"/api/kanban/{card['id']}/claim", json={"path": str(target), "sync_main": True})
    assert blocked.status_code == 422 and "未提交" in blocked.json()["detail"]
    assert _git(repo, "rev-parse", "main") == original and not target.exists()
    assert readme.read_text(encoding="utf-8") == "local edits"
    readme.write_text("initial\n", encoding="utf-8")
    target.mkdir(parents=True, exist_ok=True)
    claimed = client.post(f"/api/kanban/{card['id']}/claim", json={
        "path": str(target), "branch": "feature/agent-named", "sync_main": True,
    })
    assert claimed.status_code == 200, claimed.text
    saved = claimed.json()
    assert saved["status"] == "doing"
    assert saved["repo"] == str(repo)
    assert saved["branch"] == "feature/agent-named"
    worktree_path = target / "feature-agent-named"
    assert saved["worktree"] == str(worktree_path)
    assert worktree_path.is_dir()
    assert _git(repo, "rev-parse", "main") == _git(other, "rev-parse", "main")
    assert _git(worktree_path, "rev-parse", "HEAD") == _git(repo, "rev-parse", "main")
    assert _git(worktree_path, "branch", "--show-current") == saved["branch"]
    repeated = client.post(f"/api/kanban/{card['id']}/claim", json={
        "path": str(target),
    })
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["main_agent_id"] == saved["main_agent_id"]
    assert repeated.json()["branch"] == saved["branch"]
    assert repeated.json()["worktree"] == saved["worktree"]
    other_card = client.post("/api/kanban", json={
        "title": "不能占用其他需求的 Worktree", "project_repo": str(repo),
    }).json()
    conflict = client.post(f"/api/kanban/{other_card['id']}/claim", json={
        "path": str(target), "branch": "feature/agent-named",
    })
    assert conflict.status_code == 409
    assert "已绑定另一条需求" in conflict.json()["detail"]
    stored = next(
        item for item in client.get("/api/kanban").json()
        if item["id"] == other_card["id"]
    )
    assert stored["status"] == "backlog"


def test_claim_resumes_existing_branch_and_worktree_without_session(api_service, tmp_path):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    assert client.put("/api/kanban/settings", json={"repo": str(repo)}).status_code == 200
    card = client.post("/api/kanban", json={
        "title": "恢复半领取需求", "project_repo": str(repo),
    }).json()
    target = tmp_path / "claim-resume"
    branch = "feature/claim-resume"
    first = client.post(f"/api/kanban/{card['id']}/claim", json={
        "path": str(target), "branch": branch, "sync_main": True,
    })
    assert first.status_code == 200, first.text
    saved = first.json()
    worktree_path = Path(saved["worktree"])
    assert worktree_path.is_dir()

    with client.app.state.connect() as conn:
        conn.execute("DELETE FROM wb_main_agent WHERE id=?", (saved["main_agent_id"],))
        conn.execute(
            """UPDATE requirement
               SET status='doing',assignee='octocat',repo='',branch='',worktree=''
               WHERE id=?""",
            (card["id"],),
        )
        conn.commit()

    resumed = client.post(f"/api/kanban/{card['id']}/claim", json={
        "path": str(target), "branch": branch, "sync_main": True,
    })
    assert resumed.status_code == 200, resumed.text
    result = resumed.json()
    assert result["status"] == "doing"
    assert result["branch"] == branch
    assert result["worktree"] == str(worktree_path)
    assert result["main_agent_id"]
    assert worktree_path.is_dir()
    with client.app.state.connect() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM wb_main_agent WHERE requirement_id=?",
            (card["id"],),
        ).fetchone()[0]
    assert count == 1


def test_claim_syncs_fork_origin_and_local_main_from_upstream(api_service, tmp_path):
    client, _ = api_service
    repo, fork, writer = _fork_claim_repository(tmp_path)
    assert client.put("/api/kanban/settings", json={"repo": str(repo)}).status_code == 200
    card = client.post("/api/kanban", json={
        "title": "Fork 领取同步 main", "project_repo": str(repo),
    }).json()
    (writer / "upstream.txt").write_text("from upstream\n", encoding="utf-8")
    _git(writer, "add", "upstream.txt")
    _git(writer, "commit", "-m", "upstream change")
    _git(writer, "push", "origin", "main")
    upstream_sha = _git(writer, "rev-parse", "HEAD")
    assert _git(fork, "rev-parse", "main") != upstream_sha
    assert _git(repo, "rev-parse", "main") != upstream_sha
    target = tmp_path / "fork-claim-worktree"

    claimed = client.post(f"/api/kanban/{card['id']}/claim", json={
        "path": str(target), "branch": "feat/fork-sync-claim", "sync_main": True,
    })

    assert claimed.status_code == 200, claimed.text
    saved = claimed.json()
    assert saved["status"] == "doing"
    assert _git(fork, "rev-parse", "main") == upstream_sha
    assert _git(repo, "rev-parse", "main") == upstream_sha
    assert _git(repo, "rev-parse", "origin/main") == upstream_sha
    assert _git(saved["worktree"], "rev-parse", "HEAD") == upstream_sha
    assert (Path(saved["worktree"]) / "upstream.txt").read_text(
        encoding="utf-8",
    ) == "from upstream\n"


def test_claim_worktree_reports_progress_for_remote_sync(tmp_path):
    repo, _ = _claim_repository(tmp_path)
    messages = []

    created = git_tree.claim_worktree(
        repo=str(repo), branch="feat/progress-sync",
        path=str(tmp_path / "progress-sync"), sync_main=True,
        progress=messages.append,
    )

    assert messages == [
        "正在同步远端 main…",
        "正在创建或恢复分支与 Worktree…",
    ]
    assert Path(created["path"]).is_dir()


def test_claim_worktree_reports_progress_for_fork_sync(tmp_path):
    repo, _, _ = _fork_claim_repository(tmp_path)
    messages = []

    created = git_tree.claim_worktree(
        repo=str(repo), branch="feat/progress-fork",
        path=str(tmp_path / "progress-fork"), sync_main=True,
        progress=messages.append,
    )

    assert messages == [
        "正在同步上游与 Fork 的 main…",
        "正在创建或恢复分支与 Worktree…",
    ]
    assert Path(created["path"]).is_dir()


def test_claim_worktree_reports_progress_when_checking_remote(tmp_path):
    repo, _ = _claim_repository(tmp_path)
    messages = []

    created = git_tree.claim_worktree(
        repo=str(repo), branch="feat/progress-check",
        path=str(tmp_path / "progress-check"), sync_main=False,
        progress=messages.append,
    )

    assert messages == [
        "正在检查远端 main…",
        "正在创建或恢复分支与 Worktree…",
    ]
    assert Path(created["path"]).is_dir()


def test_claim_worktree_fetches_only_main_without_worktree_status_scans(tmp_path, monkeypatch):
    repo, _ = _claim_repository(tmp_path)
    calls = []
    original_run = git_tree._run

    def tracked_run(base, args, **kwargs):
        calls.append(list(args))
        return original_run(base, args, **kwargs)

    monkeypatch.setattr(git_tree, "_run", tracked_run)
    created = git_tree.claim_worktree(
        repo=str(repo),
        branch="feat/fast-claim",
        path=str(tmp_path / "fast-claim"),
        sync_main=True,
    )

    assert Path(created["path"]).is_dir()
    assert not any(args[:1] == ["status"] for args in calls)
    assert not any(args[:1] == ["for-each-ref"] for args in calls)
    fetches = [args for args in calls if args[:1] == ["fetch"]]
    assert fetches
    assert all(
        "+refs/heads/main:refs/remotes/origin/main" in args
        for args in fetches
    )


def test_claim_worktree_missing_remote_main_does_not_write(tmp_path):
    repo, remote = _claim_repository(tmp_path)
    _git(remote, "update-ref", "-d", "refs/heads/main")
    before = _git(repo, "rev-parse", "refs/heads/main")
    target = tmp_path / "missing-main-worktree"

    with pytest.raises(git_tree.GitError, match="没有 main 分支"):
        git_tree.claim_worktree(
            repo=str(repo),
            branch="feat/missing-main",
            path=str(target),
            sync_main=False,
        )
    assert not target.exists()
    assert _git(repo, "rev-parse", "refs/heads/main") == before

    with pytest.raises(git_tree.GitError, match="没有分支 main，无法同步到本地"):
        git_tree.claim_worktree(
            repo=str(repo),
            branch="feat/missing-main-sync",
            path=str(target),
            sync_main=True,
        )
    assert not target.exists()
    assert _git(repo, "rev-parse", "refs/heads/main") == before


def test_renumber_avoids_writes_when_positions_are_compact(tmp_path):
    database = tmp_path / "renumber.sqlite3"
    with closing(sqlite3.connect(database)) as conn:
        conn.row_factory = sqlite3.Row
        kanban.init(conn)
        now = kanban._now()
        conn.executemany(
            """INSERT INTO requirement
               (id,title,detail,status,priority,assignee,tags,project_repo,
                position,created,updated)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (f"id-{index}", f"title-{index}", "", "backlog", "medium",
                 "", "[]", "", float((index + 1) * 1000), now, now)
                for index in range(20)
            ],
        )
        statements = []
        conn.set_trace_callback(statements.append)
        kanban._renumber(conn, "backlog")
        assert not any(
            "UPDATE requirement SET position" in statement
            for statement in statements
        )

        conn.execute("DELETE FROM requirement WHERE id='id-10'")
        statements.clear()
        kanban._renumber(conn, "backlog")
        position_updates = [
            statement for statement in statements
            if "UPDATE requirement SET position" in statement
        ]
        positions = [
            row["position"]
            for row in conn.execute(
                "SELECT position FROM requirement WHERE status='backlog' "
                "AND deleted_at='' ORDER BY position",
            )
        ]
        conn.set_trace_callback(None)
        assert len(position_updates) == 9
        assert positions == [float((index + 1) * 1000) for index in range(19)]


def test_claim_progress_api_reports_stages_and_clears(api_service, tmp_path, monkeypatch):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    assert client.put("/api/kanban/settings", json={"repo": str(repo)}).status_code == 200
    card = client.post("/api/kanban", json={
        "title": "领取进度反馈", "project_repo": str(repo),
    }).json()
    item_id = card["id"]
    idle = {"active": False, "message": ""}
    assert client.get(f"/api/kanban/{item_id}/claim-progress").json() == idle

    stages = []
    original_candidate = kanban.require_claim_candidate

    def spy_candidate(conn, target_id):
        result = original_candidate(conn, target_id)
        stages.append((
            "prepare",
            client.get(f"/api/kanban/{item_id}/claim-progress").json(),
        ))
        return result

    def fake_worktree(repo=None, branch="", path="", *, sync_main=False, progress=None):
        stages.append((
            "check-main",
            client.get(f"/api/kanban/{item_id}/claim-progress").json(),
        ))
        assert callable(progress)
        progress("正在同步远端 main…")
        stages.append((
            "sync-main",
            client.get(f"/api/kanban/{item_id}/claim-progress").json(),
        ))
        progress("正在创建或恢复分支与 Worktree…")
        stages.append((
            "create-worktree",
            client.get(f"/api/kanban/{item_id}/claim-progress").json(),
        ))
        return {
            "repo": str(repo), "path": str(tmp_path / "fake-worktree"),
            "branch": branch, "mode": "branch", "start": "main",
            "start_sha": "0" * 40, "base": "main", "base_sha": "0" * 40,
            "worktree": {}, "shared_env": None, "reused": False,
        }

    def fake_main_agent(connect, requirement_id, **_):
        stages.append((
            "main-agent",
            client.get(f"/api/kanban/{item_id}/claim-progress").json(),
        ))
        return {"id": "agent-1", "status": "needs_selection"}

    monkeypatch.setattr(kanban, "require_claim_candidate", spy_candidate)
    monkeypatch.setattr(git_tree, "claim_worktree", fake_worktree)
    monkeypatch.setattr(main_agents, "ensure_for_requirement", fake_main_agent)

    claimed = client.post(f"/api/kanban/{item_id}/claim", json={
        "path": str(tmp_path / "claim-root"),
        "branch": "feat/progress-api",
        "sync_main": True,
    })

    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["main_agent_id"] == "agent-1"
    assert stages == [
        ("prepare", {"active": True, "message": "正在准备领取…"}),
        ("check-main", {"active": True, "message": "正在检查 main 与远端状态…"}),
        ("sync-main", {"active": True, "message": "正在同步远端 main…"}),
        ("create-worktree", {
            "active": True, "message": "正在创建或恢复分支与 Worktree…",
        }),
        ("main-agent", {"active": True, "message": "正在初始化主 Agent…"}),
    ]
    assert client.get(f"/api/kanban/{item_id}/claim-progress").json() == idle


def test_claim_progress_reports_github_issue_stages(api_service, tmp_path, monkeypatch):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    assert client.put("/api/kanban/settings", json={
        "repo": str(repo), "source": "github",
    }).status_code == 200
    raw = {
        "number": 21, "title": "GitHub 领取进度", "body": "", "state": "open",
        "labels": [{"name": "fp:approved"}, {"name": "priority:medium"}],
        "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/21",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"},
        "issues": [github_issues.normalize_issue(raw, "acme/demo")],
    })
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200
    card = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]
    item_id = card["id"]
    stages = []

    monkeypatch.setattr(github_issues, "current_login", lambda conn: "octocat")

    def pull_issue(conn, repo_path, card_data, remote="upstream"):
        stages.append((
            "pull-issue",
            client.get(f"/api/kanban/{item_id}/claim-progress").json(),
        ))
        return github_issues.normalize_issue(raw, "acme/demo")

    def update_issue(conn, repo_path, card_data, remote="upstream", **kwargs):
        stages.append((
            "claim-issue",
            client.get(f"/api/kanban/{item_id}/claim-progress").json(),
        ))
        return github_issues.normalize_issue({
            "number": 21, "title": card_data["title"], "body": card_data["detail"],
            "state": "open",
            "labels": [{"name": "fp:doing"}, {"name": "priority:medium"}],
            "assignees": [{"login": card_data["assignee"] or "octocat"}],
            "html_url": "https://github.com/acme/demo/issues/21",
            "created_at": "2026-12-17T08:00:00Z",
            "updated_at": "2026-12-17T10:00:00Z",
        }, "acme/demo")

    def fake_worktree(repo=None, branch="", path="", *, sync_main=False, progress=None):
        return {
            "repo": str(repo), "path": str(tmp_path / "github-claim-progress"),
            "branch": branch, "mode": "branch", "start": "main",
            "start_sha": "0" * 40, "base": "main", "base_sha": "0" * 40,
            "worktree": {}, "shared_env": None, "reused": False,
        }

    monkeypatch.setattr(github_issues, "pull_issue", pull_issue)
    monkeypatch.setattr(github_issues, "update_issue", update_issue)
    monkeypatch.setattr(git_tree, "claim_worktree", fake_worktree)
    monkeypatch.setattr(
        main_agents, "ensure_for_requirement",
        lambda connect, requirement_id, **_:
            {"id": "agent-github", "status": "needs_selection"},
    )

    claimed = client.post(f"/api/kanban/{item_id}/claim", json={
        "path": str(tmp_path / "github-claim-root"),
        "branch": "feat/github-progress",
    })

    assert claimed.status_code == 200, claimed.text
    assert stages == [
        ("pull-issue", {"active": True, "message": "正在同步 GitHub Issue…"}),
        ("claim-issue", {"active": True, "message": "正在认领 GitHub Issue…"}),
    ]
    assert client.get(f"/api/kanban/{item_id}/claim-progress").json() == {
        "active": False, "message": "",
    }


def test_claim_progress_clears_after_claim_failure(api_service, tmp_path, monkeypatch):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    assert client.put("/api/kanban/settings", json={"repo": str(repo)}).status_code == 200
    card = client.post("/api/kanban", json={
        "title": "领取失败清理进度", "project_repo": str(repo),
    }).json()
    item_id = card["id"]

    def fail_worktree(repo=None, branch="", path="", *, sync_main=False, progress=None):
        progress("正在同步远端 main…")
        raise git_tree.GitError("模拟同步失败")

    monkeypatch.setattr(git_tree, "claim_worktree", fail_worktree)
    failed = client.post(f"/api/kanban/{item_id}/claim", json={
        "path": str(tmp_path / "failed-claim"),
    })

    assert failed.status_code == 422
    assert "模拟同步失败" in failed.json()["detail"]
    assert client.get(f"/api/kanban/{item_id}/claim-progress").json() == {
        "active": False, "message": "",
    }


def test_edit_progress_api_reports_stages_and_clears(api_service, monkeypatch):
    client, database = api_service
    card = client.post("/api/kanban", json={"title": "编辑保存进度"}).json()
    item_id = card["id"]
    with sqlite3.connect(database) as conn:
        conn.execute(
            """UPDATE requirement
               SET source='github',github_repo='acme/demo',github_number=7,
                   github_url='https://github.com/acme/demo/issues/7'
               WHERE id=?""",
            (item_id,),
        )
    idle = {"active": False, "message": ""}
    assert client.get(f"/api/kanban/{item_id}/edit-progress").json() == idle
    assert client.get(f"/api/kanban/{item_id}/claim-progress").json() == idle

    stages = []
    original_row = kanban._row

    def capture_prepare(row):
        snapshot = client.get(f"/api/kanban/{item_id}/edit-progress").json()
        if not stages:
            stages.append(("prepare", snapshot))
        return original_row(row)

    def update_issue(conn, repo_path, card_data, remote="upstream", **kwargs):
        stages.append((
            "github",
            client.get(f"/api/kanban/{item_id}/edit-progress").json(),
        ))
        assert client.get(f"/api/kanban/{item_id}/claim-progress").json() == idle
        return github_issues.normalize_issue({
            "number": 7,
            "title": card_data["title"],
            "body": card_data["detail"],
            "state": "open",
            "labels": [{"name": "fp:approved"}, {"name": "priority:high"}],
            "assignees": [],
            "html_url": "https://github.com/acme/demo/issues/7",
            "created_at": "2026-12-17T08:00:00Z",
            "updated_at": "2026-12-17T10:00:00Z",
        }, "acme/demo")

    original_renumber = kanban._renumber

    def capture_local_save(conn, status):
        stages.append((
            "local",
            client.get(f"/api/kanban/{item_id}/edit-progress").json(),
        ))
        return original_renumber(conn, status)

    monkeypatch.setattr(kanban, "_row", capture_prepare)
    monkeypatch.setattr(github_issues, "update_issue", update_issue)
    monkeypatch.setattr(kanban, "_renumber", capture_local_save)

    updated = client.patch(f"/api/kanban/{item_id}", json={"priority": "high"})

    assert updated.status_code == 200, updated.text
    assert updated.json()["priority"] == "high"
    assert stages == [
        ("prepare", {"active": True, "message": "正在准备保存需求…"}),
        ("github", {"active": True, "message": "正在同步 GitHub Issue…"}),
        ("local", {"active": True, "message": "正在保存到本地看板…"}),
    ]
    assert client.get(f"/api/kanban/{item_id}/edit-progress").json() == idle
    assert client.get(f"/api/kanban/{item_id}/claim-progress").json() == idle


def test_edit_progress_clears_after_save_failure(api_service, monkeypatch):
    client, database = api_service
    card = client.post("/api/kanban", json={"title": "编辑保存失败清理"}).json()
    item_id = card["id"]
    with sqlite3.connect(database) as conn:
        conn.execute(
            """UPDATE requirement
               SET source='github',github_repo='acme/demo',github_number=8,
                   github_url='https://github.com/acme/demo/issues/8'
               WHERE id=?""",
            (item_id,),
        )
    stages = []

    def fail_update_issue(conn, repo_path, card_data, remote="upstream", **kwargs):
        stages.append(client.get(f"/api/kanban/{item_id}/edit-progress").json())
        raise github_pr.GitHubError("模拟同步失败", 502)

    monkeypatch.setattr(github_issues, "update_issue", fail_update_issue)
    failed = client.patch(f"/api/kanban/{item_id}", json={"priority": "high"})

    assert failed.status_code == 502
    assert stages == [{"active": True, "message": "正在同步 GitHub Issue…"}]
    assert client.get(f"/api/kanban/{item_id}/edit-progress").json() == {
        "active": False, "message": "",
    }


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
        "INSERT INTO requirement VALUES('old','旧需求','','review','medium','','[]','','','',1000,?,?)",
        (stamp, stamp),
    )
    connection.execute(
        """CREATE TABLE requirement_board (
            id INTEGER PRIMARY KEY CHECK(id=1), repo TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'local',
            github_remote TEXT NOT NULL DEFAULT 'upstream', updated TEXT NOT NULL
        )"""
    )
    connection.execute(
        "INSERT INTO requirement_board VALUES(1,'/repo','github','origin',?)",
        (stamp,),
    )
    connection.execute(
        """CREATE TABLE requirement_project (
            repo TEXT PRIMARY KEY, source TEXT NOT NULL DEFAULT 'local',
            github_remote TEXT NOT NULL DEFAULT 'upstream', updated TEXT NOT NULL
        )"""
    )
    connection.execute(
        "INSERT INTO requirement_project VALUES('/repo','github','origin',?)",
        (stamp,),
    )
    kanban.init(connection)
    assert "github_repo" in {
        row["name"] for row in connection.execute("PRAGMA table_info(requirement_board)")
    }
    assert "github_repo" in {
        row["name"] for row in connection.execute("PRAGMA table_info(requirement_project)")
    }
    assert connection.execute(
        "SELECT github_issue_deleted FROM requirement WHERE id='old'"
    ).fetchone()["github_issue_deleted"] == 0
    connection.execute(
        """INSERT INTO requirement
           (id,title,detail,status,priority,assignee,tags,position,created,updated)
           VALUES('ready','待合并','','ready','medium','','[]',2000,?,?)""",
        (stamp, stamp),
    )
    row = connection.execute(
        """SELECT source,github_repo,github_number,github_url,github_issue_deleted
           FROM requirement WHERE id='ready'"""
    ).fetchone()
    assert row["source"] == "local"
    assert row["github_repo"] == "" and row["github_number"] is None and row["github_url"] == ""
    assert row["github_issue_deleted"] == 0
    assert kanban._row(
        connection.execute("SELECT * FROM requirement WHERE id='ready'").fetchone()
    )["github_issue_deleted"] is False
    migrated = connection.execute(
        "SELECT status FROM requirement WHERE id='old'"
    ).fetchone()
    assert migrated["status"] == "ready"
    assert connection.execute("SELECT COUNT(*) FROM requirement").fetchone()[0] == 2
    table_sql = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='requirement'"
    ).fetchone()["sql"]
    assert "'pending_review'" in table_sql
    connection.execute(
        """INSERT INTO requirement
           (id,title,detail,status,priority,assignee,tags,position,created,updated)
           VALUES('pending','待审核','','pending_review','medium','','[]',3000,?,?)""",
        (stamp, stamp),
    )
    assert connection.execute(
        "SELECT status FROM requirement WHERE id='pending'"
    ).fetchone()["status"] == "pending_review"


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
    legacy_ready = by_title["待验收需求"]
    assert legacy_ready["source"] == "github"
    assert legacy_ready["status"] == "ready"
    assert legacy_ready["priority"] == "high"
    assert legacy_ready["assignee"] == "octocat"
    assert legacy_ready["tags"] == ["UI"]
    assert legacy_ready["github_number"] == 1
    assert legacy_ready["github_url"] == "https://github.com/acme/demo/issues/1"
    assert legacy_ready["project_repo"] == str(repo)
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


def test_github_board_pending_review_approval_flow(api_service, tmp_path, monkeypatch):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    assert client.put(
        "/api/kanban/settings", json={"repo": str(repo), "source": "github"},
    ).status_code == 200
    raw = {
        "number": 21, "title": "待审核需求", "body": "### 背景\n\n需要评审的说明",
        "state": "open", "labels": [{"name": "priority:medium"}], "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/21",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }

    def pull_issues(conn, repo_path, remote="upstream"):
        return {
            "repository": {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"},
            "issues": [github_issues.normalize_issue(raw, "acme/demo")],
        }

    monkeypatch.setattr(github_issues, "pull_issues", pull_issues)
    synced = client.post("/api/kanban/github/sync", json={})
    assert synced.status_code == 200, synced.text
    card = next(
        item for item in client.get("/api/kanban", params={"repo": str(repo)}).json()
        if item["github_number"] == 21
    )
    assert card["status"] == "pending_review"
    assert card["detail"] == raw["body"]

    blocked_path = tmp_path / "pending-review-worktree"
    blocked = client.post(f"/api/kanban/{card['id']}/claim", json={
        "path": str(blocked_path), "branch": "feat/pending-review",
    })
    assert blocked.status_code == 409
    assert not blocked_path.exists()

    denied = {
        "allowed": False, "login": "octocat", "permission": "read",
        "role_name": "read", "reason": github_issues.REVIEW_DENIED_REASON,
    }
    monkeypatch.setattr(github_issues, "review_permission", lambda *args, **kwargs: dict(denied))
    permission = client.get("/api/kanban/review-permission", params={"repo": str(repo)})
    assert permission.status_code == 200
    assert permission.json()["allowed"] is False
    assert client.post(f"/api/kanban/{card['id']}/approve").status_code == 403
    assert client.patch(
        f"/api/kanban/{card['id']}", json={"status": "backlog"},
    ).status_code == 403
    assert client.patch(
        f"/api/kanban/{card['id']}", json={"status": "doing"},
    ).status_code == 409
    stored = next(
        item for item in client.get("/api/kanban", params={"repo": str(repo)}).json()
        if item["id"] == card["id"]
    )
    assert stored["status"] == "pending_review"

    allowed = {
        "allowed": True, "login": "octocat", "permission": "write",
        "role_name": "write", "reason": "当前账号具备仓库写权限，可通过评审。",
    }
    monkeypatch.setattr(github_issues, "review_permission", lambda *args, **kwargs: dict(allowed))
    updates = []
    approvals = []

    def record_approval(conn, repo_path, card_data, remote="upstream"):
        approvals.append(dict(card_data))
        return {"id": 1}

    def update_issue(conn, repo_path, card_data, remote="upstream", **kwargs):
        updates.append(dict(card_data))
        return github_issues.normalize_issue({
            **raw,
            "title": card_data["title"],
            "body": card_data["detail"],
            "labels": [{"name": "fp:approved"}, {"name": "priority:medium"}],
            "updated_at": "2026-12-17T10:00:00Z",
        }, "acme/demo")

    monkeypatch.setattr(github_issues, "update_issue", update_issue)
    monkeypatch.setattr(github_issues, "record_approval", record_approval)
    approved = client.post(f"/api/kanban/{card['id']}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "backlog"
    assert updates[-1]["status"] == "backlog"
    assert approvals[-1]["title"] == "待审核需求"
    assert approvals[-1]["detail"] == raw["body"]
    assert client.post(f"/api/kanban/{card['id']}/approve").status_code == 409

    raw.update({
        "labels": [{"name": "fp:approved"}, {"name": "priority:medium"}],
        "updated_at": "2026-12-17T10:00:00Z",
    })
    resynced = client.post("/api/kanban/github/sync", json={})
    assert resynced.status_code == 200, resynced.text
    refreshed = next(
        item for item in client.get("/api/kanban", params={"repo": str(repo)}).json()
        if item["id"] == card["id"]
    )
    assert refreshed["status"] == "backlog"
    assert client.patch(
        f"/api/kanban/{card['id']}", json={"status": "pending_review"},
    ).status_code == 409
    edited = client.patch(
        f"/api/kanban/{card['id']}", json={"title": "更新后的需求范围"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["status"] == "backlog"
    assert approvals[-1]["title"] == "更新后的需求范围"
    assert len(approvals) == 2

    raw.update({
        "labels": [{"name": "priority:medium"}],
        "updated_at": "2026-12-17T11:00:00Z",
    })
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200
    revoked = next(
        item for item in client.get("/api/kanban", params={"repo": str(repo)}).json()
        if item["id"] == card["id"]
    )
    assert revoked["status"] == "pending_review"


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


def test_github_board_switches_remote_issue_cache_without_mixing_repositories(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    _git(repo, "remote", "set-url", "origin", "https://github.com/acme/demo.git")
    _git(repo, "remote", "add", "upstream", "https://github.com/other/demo.git")
    origin_issue = github_issues.normalize_issue({
        "number": 7,
        "title": "origin 的需求",
        "body": "只属于个人远端",
        "state": "open",
        "labels": [{"name": "priority:high"}],
        "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/7",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }, "acme/demo")

    def pull(conn, repo_path, remote="upstream"):
        if remote == "origin":
            return {
                "repository": {
                    "full_name": "acme/demo",
                    "html_url": "https://github.com/acme/demo",
                },
                "issues": [origin_issue],
            }
        return {
            "repository": {
                "full_name": "other/demo",
                "html_url": "https://github.com/other/demo",
            },
            "issues": [],
        }

    monkeypatch.setattr(github_issues, "pull_issues", pull)
    saved = client.put("/api/kanban/settings", json={
        "repo": str(repo), "source": "github", "github_remote": "origin",
    })
    assert saved.status_code == 200, saved.text
    synced = client.post("/api/kanban/github/sync", json={"repo": str(repo)})
    assert synced.status_code == 200, synced.text
    assert [item["title"] for item in client.get(
        "/api/kanban", params={"repo": str(repo)}).json()] == ["origin 的需求"]

    switched = client.put("/api/kanban/settings", json={
        "repo": str(repo), "source": "github", "github_remote": "upstream",
    })
    assert switched.status_code == 200, switched.text
    assert client.get("/api/kanban", params={"repo": str(repo)}).json() == []
    upstream_sync = client.post("/api/kanban/github/sync", json={"repo": str(repo)})
    assert upstream_sync.status_code == 200, upstream_sync.text
    assert upstream_sync.json()["total"] == 0
    assert client.get("/api/kanban", params={"repo": str(repo)}).json() == []

    restored = client.put("/api/kanban/settings", json={
        "repo": str(repo), "source": "github", "github_remote": "origin",
    })
    assert restored.status_code == 200, restored.text
    assert [item["title"] for item in client.get(
        "/api/kanban", params={"repo": str(repo)}).json()] == ["origin 的需求"]


def test_github_board_writes_go_through_issue_api(api_service, tmp_path, monkeypatch):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    saved = client.put("/api/kanban/settings", json={
        "repo": str(repo), "source": "github",
    })
    assert saved.status_code == 200
    monkeypatch.setattr(github_issues, "current_login", lambda conn: "octocat")
    monkeypatch.setattr(
        github_issues,
        "review_permission",
        lambda *args, **kwargs: {
            "allowed": True, "login": "octocat", "permission": "write",
            "role_name": "write", "reason": "当前账号具备仓库写权限，可通过评审。",
        },
    )
    creates = []
    approvals = []

    def create_issue(conn, repo_path, card, remote="upstream"):
        creates.append(card)
        return github_issues.normalize_issue({
            "number": 5, "title": card["title"], "body": card["detail"], "state": "open",
            "labels": [{"name": "priority:medium"}],
            "assignees": [],
            "html_url": "https://github.com/acme/demo/issues/5",
            "created_at": "2026-12-17T08:00:00Z",
            "updated_at": "2026-12-17T09:00:00Z",
        }, "acme/demo")

    def record_approval(conn, repo_path, card, remote="upstream"):
        approvals.append(dict(card))
        return {"id": 1}

    def approve_update(conn, repo_path, card, remote="upstream", **kwargs):
        return github_issues.normalize_issue({
            "number": 5, "title": card["title"], "body": card["detail"], "state": "open",
            "labels": [{"name": "fp:approved"}, {"name": "priority:medium"}],
            "assignees": [],
            "html_url": "https://github.com/acme/demo/issues/5",
            "created_at": "2026-12-17T08:00:00Z",
            "updated_at": "2026-12-17T09:00:00Z",
        }, "acme/demo")

    monkeypatch.setattr(github_issues, "create_issue", create_issue)
    monkeypatch.setattr(github_issues, "record_approval", record_approval)
    monkeypatch.setattr(github_issues, "update_issue", approve_update)
    created = client.post("/api/kanban", json={
        "title": "新需求", "detail": "说明", "status": "doing", "project_repo": str(repo),
    })
    assert created.status_code == 201, created.text
    card = created.json()
    assert card["source"] == "github" and card["github_number"] == 5
    assert card["status"] == "backlog" and card["assignee"] == ""
    assert creates[0]["status"] == "pending_review" and creates[0]["assignee"] == ""
    assert approvals[-1]["title"] == "新需求"

    updates = []

    def update_issue(conn, repo_path, card_data, remote="upstream", **kwargs):
        updates.append(card_data)
        approved = card_data["status"] == "backlog"
        status_label = "fp:approved" if approved else "fp:ready"
        return github_issues.normalize_issue({
            "number": 5, "title": card_data["title"], "body": card_data["detail"],
            "state": "open",
            "labels": [{"name": status_label}, {"name": "priority:high"}, {"name": "UI"}],
            "assignees": [] if approved else [{"login": card_data["assignee"]}],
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
    closed, reopened = [], []

    def close_issue(conn, repo_path, card_data, remote="upstream"):
        closed.append(card_data)
        return {"state": "closed", "github_number": card_data["github_number"]}

    def reopen_issue(conn, repo_path, card_data, remote="upstream"):
        reopened.append(card_data)
        return {"state": "open", "github_number": card_data["github_number"]}

    monkeypatch.setattr(github_issues, "close_issue", close_issue)
    monkeypatch.setattr(github_issues, "reopen_issue", reopen_issue)
    deleted = client.delete(f"/api/kanban/{card['id']}")
    assert deleted.status_code == 204
    assert closed[-1]["github_number"] == 5
    assert all(
        item["id"] != card["id"]
        for item in client.get("/api/kanban", params={"repo": str(repo)}).json()
    )
    trash = client.get("/api/kanban/trash", params={"repo": str(repo)}).json()
    assert [item["id"] for item in trash] == [card["id"]]
    restored = client.post(f"/api/kanban/{card['id']}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["id"] == card["id"]
    assert reopened[-1]["github_number"] == 5
    assert any(
        item["id"] == card["id"]
        for item in client.get("/api/kanban", params={"repo": str(repo)}).json()
    )

    def deleted_issue(*args, **kwargs):
        raise github_pr.GitHubError(
            "关联的 GitHub Issue 已删除，无法继续执行远端操作。",
            410,
            "issue_deleted",
        )

    monkeypatch.setattr(github_issues, "update_issue", deleted_issue)
    localized = client.patch(f"/api/kanban/{card['id']}", json={
        "title": "删除后保留本地编辑",
    })
    assert localized.status_code == 200, localized.text
    localized_body = localized.json()
    assert localized_body["title"] == "删除后保留本地编辑"
    assert localized_body["github_issue_deleted"] is True
    assert localized_body["github_number"] is None
    assert localized_body["github_url"] == ""

    closed_before = len(closed)
    reopened_before = len(reopened)
    assert client.delete(f"/api/kanban/{card['id']}").status_code == 204
    assert client.post(f"/api/kanban/{card['id']}/restore").status_code == 200
    assert len(closed) == closed_before
    assert len(reopened) == reopened_before


def test_github_new_requirement_without_review_permission_stays_pending(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    client.put("/api/kanban/settings", json={"repo": str(repo), "source": "github"})
    monkeypatch.setattr(
        github_issues,
        "review_permission",
        lambda *args, **kwargs: {
            "allowed": False, "login": "visitor", "permission": "read",
            "role_name": "read", "reason": github_issues.REVIEW_DENIED_REASON,
        },
    )
    creates = []

    def create_issue(conn, repo_path, card, remote="upstream"):
        creates.append(dict(card))
        return github_issues.normalize_issue({
            "number": 6, "title": card["title"], "body": card["detail"], "state": "open",
            "labels": [{"name": "priority:medium"}], "assignees": [],
            "html_url": "https://github.com/acme/demo/issues/6",
            "created_at": "2026-12-17T08:00:00Z",
            "updated_at": "2026-12-17T09:00:00Z",
        }, "acme/demo")

    def unexpected_approval(*args, **kwargs):
        raise AssertionError("无评审权限时不应记录批准")

    monkeypatch.setattr(github_issues, "create_issue", create_issue)
    monkeypatch.setattr(github_issues, "record_approval", unexpected_approval)
    response = client.post("/api/kanban", json={
        "title": "外部需求", "detail": "需要评审", "status": "doing", "project_repo": str(repo),
    })

    assert response.status_code == 201, response.text
    assert response.json()["status"] == "pending_review"
    assert response.json()["assignee"] == ""
    assert creates[0]["status"] == "pending_review"
    assert creates[0]["assignee"] == ""


def test_clear_trash_only_clears_the_current_local_board(api_service):
    client, _ = api_service
    board_a, board_b = "D:/boards/a", "D:/boards/b"
    kept = client.post("/api/kanban", json={
        "title": "保留需求", "project_repo": board_a,
    }).json()
    removed = [
        client.post("/api/kanban", json={
            "title": f"待清空 {index}", "project_repo": board_a,
        }).json()
        for index in range(2)
    ]
    other = client.post("/api/kanban", json={
        "title": "另一看板回收站", "project_repo": board_b,
    }).json()
    for card in [*removed, other]:
        assert client.delete(f"/api/kanban/{card['id']}").status_code == 204

    cleared = client.delete("/api/kanban/trash", params={"repo": board_a})
    assert cleared.status_code == 200
    assert cleared.json() == {"cleared": 2}
    assert client.get("/api/kanban/trash", params={"repo": board_a}).json() == []
    assert [item["id"] for item in client.get(
        "/api/kanban", params={"repo": board_a},
    ).json()] == [kept["id"]]
    assert [item["id"] for item in client.get(
        "/api/kanban/trash", params={"repo": board_b},
    ).json()] == [other["id"]]


def test_cleared_github_trash_stays_hidden_after_sync(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    client.put("/api/kanban/settings", json={
        "repo": str(repo), "source": "github",
    })
    raw = {
        "number": 11, "title": "清空后不返回", "body": "", "state": "open",
        "labels": [{"name": "priority:medium"}], "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/11",
        "created_at": "2026-12-21T08:00:00Z",
        "updated_at": "2026-12-21T09:00:00Z",
    }
    monkeypatch.setattr(
        github_issues,
        "pull_issues",
        lambda conn, repo_path, remote="upstream": {
            "repository": {
                "full_name": "acme/demo",
                "html_url": "https://github.com/acme/demo",
            },
            "issues": [github_issues.normalize_issue(raw, "acme/demo")],
        },
    )
    monkeypatch.setattr(github_issues, "close_issue", lambda *args, **kwargs: {
        "state": "closed",
    })
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200
    card = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]
    assert client.delete(f"/api/kanban/{card['id']}").status_code == 204

    cleared = client.delete("/api/kanban/trash", params={"repo": str(repo)})
    assert cleared.status_code == 200
    assert cleared.json() == {"cleared": 1}
    assert client.get("/api/kanban/trash", params={"repo": str(repo)}).json() == []
    assert client.post(f"/api/kanban/{card['id']}/restore").status_code == 404

    raw["state"] = "closed"
    synced = client.post("/api/kanban/github/sync", json={})
    assert synced.status_code == 200, synced.text
    assert synced.json()["imported"] == 0
    assert synced.json()["unchanged"] == 1
    assert client.get("/api/kanban", params={"repo": str(repo)}).json() == []
    assert client.get("/api/kanban/trash", params={"repo": str(repo)}).json() == []


def test_github_issue_trash_failure_keeps_local_card(api_service, tmp_path, monkeypatch):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    client.put("/api/kanban/settings", json={"repo": str(repo), "source": "github"})
    monkeypatch.setattr(github_issues, "current_login", lambda conn: "octocat")
    monkeypatch.setattr(
        github_issues,
        "review_permission",
        lambda *args, **kwargs: {
            "allowed": False, "login": "octocat", "permission": "read",
            "role_name": "read", "reason": github_issues.REVIEW_DENIED_REASON,
        },
    )

    def create_issue(conn, repo_path, card, remote="upstream"):
        return github_issues.normalize_issue({
            "number": 7, "title": card["title"], "body": card["detail"], "state": "open",
            "labels": [{"name": "priority:medium"}], "assignees": [],
            "html_url": "https://github.com/acme/demo/issues/7",
            "created_at": "2026-12-17T08:00:00Z",
            "updated_at": "2026-12-17T09:00:00Z",
        }, "acme/demo")

    monkeypatch.setattr(github_issues, "create_issue", create_issue)
    card = client.post("/api/kanban", json={
        "title": "删除失败保留", "detail": "", "project_repo": str(repo),
    }).json()

    def deny(*args, **kwargs):
        raise github_pr.GitHubError("没有权限关闭这个 Issue。", 403, "forbidden")

    monkeypatch.setattr(github_issues, "close_issue", deny)
    response = client.delete(f"/api/kanban/{card['id']}")
    assert response.status_code == 403
    assert "没有权限关闭" in response.json()["detail"]
    stored = client.get("/api/kanban", params={"repo": str(repo)}).json()
    assert any(item["id"] == card["id"] for item in stored)


def test_github_board_sync_unlinks_missing_issue_and_local_actions_skip_remote(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    assert client.put(
        "/api/kanban/settings",
        json={"repo": str(repo), "source": "github"},
    ).status_code == 200
    monkeypatch.setattr(github_issues, "approval_is_valid", lambda *args, **kwargs: True)
    missing_raw = {
        "number": 31, "title": "远端已删除", "body": "本地保留说明", "state": "open",
        "labels": [{"name": "priority:medium"}], "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/31",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    kept_raw = {
        "number": 32, "title": "保留需求", "body": "", "state": "open",
        "labels": [{"name": "fp:approved"}, {"name": "priority:medium"}],
        "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/32",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    repository = {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"}
    remote_issues = [missing_raw, kept_raw]

    def pull(conn, repo_path, remote="upstream"):
        return {
            "repository": repository,
            "issues": [
                github_issues.normalize_issue(raw, "acme/demo")
                for raw in remote_issues
            ],
            "list_complete": True,
        }

    monkeypatch.setattr(github_issues, "pull_issues", pull)
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200
    initial = {
        item["title"]: item
        for item in client.get("/api/kanban", params={"repo": str(repo)}).json()
    }
    assert initial["远端已删除"]["status"] == "pending_review"

    remote_issues[:] = [kept_raw]
    monkeypatch.setattr(github_issues, "verify_issue_deleted", lambda *args, **kwargs: False)
    omitted = client.post("/api/kanban/github/sync", json={})
    assert omitted.status_code == 200, omitted.text
    assert omitted.json()["unlinked"] == 0
    retained = client.get("/api/kanban", params={"repo": str(repo)}).json()
    retained_missing = next(item for item in retained if item["title"] == "远端已删除")
    assert retained_missing["github_issue_deleted"] is False
    assert retained_missing["github_number"] == 31

    monkeypatch.setattr(github_issues, "verify_issue_deleted", lambda *args, **kwargs: True)
    synced = client.post("/api/kanban/github/sync", json={})
    assert synced.status_code == 200, synced.text
    assert synced.json()["unlinked"] == 1
    items = {
        item["title"]: item
        for item in client.get("/api/kanban", params={"repo": str(repo)}).json()
    }
    missing = items["远端已删除"]
    assert missing["source"] == "github"
    assert missing["github_repo"] == "acme/demo"
    assert missing["github_issue_deleted"] is True
    assert missing["github_number"] is None
    assert missing["github_url"] == ""
    assert missing["github_updated_at"] == ""
    assert missing["status"] == "backlog"
    assert items["保留需求"]["position"] == 1000
    assert missing["position"] == 2000

    def unexpected(*args, **kwargs):
        pytest.fail("已解除关联的卡片不应调用远端 GitHub 接口")

    monkeypatch.setattr(github_issues, "update_issue", unexpected)
    monkeypatch.setattr(github_issues, "current_login", unexpected)
    monkeypatch.setattr(github_issues, "close_issue", unexpected)
    monkeypatch.setattr(github_issues, "reopen_issue", unexpected)
    monkeypatch.setattr(github_issue_attachments, "sync_issue_attachments", unexpected)
    monkeypatch.setattr(github_issue_attachments, "delete_remote_attachment", unexpected)

    edited = client.patch(f"/api/kanban/{missing['id']}", json={
        "title": "删除后的本地需求",
        "status": "doing",
    })
    assert edited.status_code == 200, edited.text
    assert edited.json()["title"] == "删除后的本地需求"
    assert edited.json()["status"] == "doing"

    uploaded = client.post(
        f"/api/kanban/{missing['id']}/attachments",
        files={"file": ("本地附件.txt", b"local content", "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text
    attachment_id = uploaded.json()["attachment"]["id"]
    removed = client.delete(
        f"/api/kanban/{missing['id']}/attachments/{attachment_id}"
    )
    assert removed.status_code == 200, removed.text

    deleted = client.delete(f"/api/kanban/{missing['id']}")
    assert deleted.status_code == 204
    trash = client.get("/api/kanban/trash", params={"repo": str(repo)}).json()
    assert [item["id"] for item in trash] == [missing["id"]]
    assert trash[0]["github_issue_deleted"] is True

    restored = client.post(f"/api/kanban/{missing['id']}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["github_issue_deleted"] is True
    assert restored.json()["github_number"] is None


def test_github_board_incomplete_sync_keeps_issue_link(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    client.put("/api/kanban/settings", json={"repo": str(repo), "source": "github"})
    raw = {
        "number": 41, "title": "完整列表保留", "body": "", "state": "open",
        "labels": [{"name": "fp:approved"}, {"name": "priority:medium"}],
        "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/41",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    repository = {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"}
    monkeypatch.setattr(github_issues, "approval_is_valid", lambda *args, **kwargs: True)
    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": repository,
        "issues": [github_issues.normalize_issue(raw, "acme/demo")],
        "list_complete": True,
    })
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200
    card = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]

    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": repository,
        "issues": [],
        "list_complete": False,
    })
    monkeypatch.setattr(
        github_issues,
        "verify_issue_deleted",
        lambda *args, **kwargs: pytest.fail("不完整列表不应触发删除校验"),
    )
    incomplete = client.post("/api/kanban/github/sync", json={})

    assert incomplete.status_code == 200, incomplete.text
    assert incomplete.json()["unlinked"] == 0
    stored = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]
    assert stored["github_issue_deleted"] is False
    assert stored["github_number"] == 41
    assert stored["github_url"] == raw["html_url"]


def test_github_board_manual_sync_restores_misunlinked_issue_and_preserves_local_data(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    assert client.put(
        "/api/kanban/settings",
        json={"repo": str(repo), "source": "github"},
    ).status_code == 200
    raw = _github_test_issue(71, title="恢复关联")
    repository = {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"}
    monkeypatch.setattr(github_issues, "approval_is_valid", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        github_issue_attachments,
        "sync_issue_attachments",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": repository,
        "issues": [github_issues.normalize_issue(raw, "acme/demo")],
        "list_complete": True,
    })
    first = client.post("/api/kanban/github/sync", json={})
    assert first.status_code == 200, first.text
    card = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]

    with client.app.state.connect() as conn:
        assert kanban.mark_github_issue_deleted(conn, card["id"])
    edited = client.patch(f"/api/kanban/{card['id']}", json={
        "status": "doing",
        "assignee": "本地负责人",
    })
    assert edited.status_code == 200, edited.text
    with client.app.state.connect() as conn:
        conn.execute(
            """UPDATE requirement
               SET branch=?,worktree=?,plan_group=?,plan_key=?,stage=?,
                   pr_number=?,pr_url=?,pr_title=?,pr_state=?
               WHERE id=?""",
            (
                "feat/restore-local", str(tmp_path / "local-worktree"),
                "本地计划", "1A", 2, 88,
                "https://github.com/acme/demo/pull/88", "本地 PR", "open",
                card["id"],
            ),
        )
    uploaded = client.post(
        f"/api/kanban/{card['id']}/attachments",
        files={"file": ("本地附件.txt", b"local attachment", "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text
    attachment_id = uploaded.json()["attachment"]["id"]

    raw["title"] = "远端更新标题"
    raw["updated_at"] = "2026-12-17T10:00:00Z"
    restored = client.post("/api/kanban/github/sync", json={})
    assert restored.status_code == 200, restored.text
    assert restored.json()["restored"] == 1
    assert restored.json()["unlinked"] == 0

    items = client.get("/api/kanban", params={"repo": str(repo)}).json()
    matching = [item for item in items if item["id"] == card["id"]]
    assert len(matching) == 1
    saved = matching[0]
    assert saved["title"] == "远端更新标题"
    assert saved["github_issue_deleted"] is False
    assert saved["github_number"] == 71
    assert saved["github_url"] == raw["html_url"]
    assert saved["status"] == "doing"
    assert saved["assignee"] == "本地负责人"
    assert saved["branch"] == "feat/restore-local"
    assert saved["worktree"] == str(tmp_path / "local-worktree")
    assert saved["plan_group"] == "本地计划"
    assert saved["plan_key"] == "1A"
    assert saved["stage"] == 2
    assert saved["pr_number"] == 88
    assert saved["pr_url"] == "https://github.com/acme/demo/pull/88"
    assert [item["id"] for item in saved["attachments"]] == [attachment_id]

    repeated = client.post("/api/kanban/github/sync", json={})
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["restored"] == 0
    after_repeat = client.get("/api/kanban", params={"repo": str(repo)}).json()
    assert len(after_repeat) == 1
    assert after_repeat[0]["id"] == card["id"]
    assert after_repeat[0]["status"] == "doing"
    assert after_repeat[0]["assignee"] == "本地负责人"
    with client.app.state.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM requirement").fetchone()[0] == 1


def test_github_issue_auto_sync_recovers_misunlinked_issue(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    assert client.put(
        "/api/kanban/settings",
        json={"repo": str(repo), "source": "github"},
    ).status_code == 200
    raw = _github_test_issue(72, title="自动恢复")
    repository = {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"}
    monkeypatch.setattr(github_issues, "approval_is_valid", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        github_issue_attachments,
        "sync_issue_attachments",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": repository,
        "issues": [github_issues.normalize_issue(raw, "acme/demo")],
        "list_complete": True,
    })
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200
    card = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]
    with client.app.state.connect() as conn:
        assert kanban.mark_github_issue_deleted(conn, card["id"])
    assert client.patch(f"/api/kanban/{card['id']}", json={
        "status": "doing",
        "assignee": "自动同步保留负责人",
    }).status_code == 200

    auto = github_issue_sync.GithubIssueAutoSync(client.app.state.connect, interval=30)
    result = auto.sync_once()

    assert result is not None
    assert result["restored"] == 1
    assert auto.snapshot()["last_error"] == ""
    saved = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]
    assert saved["github_issue_deleted"] is False
    assert saved["github_number"] == 72
    assert saved["status"] == "doing"
    assert saved["assignee"] == "自动同步保留负责人"
    with client.app.state.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM requirement").fetchone()[0] == 1


def test_github_issue_auto_and_manual_sync_race_is_idempotent(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    unrelated = client.post("/api/kanban", json={
        "title": "无关本地需求",
        "project_repo": str(repo),
        "status": "doing",
        "assignee": "本地负责人",
    }).json()
    assert client.put(
        "/api/kanban/settings",
        json={"repo": str(repo), "source": "github"},
    ).status_code == 200
    raw = _github_test_issue(73, title="竞态恢复")
    repository = {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"}
    monkeypatch.setattr(github_issues, "approval_is_valid", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        github_issue_attachments,
        "sync_issue_attachments",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": repository,
        "issues": [github_issues.normalize_issue(raw, "acme/demo")],
        "list_complete": True,
    })
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200
    card = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]
    with client.app.state.connect() as conn:
        assert kanban.mark_github_issue_deleted(conn, card["id"])
    assert client.patch(f"/api/kanban/{card['id']}", json={
        "status": "doing",
        "assignee": "竞态本地负责人",
    }).status_code == 200

    auto = github_issue_sync.GithubIssueAutoSync(client.app.state.connect, interval=30)
    barrier = threading.Barrier(2)
    manual_results = []
    auto_results = []
    errors = []

    def manual_sync():
        try:
            barrier.wait(timeout=5)
            manual_results.append(
                kanban.sync_github_board(client.app.state.connect, str(repo))
            )
        except Exception as error:
            errors.append(error)

    def auto_sync():
        try:
            barrier.wait(timeout=5)
            auto_results.append(auto.sync_once())
            auto_error = auto.snapshot()["last_error"]
            if auto_error:
                errors.append(RuntimeError(auto_error))
        except Exception as error:
            errors.append(error)

    threads = [
        threading.Thread(target=manual_sync),
        threading.Thread(target=auto_sync),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
        assert not thread.is_alive()

    assert errors == []
    assert len(manual_results) == 1
    assert len(auto_results) == 1 and auto_results[0] is not None
    assert sum(
        int(result.get("restored", 0))
        for result in (*manual_results, *auto_results)
        if isinstance(result, dict)
    ) == 1
    with client.app.state.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM requirement WHERE id=?", (card["id"],),
        ).fetchall()
        assert len(rows) == 1
        restored = kanban._row(rows[0])
        assert restored["github_issue_deleted"] is False
        assert restored["github_number"] == 73
        assert restored["status"] == "doing"
        assert restored["assignee"] == "竞态本地负责人"
        other = conn.execute(
            "SELECT title,status,assignee FROM requirement WHERE id=?",
            (unrelated["id"],),
        ).fetchone()
        assert dict(other) == {
            "title": "无关本地需求",
            "status": "doing",
            "assignee": "本地负责人",
        }


def test_github_sync_database_failure_returns_json_detail(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    assert client.put(
        "/api/kanban/settings",
        json={"repo": str(repo), "source": "github"},
    ).status_code == 200
    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"},
        "issues": [],
        "list_complete": False,
    })

    def failed_save(*args, **kwargs):
        raise sqlite3.IntegrityError("UNIQUE constraint failed: requirement.id")

    monkeypatch.setattr(kanban, "save_github_cards", failed_save)
    response = client.post("/api/kanban/github/sync", json={})

    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/json")
    detail = response.json()["detail"]
    assert detail["code"] == "github_sync_database_error"
    assert "UNIQUE constraint failed: requirement.id" in detail["message"]


def test_github_board_delete_direct_410_unlinks_and_restores_locally(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    client.put("/api/kanban/settings", json={"repo": str(repo), "source": "github"})
    raw = {
        "number": 51, "title": "删除时已不存在", "body": "", "state": "open",
        "labels": [{"name": "fp:approved"}, {"name": "priority:medium"}],
        "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/51",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    monkeypatch.setattr(github_issues, "approval_is_valid", lambda *args, **kwargs: True)
    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"},
        "issues": [github_issues.normalize_issue(raw, "acme/demo")],
        "list_complete": True,
    })
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200
    card = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]

    def deleted(*args, **kwargs):
        raise github_pr.GitHubError(
            "关联的 GitHub Issue 已删除，无法继续执行远端操作。",
            410,
            "issue_deleted",
        )

    monkeypatch.setattr(github_issues, "close_issue", deleted)
    assert client.delete(f"/api/kanban/{card['id']}").status_code == 204
    trash = client.get("/api/kanban/trash", params={"repo": str(repo)}).json()
    assert trash[0]["github_issue_deleted"] is True
    assert trash[0]["github_number"] is None
    assert trash[0]["github_url"] == ""

    monkeypatch.setattr(github_issues, "reopen_issue", lambda *args, **kwargs: pytest.fail(
        "已解除关联的卡片恢复时不应调用 GitHub"
    ))
    restored = client.post(f"/api/kanban/{card['id']}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["source"] == "github"
    assert restored.json()["github_repo"] == "acme/demo"
    assert restored.json()["github_issue_deleted"] is True


def test_github_board_restore_direct_410_unlinks_card(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    client.put("/api/kanban/settings", json={"repo": str(repo), "source": "github"})
    raw = {
        "number": 61, "title": "恢复时已不存在", "body": "", "state": "open",
        "labels": [{"name": "fp:approved"}, {"name": "priority:medium"}],
        "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/61",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    monkeypatch.setattr(github_issues, "approval_is_valid", lambda *args, **kwargs: True)
    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"},
        "issues": [github_issues.normalize_issue(raw, "acme/demo")],
        "list_complete": True,
    })
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200
    card = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]
    monkeypatch.setattr(github_issues, "close_issue", lambda *args, **kwargs: {"state": "closed"})
    assert client.delete(f"/api/kanban/{card['id']}").status_code == 204

    def deleted(*args, **kwargs):
        raise github_pr.GitHubError(
            "关联的 GitHub Issue 已删除，无法继续执行远端操作。",
            410,
            "issue_deleted",
        )

    monkeypatch.setattr(github_issues, "reopen_issue", deleted)
    restored = client.post(f"/api/kanban/{card['id']}/restore")

    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert body["github_issue_deleted"] is True
    assert body["github_number"] is None
    assert body["github_url"] == ""
    assert body["github_updated_at"] == ""
    assert body["source"] == "github"
    assert body["github_repo"] == "acme/demo"
    assert client.get("/api/kanban/trash", params={"repo": str(repo)}).json() == []


def test_github_board_approve_direct_410_from_approval_unlinks_card(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    client.put("/api/kanban/settings", json={"repo": str(repo), "source": "github"})
    raw = {
        "number": 81, "title": "记录批准时已不存在", "body": "", "state": "open",
        "labels": [{"name": "priority:medium"}], "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/81",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"},
        "issues": [github_issues.normalize_issue(raw, "acme/demo")],
        "list_complete": True,
    })
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200
    card = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]
    assert card["status"] == "pending_review"

    monkeypatch.setattr(
        github_issues,
        "review_permission",
        lambda *args, **kwargs: {
            "allowed": True, "login": "octocat", "permission": "write",
            "role_name": "write", "reason": "当前账号具备仓库写权限，可通过评审。",
        },
    )

    def deleted(*args, **kwargs):
        raise github_pr.GitHubError(
            "关联的 GitHub Issue 已删除，无法继续执行远端操作。",
            410,
            "issue_deleted",
        )

    monkeypatch.setattr(github_issues, "record_approval", deleted)
    monkeypatch.setattr(github_issues, "update_issue", lambda *args, **kwargs: pytest.fail(
        "记录批准返回 410 后不应再更新 Issue"
    ))
    approved = client.post(f"/api/kanban/{card['id']}/approve")

    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "backlog"
    assert body["github_issue_deleted"] is True
    assert body["github_number"] is None
    assert body["github_url"] == ""
    assert body["github_updated_at"] == ""
    assert body["source"] == "github"
    assert body["github_repo"] == "acme/demo"
    stored = next(
        item for item in client.get("/api/kanban", params={"repo": str(repo)}).json()
        if item["id"] == card["id"]
    )
    assert stored["status"] == "backlog"
    assert stored["github_issue_deleted"] is True
    assert stored["github_number"] is None
    assert client.post(f"/api/kanban/{card['id']}/approve").status_code == 409


def test_github_board_approve_direct_410_from_update_unlinks_card(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    client.put("/api/kanban/settings", json={"repo": str(repo), "source": "github"})
    raw = {
        "number": 82, "title": "更新 Issue 时已不存在", "body": "", "state": "open",
        "labels": [{"name": "priority:medium"}], "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/82",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"},
        "issues": [github_issues.normalize_issue(raw, "acme/demo")],
        "list_complete": True,
    })
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200
    card = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]
    assert card["status"] == "pending_review"

    monkeypatch.setattr(
        github_issues,
        "review_permission",
        lambda *args, **kwargs: {
            "allowed": True, "login": "octocat", "permission": "write",
            "role_name": "write", "reason": "当前账号具备仓库写权限，可通过评审。",
        },
    )
    approvals = []

    def record_approval(conn, repo_path, card_data, remote="upstream"):
        approvals.append(dict(card_data))
        return {"id": 1}

    def deleted(*args, **kwargs):
        raise github_pr.GitHubError(
            "关联的 GitHub Issue 已删除，无法继续执行远端操作。",
            410,
            "issue_deleted",
        )

    monkeypatch.setattr(github_issues, "record_approval", record_approval)
    monkeypatch.setattr(github_issues, "update_issue", deleted)
    approved = client.post(f"/api/kanban/{card['id']}/approve")

    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "backlog"
    assert body["github_issue_deleted"] is True
    assert body["github_number"] is None
    assert body["github_url"] == ""
    assert body["github_updated_at"] == ""
    assert body["source"] == "github"
    assert body["github_repo"] == "acme/demo"
    assert len(approvals) == 1
    stored = next(
        item for item in client.get("/api/kanban", params={"repo": str(repo)}).json()
        if item["id"] == card["id"]
    )
    assert stored["status"] == "backlog"
    assert stored["github_issue_deleted"] is True
    assert stored["github_number"] is None


def test_github_board_claim_unlinked_issue_stays_local(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    client.put("/api/kanban/settings", json={"repo": str(repo), "source": "github"})
    raw = {
        "number": 71, "title": "删除后本地领取", "body": "", "state": "open",
        "labels": [{"name": "fp:approved"}, {"name": "priority:medium"}],
        "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/71",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    repository = {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"}
    monkeypatch.setattr(github_issues, "approval_is_valid", lambda *args, **kwargs: True)
    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": repository,
        "issues": [github_issues.normalize_issue(raw, "acme/demo")],
        "list_complete": True,
    })
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200
    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": repository,
        "issues": [],
        "list_complete": True,
    })
    monkeypatch.setattr(github_issues, "verify_issue_deleted", lambda *args, **kwargs: True)
    synced = client.post("/api/kanban/github/sync", json={})
    assert synced.status_code == 200, synced.text
    assert synced.json()["unlinked"] == 1
    card = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]
    assert card["github_issue_deleted"] is True

    def unexpected(*args, **kwargs):
        pytest.fail("已解除关联的卡片领取时不应调用 GitHub")

    monkeypatch.setattr(github_issues, "current_login", unexpected)
    monkeypatch.setattr(github_issues, "pull_issue", unexpected)
    monkeypatch.setattr(github_issues, "update_issue", unexpected)
    target = tmp_path / "local-claim-after-delete"
    claimed = client.post(f"/api/kanban/{card['id']}/claim", json={
        "path": str(target),
        "branch": "feat/local-claim-after-delete",
    })

    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["status"] == "doing"
    assert (target / "feat-local-claim-after-delete").is_dir()


def test_update_requirement_pr_skips_unlinked_github_issue(monkeypatch):
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    kanban.init(connection)
    stamp = "2026-12-17T08:00:00+00:00"
    connection.execute(
        """INSERT INTO requirement
           (id,title,detail,status,priority,assignee,tags,project_repo,source,
            github_repo,github_issue_deleted,position,created,updated)
           VALUES('unlinked','已解除关联','','backlog','medium','','[]','/repo','github',
                  'acme/demo',1,1000,?,?)""",
        (stamp, stamp),
    )
    monkeypatch.setattr(
        github_issues,
        "update_issue",
        lambda *args, **kwargs: pytest.fail("已解除关联的需求不应同步 PR 状态"),
    )

    updated = kanban.update_requirement_pr(
        connection,
        "unlinked",
        status="ready",
        pr_number=12,
        pr_url="https://github.com/acme/demo/pull/12",
        pr_title="本地 PR",
    )

    assert updated["status"] == "ready"
    assert updated["pr_number"] == 12
    assert updated["github_issue_deleted"] is True


def test_save_github_cards_single_upsert_does_not_reconcile_missing_issues():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    kanban.init(connection)
    raw_one = {
        "number": 81, "title": "单张同步一", "body": "", "state": "open",
        "labels": [{"name": "fp:approved"}, {"name": "priority:medium"}],
        "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/81",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    raw_two = {
        **raw_one,
        "number": 82,
        "title": "单张同步二",
        "html_url": "https://github.com/acme/demo/issues/82",
    }
    card_one = github_issues.normalize_issue(raw_one, "acme/demo")
    card_two = github_issues.normalize_issue(raw_two, "acme/demo")
    kanban.save_github_cards(connection, "/repo", [card_one, card_two])

    summary = kanban.save_github_cards(connection, "/repo", [card_one])

    assert summary["unlinked"] == 0
    rows = connection.execute(
        "SELECT id,github_issue_deleted FROM requirement ORDER BY id"
    ).fetchall()
    assert len(rows) == 2
    assert all(row["github_issue_deleted"] == 0 for row in rows)


def test_github_board_claim_assigns_current_user_before_worktree(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    client.put("/api/kanban/settings", json={"repo": str(repo), "source": "github"})
    raw = {
        "number": 9, "title": "领取测试", "body": "", "state": "open",
        "labels": [{"name": "fp:approved"}, {"name": "priority:medium"}], "assignees": [],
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

    def update_issue(conn, repo_path, card_data, remote="upstream", **kwargs):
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
    monkeypatch.setattr(github_issues, "pull_issue", lambda conn, repo_path, card_data, remote="upstream":
        github_issues.normalize_issue(raw, "acme/demo"))
    target = tmp_path / "github-claim-worktree"
    claimed = client.post(f"/api/kanban/{card['id']}/claim", json={
        "path": str(target), "branch": "feat/github-claim",
    })
    assert claimed.status_code == 200, claimed.text
    saved = claimed.json()
    assert saved["status"] == "doing" and saved["assignee"] == "octocat"
    assert (target / "feat-github-claim").is_dir()
    assert updates[0]["status"] == "doing" and updates[0]["assignee"] == "octocat"


def test_github_board_claim_resumes_current_users_partial_claim(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    assert client.put(
        "/api/kanban/settings", json={"repo": str(repo), "source": "github"},
    ).status_code == 200
    raw = {
        "number": 11, "title": "恢复已领取的 GitHub 需求", "body": "",
        "state": "open",
        "labels": [{"name": "fp:approved"}, {"name": "priority:medium"}], "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/11",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    monkeypatch.setattr(
        github_issues,
        "pull_issues",
        lambda conn, repo_path, remote="upstream": {
            "repository": {
                "full_name": "acme/demo",
                "html_url": "https://github.com/acme/demo",
            },
            "issues": [github_issues.normalize_issue(raw, "acme/demo")],
        },
    )
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200
    card = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]

    claimed_raw = {
        **raw,
        "labels": [{"name": "fp:doing"}, {"name": "priority:medium"}],
        "assignees": [{"login": "octocat"}],
        "updated_at": "2026-12-17T10:00:00Z",
    }
    monkeypatch.setattr(
        github_issues,
        "pull_issue",
        lambda conn, repo_path, card_data, remote="upstream":
            github_issues.normalize_issue(claimed_raw, "acme/demo"),
    )
    monkeypatch.setattr(github_issues, "current_login", lambda conn: "octocat")
    updates = []
    monkeypatch.setattr(
        github_issues,
        "update_issue",
        lambda conn, repo_path, card_data, remote="upstream", **kwargs:
            updates.append(card_data) or github_issues.normalize_issue(
                claimed_raw, "acme/demo",
            ),
    )

    target = tmp_path / "github-resume"
    branch = "feat/github-resume"
    existing = git_tree.claim_worktree(
        repo=str(repo), branch=branch, path=str(target), sync_main=False,
    )
    with client.app.state.connect() as conn:
        conn.execute(
            """UPDATE requirement
               SET status='doing',assignee='octocat',repo='',branch='',worktree=''
               WHERE id=?""",
            (card["id"],),
        )
        conn.commit()

    resumed = client.post(f"/api/kanban/{card['id']}/claim", json={
        "path": str(target), "branch": branch,
    })
    assert resumed.status_code == 200, resumed.text
    saved = resumed.json()
    assert saved["status"] == "doing"
    assert saved["assignee"] == "octocat"
    assert saved["branch"] == branch
    assert saved["worktree"] == existing["path"]
    assert saved["main_agent_id"]
    assert updates == []


def test_github_board_claim_rejects_remote_claim_and_refreshes_local(
    api_service, tmp_path, monkeypatch,
):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    client.put("/api/kanban/settings", json={"repo": str(repo), "source": "github"})
    raw = {
        "number": 10, "title": "远端已被领取", "body": "", "state": "open",
        "labels": [{"name": "fp:approved"}, {"name": "priority:medium"}], "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/10",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"},
        "issues": [github_issues.normalize_issue(raw, "acme/demo")],
    })
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200
    card = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]
    assert card["status"] == "backlog"

    claimed_raw = {
        **raw,
        "labels": [{"name": "fp:doing"}, {"name": "priority:medium"}],
        "assignees": [{"login": "hubot"}],
        "updated_at": "2026-12-17T10:00:00Z",
    }
    monkeypatch.setattr(github_issues, "pull_issue", lambda conn, repo_path, card_data, remote="upstream":
        github_issues.normalize_issue(claimed_raw, "acme/demo"))
    monkeypatch.setattr(github_issues, "current_login", lambda conn: "octocat")
    monkeypatch.setattr(github_issues, "update_issue", lambda *args, **kwargs: pytest.fail("不应写回已被领取的 Issue"))

    target = tmp_path / "blocked-worktree"
    response = client.post(f"/api/kanban/{card['id']}/claim", json={
        "path": str(target), "branch": "feat/blocked",
    })
    assert response.status_code == 409
    assert "hubot" in response.json()["detail"]
    refreshed = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]
    assert refreshed["status"] == "doing" and refreshed["assignee"] == "hubot"
    assert not target.exists()


def test_github_board_auto_sync_pulls_remote_updates(api_service, tmp_path, monkeypatch):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    client.put("/api/kanban/settings", json={"repo": str(repo), "source": "github"})
    raw = {
        "number": 11, "title": "自动同步", "body": "", "state": "open",
        "labels": [{"name": "priority:medium"}], "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/11",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    monkeypatch.setattr(github_issues, "pull_issues", lambda conn, repo_path, remote="upstream": {
        "repository": {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"},
        "issues": [github_issues.normalize_issue(raw, "acme/demo")],
    })
    assert client.post("/api/kanban/github/sync", json={}).status_code == 200

    raw.update({
        "labels": [{"name": "fp:doing"}, {"name": "priority:medium"}],
        "assignees": [{"login": "hubot"}],
        "updated_at": "2026-12-17T10:00:00Z",
    })
    auto = github_issue_sync.GithubIssueAutoSync(client.app.state.connect, interval=0.05)
    result = auto.sync_once()
    assert result["updated"] == 1
    assert auto.snapshot()["last_result"]["updated"] == 1
    refreshed = client.get("/api/kanban", params={"repo": str(repo)}).json()[0]
    assert refreshed["status"] == "doing" and refreshed["assignee"] == "hubot"


def test_github_issue_auto_sync_loop_runs_until_stopped(monkeypatch):
    calls = []
    done = threading.Event()

    def fake_sync(connect, require_github=True):
        assert require_github is False
        calls.append(1)
        if len(calls) >= 2:
            done.set()
        return {"repository": "acme/demo", "imported": 0, "updated": 0,
                "unchanged": 0, "total": 0, "synced": "2026-12-18T00:00:00+00:00"}

    monkeypatch.setattr(kanban, "sync_github_board", fake_sync)
    auto = github_issue_sync.GithubIssueAutoSync(object(), interval=0.01).start()
    try:
        assert done.wait(2)
    finally:
        auto.stop()
    assert len(calls) >= 2
    assert auto.snapshot()["enabled"] is False


def test_app_factory_enables_auto_sync_status(tmp_path):
    with TestClient(create_app(tmp_path / "auto-sync.sqlite3", start_auto_sync=True)) as client:
        status = client.get("/api/kanban/github/auto-sync").json()
        assert status["enabled"] is True
        assert status["interval_seconds"] == 30.0


def test_github_board_decomposition_creates_issues(api_service, tmp_path, monkeypatch):
    client, _ = api_service
    repo, _ = _claim_repository(tmp_path)
    client.put("/api/kanban/settings", json={"repo": str(repo), "source": "github"})
    created = []
    approvals = []

    def create_issue(conn, repo_path, card, remote="upstream"):
        number = len(created) + 1
        created.append(card)
        approved = card["status"] == "backlog"
        return github_issues.normalize_issue({
            "number": number, "title": card["title"], "body": card["detail"],
            "state": "open",
            "labels": [
                *([{"name": "fp:approved"}] if approved else []),
                {"name": "priority:medium"},
                *[{"name": tag} for tag in card["tags"]],
            ],
            "assignees": [],
            "html_url": f"https://github.com/acme/demo/issues/{number}",
            "created_at": "2026-12-17T08:00:00Z",
            "updated_at": "2026-12-17T09:00:00Z",
        }, "acme/demo")

    def record_approval(conn, repo_path, card, remote="upstream"):
        approvals.append(dict(card))
        return {"id": len(approvals)}

    def update_issue(conn, repo_path, card, remote="upstream", **kwargs):
        return github_issues.normalize_issue({
            "number": card["github_number"], "title": card["title"], "body": card["detail"],
            "state": "open",
            "labels": [
                {"name": "fp:approved"},
                {"name": "priority:medium"},
                *[{"name": tag} for tag in card["tags"]],
            ],
            "assignees": [],
            "html_url": f"https://github.com/acme/demo/issues/{card['github_number']}",
            "created_at": "2026-12-17T08:00:00Z",
            "updated_at": "2026-12-17T09:00:00Z",
        }, "acme/demo")

    monkeypatch.setattr(
        github_issues,
        "review_permission",
        lambda *args, **kwargs: {
            "allowed": True, "login": "octocat", "permission": "write",
            "role_name": "write", "reason": "当前账号具备仓库写权限，可通过评审。",
        },
    )
    monkeypatch.setattr(github_issues, "create_issue", create_issue)
    monkeypatch.setattr(github_issues, "record_approval", record_approval)
    monkeypatch.setattr(github_issues, "update_issue", update_issue)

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
    assert all(item["status"] == "backlog" for item in items)
    assert len(approvals) == 2
    assert items[0]["tags"] == ["UI"]
