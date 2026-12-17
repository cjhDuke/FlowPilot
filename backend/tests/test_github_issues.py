import json
import sqlite3
import subprocess

import httpx
import pytest

import github_issues
import github_pr


def make_issue(**overrides):
    issue = {
        "number": 7,
        "title": "在线需求池",
        "body": "### 背景与问题\n\n本机看板无法共享。\n\n### 优先级\n\n高",
        "state": "open",
        "labels": [],
        "assignees": [],
        "html_url": "https://github.com/acme/demo/issues/7",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }
    issue.update(overrides)
    return issue


def test_repo_info_uses_selected_remote(tmp_path):
    repo = tmp_path / "demo"
    repo.mkdir()
    for args in (
        ["init", "-b", "main"],
        ["remote", "add", "origin", "https://github.com/jy-gi/FlowPilot.git"],
        ["remote", "add", "upstream", "https://github.com/cjhDuke/FlowPilot.git"],
    ):
        result = subprocess.run(
            ["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
        )
        assert result.returncode == 0, result.stderr

    upstream = github_issues.repo_info(str(repo), "upstream")
    assert upstream["full_name"] == "cjhDuke/FlowPilot"
    assert upstream["remote"] == "upstream"
    origin = github_issues.repo_info(str(repo), "origin")
    assert origin["full_name"] == "jy-gi/FlowPilot"
    assert origin["remote"] == "origin"

    result = subprocess.run(
        ["git", "-C", str(repo), "remote", "remove", "upstream"],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    with pytest.raises(github_pr.GitHubError) as missing:
        github_issues.repo_info(str(repo), "upstream")
    assert missing.value.status_code == 409
    assert "upstream" in str(missing.value)
    assert github_issues.repo_info(str(repo), "origin")["full_name"] == "jy-gi/FlowPilot"


def test_normalize_issue_maps_owner_status_priority_and_labels():
    raw = make_issue(
        labels=[
            {"name": "fp:ready"},
            {"name": "priority:high"},
            {"name": "UI"},
            {"name": "Git"},
            {"name": "priority:low"},
        ],
        assignees=[{"login": "octocat"}],
    )
    card = github_issues.normalize_issue(raw, "acme/demo")

    assert card["id"].startswith("gh") and len(card["id"]) == 14
    assert card["source"] == "github"
    assert card["github_repo"] == "acme/demo"
    assert card["github_number"] == 7
    assert card["status"] == "ready"
    assert card["priority"] == "high"
    assert card["assignee"] == "octocat"
    assert card["tags"] == ["UI", "Git"]


def test_normalize_issue_derives_unclaimed_and_done_states():
    assert github_issues.normalize_issue(make_issue(), "acme/demo")["priority"] == "high"
    unclaimed = github_issues.normalize_issue(
        make_issue(body="没有模板字段", labels=[{"name": "fp:doing"}]),
        "acme/demo",
    )
    assert unclaimed["status"] == "backlog"
    assert unclaimed["priority"] == "medium"

    claimed = github_issues.normalize_issue(
        make_issue(assignees=[{"login": "octocat"}]),
        "acme/demo",
    )
    assert claimed["status"] == "doing"

    closed = github_issues.normalize_issue(
        make_issue(state="closed", assignees=[{"login": "octocat"}]),
        "acme/demo",
    )
    assert closed["status"] == "done"


def test_issue_payload_mirrors_state_priority_owner_and_tags():
    payload = github_issues.issue_payload({
        "title": " 在线需求池 ",
        "detail": "说明",
        "status": "ready",
        "priority": "low",
        "assignee": "octocat",
        "tags": ["UI", "fp:doing"],
    })
    assert payload == {
        "title": "在线需求池",
        "body": "说明",
        "labels": ["fp:ready", "priority:low", "UI"],
        "state": "open",
        "assignees": ["octocat"],
    }

    legacy = github_issues.normalize_issue(
        make_issue(labels=[{"name": "fp:review"}], assignees=[{"login": "octocat"}]),
        "acme/demo",
    )
    assert legacy["status"] == "ready"

    unclaimed = github_issues.issue_payload({
        "title": "未领取", "detail": "", "status": "backlog",
        "priority": "medium", "assignee": "octocat", "tags": [],
    })
    assert unclaimed["assignees"] == []
    assert unclaimed["labels"] == ["priority:medium"]

    done = github_issues.issue_payload({
        "title": "完成", "detail": "", "status": "done",
        "priority": "high", "assignee": "octocat", "tags": [],
    })
    assert done["state"] == "closed"
    assert done["labels"] == ["priority:high"]


def test_update_issue_writes_mapped_payload_through_api(monkeypatch):
    calls = []

    def handler(request):
        payload = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, request.url.path, payload))
        if request.method == "GET" and request.url.path.endswith("/labels"):
            return httpx.Response(200, json=[], request=request)
        if request.method == "POST" and request.url.path.endswith("/labels"):
            return httpx.Response(201, json={"name": payload["name"]}, request=request)
        if request.method == "PATCH":
            return httpx.Response(200, json=make_issue(
                labels=[{"name": "fp:ready"}, {"name": "priority:high"}, {"name": "UI"}],
                assignees=[{"login": "octocat"}],
            ), request=request)
        return httpx.Response(404, json={"message": "Not Found"}, request=request)

    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    github_pr.init(connection)
    connection.execute(
        "INSERT INTO github_connection(id,login,name,avatar_url,ciphertext,updated) "
        "VALUES(1,'octocat','','',?, '2026-12-17T00:00:00Z')",
        (b"token",),
    )
    monkeypatch.setattr(github_pr, "_read_connection", lambda conn: "token")
    monkeypatch.setattr(github_issues, "repo_info", lambda repo, remote="upstream": {
        "owner": "acme", "name": "demo", "full_name": "acme/demo",
        "html_url": "https://github.com/acme/demo",
    })
    monkeypatch.setattr(github_pr, "_make_client", lambda token=None: httpx.Client(
        base_url=github_pr.API_ROOT,
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ))

    card = github_issues.update_issue(connection, "D:/repo", {
        "title": "在线需求池", "detail": "说明", "status": "ready",
        "priority": "high", "assignee": "octocat", "tags": ["UI"],
        "github_number": 7,
    })

    assert card["status"] == "ready"
    assert card["assignee"] == "octocat"
    patch = next(call for call in calls if call[0] == "PATCH")
    assert patch[1] == "/repos/acme/demo/issues/7"
    assert patch[2]["labels"] == ["fp:ready", "priority:high", "UI"]
    assert patch[2]["assignees"] == ["octocat"]
    assert patch[2]["state"] == "open"


def test_delete_issue_calls_github_delete_endpoint(monkeypatch):
    calls = []

    def handler(request):
        payload = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, request.url.path, payload))
        if request.method == "GET" and request.url.path == "/repos/jy-gi/FlowPilot/issues/7":
            return httpx.Response(200, json={
                "number": 7, "node_id": "I_issue_node_7", "title": "待删除",
            }, request=request)
        if request.method == "POST" and request.url.path == "/graphql":
            return httpx.Response(200, json={
                "data": {"deleteIssue": {"clientMutationId": None}},
            }, request=request)
        return httpx.Response(404, json={"message": "Not Found"}, request=request)

    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    github_pr.init(connection)
    connection.execute(
        "INSERT INTO github_connection(id,login,name,avatar_url,ciphertext,updated) "
        "VALUES(1,'octocat','','',?, '2026-12-17T00:00:00Z')",
        (b"token",),
    )
    monkeypatch.setattr(github_pr, "_read_connection", lambda conn: "token")
    monkeypatch.setattr(github_issues, "repo_info", lambda repo, remote="upstream": {
        "owner": "acme", "name": "demo", "full_name": "acme/demo",
        "html_url": "https://github.com/acme/demo",
    })
    monkeypatch.setattr(github_pr, "_make_client", lambda token=None: httpx.Client(
        base_url=github_pr.API_ROOT,
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ))

    result = github_issues.delete_issue(connection, "D:/repo", {
        "github_number": 7, "github_repo": "jy-gi/FlowPilot",
    })
    assert result == {"deleted": True, "github_number": 7}
    assert ("GET", "/repos/jy-gi/FlowPilot/issues/7", None) in calls
    graphql = next(call for call in calls if call[1] == "/graphql")
    assert "deleteIssue" in graphql[2]["query"]
    assert graphql[2]["variables"] == {"issueId": "I_issue_node_7"}


def test_delete_issue_reports_graphql_permission_error(monkeypatch):
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={
                "number": 7, "node_id": "I_issue_node_7", "title": "待删除",
            }, request=request)
        return httpx.Response(200, json={
            "errors": [{"message": "Must have admin rights to Repository."}],
        }, request=request)

    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    github_pr.init(connection)
    connection.execute(
        "INSERT INTO github_connection(id,login,name,avatar_url,ciphertext,updated) "
        "VALUES(1,'octocat','','',?, '2026-12-17T00:00:00Z')",
        (b"token",),
    )
    monkeypatch.setattr(github_pr, "_read_connection", lambda conn: "token")
    monkeypatch.setattr(github_pr, "_make_client", lambda token=None: httpx.Client(
        base_url=github_pr.API_ROOT,
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ))
    with pytest.raises(github_pr.GitHubError) as error:
        github_issues.delete_issue(connection, "D:/repo", {
            "github_number": 7, "github_repo": "jy-gi/FlowPilot",
        })
    assert error.value.status_code == 403
    assert "管理员权限" in str(error.value)
