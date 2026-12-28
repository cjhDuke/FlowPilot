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


def connected_db(login="octocat"):
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    github_pr.init(connection)
    connection.execute(
        "INSERT INTO github_connection(id,login,name,avatar_url,ciphertext,updated) "
        "VALUES(1,?,'','',?, '2026-12-17T00:00:00Z')",
        (login, b"token"),
    )
    return connection


def mock_github(monkeypatch, handler):
    monkeypatch.setattr(github_pr, "_read_connection", lambda conn: "token")
    monkeypatch.setattr(github_pr, "_make_client", lambda token=None: httpx.Client(
        base_url=github_pr.API_ROOT,
        transport=httpx.MockTransport(handler),
        trust_env=False,
    ))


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


def test_normalize_issue_derives_pending_review_approved_and_done_states():
    default = github_issues.normalize_issue(make_issue(), "acme/demo")
    assert default["priority"] == "high"
    assert default["status"] == "pending_review"

    unclaimed = github_issues.normalize_issue(
        make_issue(body="没有模板字段", labels=[{"name": "fp:doing"}]),
        "acme/demo",
    )
    assert unclaimed["status"] == "pending_review"
    assert unclaimed["priority"] == "medium"

    approved = github_issues.normalize_issue(
        make_issue(labels=[{"name": "fp:approved"}, {"name": "fp:doing"}]),
        "acme/demo",
    )
    assert approved["status"] == "backlog"
    assert approved["tags"] == []

    legacy_unassigned = github_issues.normalize_issue(
        make_issue(labels=[{"name": "fp:review"}]),
        "acme/demo",
    )
    assert legacy_unassigned["status"] == "pending_review"

    claimed = github_issues.normalize_issue(
        make_issue(assignees=[{"login": "octocat"}]),
        "acme/demo",
    )
    assert claimed["status"] == "doing"

    claimed_approved = github_issues.normalize_issue(
        make_issue(labels=[{"name": "fp:approved"}], assignees=[{"login": "octocat"}]),
        "acme/demo",
    )
    assert claimed_approved["status"] == "doing"

    claimed_doing = github_issues.normalize_issue(
        make_issue(labels=[{"name": "fp:doing"}], assignees=[{"login": "octocat"}]),
        "acme/demo",
    )
    assert claimed_doing["status"] == "doing"

    claimed_ready = github_issues.normalize_issue(
        make_issue(labels=[{"name": "fp:ready"}], assignees=[{"login": "octocat"}]),
        "acme/demo",
    )
    assert claimed_ready["status"] == "ready"

    closed = github_issues.normalize_issue(
        make_issue(
            state="closed",
            labels=[{"name": "fp:approved"}],
            assignees=[{"login": "octocat"}],
        ),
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
        "priority": "medium", "assignee": "octocat",
        "tags": ["UI", "fp:doing", "fp:review", "fp:approved"],
    })
    assert unclaimed["assignees"] == []
    assert unclaimed["labels"] == ["fp:approved", "priority:medium", "UI"]

    pending = github_issues.issue_payload({
        "title": "待审核", "detail": "说明", "status": "pending_review",
        "priority": "high", "assignee": "octocat", "tags": ["UI", "fp:approved"],
    })
    assert pending == {
        "title": "待审核",
        "body": "说明",
        "labels": ["priority:high", "UI"],
        "state": "open",
        "assignees": [],
    }

    doing = github_issues.issue_payload({
        "title": "开发中", "detail": "", "status": "doing",
        "priority": "medium", "assignee": "octocat", "tags": [],
    })
    assert doing["labels"] == ["fp:doing", "priority:medium"]
    assert doing["assignees"] == ["octocat"]

    done = github_issues.issue_payload({
        "title": "完成", "detail": "", "status": "done",
        "priority": "high", "assignee": "octocat", "tags": [],
    })
    assert done["state"] == "closed"
    assert done["labels"] == ["priority:high"]


def test_approval_comment_binds_approval_to_current_content():
    card = {"title": "需求标题", "detail": "需求说明"}
    comment = {"body": github_issues.approval_comment_body(card)}

    assert github_issues.comment_approves_issue(comment, card)
    assert not github_issues.comment_approves_issue(
        comment, {"title": "需求标题", "detail": "批准后被修改的说明"},
    )
    assert github_issues.approval_fingerprint("需求标题", "需求说明") == (
        github_issues.approval_fingerprint(" 需求标题 ", "需求说明")
    )


def test_approval_requires_comment_from_reviewer(monkeypatch):
    card = {
        "github_repo": "acme/demo", "github_number": 7,
        "title": "需要评审", "detail": "批准时说明",
    }
    body = github_issues.approval_comment_body(card)

    def handler(request):
        if request.url.path == "/repos/acme/demo/issues/7/comments":
            return httpx.Response(200, json=[
                {"body": body, "user": {"login": "visitor"}},
                {"body": body, "user": {"login": "reviewer"}},
            ], request=request)
        login = request.url.path.rsplit("/", 2)[-2]
        role = "write" if login == "reviewer" else "read"
        return httpx.Response(200, json={
            "permission": role, "role_name": role, "user": {"login": login},
        }, request=request)

    connection = connected_db()
    mock_github(monkeypatch, handler)

    assert github_issues.approval_is_valid(connection, "D:/repo", card)
    assert not github_issues.approval_is_valid(
        connection, "D:/repo", {**card, "detail": "批准后的新内容"},
    )


def test_pulled_approved_label_requires_matching_approval_record(monkeypatch):
    raw = make_issue(labels=[{"name": "fp:approved"}])
    monkeypatch.setattr(github_issues, "approval_is_valid", lambda *args, **kwargs: False)
    unverified = github_issues._normalize_pulled_issue(
        connected_db(), "D:/repo", raw, "acme/demo",
    )
    assert unverified["status"] == "pending_review"

    monkeypatch.setattr(github_issues, "approval_is_valid", lambda *args, **kwargs: True)
    verified = github_issues._normalize_pulled_issue(
        connected_db(), "D:/repo", raw, "acme/demo",
    )
    assert verified["status"] == "backlog"


def test_update_issue_writes_mapped_payload_through_api(monkeypatch):
    calls = []

    def handler(request):
        payload = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, request.url.path, payload))
        if request.method == "GET" and request.url.path.endswith("/labels"):
            return httpx.Response(200, json=[], request=request)
        if (
            request.method == "GET"
            and request.url.path == "/repos/acme/demo/issues/7"
        ):
            return httpx.Response(200, json=make_issue(), request=request)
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


def test_update_issue_writes_approved_label_for_backlog(monkeypatch):
    calls = []
    created_labels = []

    def handler(request):
        payload = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, request.url.path, payload))
        if request.method == "GET" and request.url.path.endswith("/labels"):
            return httpx.Response(200, json=[
                {"name": "priority:medium"},
                {"name": "UI"},
            ], request=request)
        if (
            request.method == "GET"
            and request.url.path == "/repos/acme/demo/issues/8"
        ):
            return httpx.Response(
                200,
                json=make_issue(number=8, body="说明"),
                request=request,
            )
        if request.method == "POST" and request.url.path.endswith("/labels"):
            created_labels.append(payload)
            return httpx.Response(201, json={"name": payload["name"]}, request=request)
        if request.method == "PATCH" and request.url.path == "/repos/acme/demo/issues/8":
            return httpx.Response(200, json=make_issue(
                number=8,
                title=payload["title"],
                body=payload["body"],
                labels=[{"name": name} for name in payload["labels"]],
                assignees=[],
                updated_at="2026-12-17T10:00:00Z",
            ), request=request)
        return httpx.Response(404, json={"message": "Not Found"}, request=request)

    connection = connected_db()
    mock_github(monkeypatch, handler)
    card = github_issues.update_issue(connection, "D:/repo", {
        "title": "待审核需求", "detail": "说明", "status": "backlog",
        "priority": "medium", "assignee": "", "tags": ["UI"],
        "github_number": 8, "github_repo": "acme/demo",
    })

    assert card["status"] == "backlog"
    assert card["assignee"] == ""
    patch = next(call for call in calls if call[0] == "PATCH")
    assert patch[2]["labels"] == ["fp:approved", "priority:medium", "UI"]
    assert patch[2]["assignees"] == []
    assert created_labels == [{
        "name": "fp:approved",
        "color": github_issues.LABEL_COLORS["fp:approved"],
    }]


def test_update_issue_can_skip_body_refetch_and_body_overwrite(monkeypatch):
    calls = []

    def handler(request):
        payload = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, request.url.path, payload))
        if request.method == "GET" and request.url.path.endswith("/labels"):
            return httpx.Response(200, json=[
                {"name": "fp:approved"},
                {"name": "priority:medium"},
            ], request=request)
        if request.method == "PATCH" and request.url.path == "/repos/acme/demo/issues/9":
            return httpx.Response(200, json=make_issue(
                number=9,
                title=payload["title"],
                body=payload.get("body", "远端说明"),
                labels=[{"name": name} for name in payload["labels"]],
                assignees=[],
                updated_at="2026-12-17T10:00:00Z",
            ), request=request)
        return httpx.Response(404, json={"message": "Not Found"}, request=request)

    connection = connected_db()
    mock_github(monkeypatch, handler)
    card = github_issues.update_issue(
        connection,
        "D:/repo",
        {
            "title": "刚创建的需求", "detail": "说明", "status": "backlog",
            "priority": "medium", "assignee": "", "tags": [],
            "github_number": 9, "github_repo": "acme/demo",
        },
        detail_changed=False,
        include_body=False,
    )

    assert card["status"] == "backlog"
    assert not any(
        method == "GET" and path == "/repos/acme/demo/issues/9"
        for method, path, _ in calls
    )
    patch = next(call for call in calls if call[0] == "PATCH")
    assert "body" not in patch[2]
    assert patch[2]["labels"] == ["fp:approved", "priority:medium"]


def test_close_and_reopen_issue_use_collaborator_patch(monkeypatch):
    calls = []

    def handler(request):
        payload = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, request.url.path, payload))
        if request.method == "PATCH" and request.url.path == "/repos/jy-gi/FlowPilot/issues/7":
            return httpx.Response(200, json={
                "number": 7, "title": "可恢复需求", "state": payload["state"],
                "labels": [{"name": "fp:approved"}],
                "html_url": "https://github.com/jy-gi/FlowPilot/issues/7",
                "updated_at": "2026-12-21T00:00:00Z",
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

    card = {
        "github_number": 7, "github_repo": "jy-gi/FlowPilot",
    }
    closed = github_issues.close_issue(connection, "D:/repo", card)
    reopened = github_issues.reopen_issue(connection, "D:/repo", card)
    assert closed["status"] == "done"
    assert reopened["status"] == "backlog"
    assert calls == [
        ("PATCH", "/repos/jy-gi/FlowPilot/issues/7", {"state": "closed"}),
        ("PATCH", "/repos/jy-gi/FlowPilot/issues/7", {"state": "open"}),
    ]


def test_issue_state_change_keeps_collaborator_permission_error(monkeypatch):
    def handler(request):
        return httpx.Response(
            403, json={"message": "Resource not accessible by integration"},
            request=request,
        )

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
        github_issues.close_issue(connection, "D:/repo", {
            "github_number": 7, "github_repo": "jy-gi/FlowPilot",
        })
    assert error.value.status_code == 403
    assert "权限" in str(error.value)


@pytest.mark.parametrize(
    ("login", "full_name", "permission", "role_name", "allowed"),
    [
        ("octocat", "acme/demo", "write", "write", True),
        ("octocat", "acme/demo", "admin", "admin", True),
        ("octocat", "acme/demo", "maintain", "maintain", True),
        ("octocat", "acme/demo", "write", "maintain", True),
        ("octocat", "acme/demo", "read", "triage", False),
        ("octocat", "acme/demo", "read", "read", False),
        ("octocat", "acme/demo", "none", "none", False),
        ("acme", "acme/demo", "read", "read", True),
    ],
)
def test_review_permission_checks_connected_account_role(
    monkeypatch, login, full_name, permission, role_name, allowed,
):
    requested = []

    def handler(request):
        requested.append(request.url.path)
        return httpx.Response(200, json={
            "permission": permission,
            "role_name": role_name,
            "user": {"login": login},
        }, request=request)

    connection = connected_db(login)
    mock_github(monkeypatch, handler)
    result = github_issues.review_permission(connection, full_name)

    assert set(result) == {"allowed", "login", "permission", "role_name", "reason"}
    assert result["allowed"] is allowed
    assert result["login"] == login
    assert result["permission"] == permission
    assert result["role_name"] == role_name
    owner, _, name = full_name.partition("/")
    assert requested == [f"/repos/{owner}/{name}/collaborators/{login}/permission"]
    if allowed:
        assert "评审" in result["reason"]
    else:
        assert result["reason"] == "仅仓库 owner 或具备写入权限的 collaborator 可通过评审"


def test_review_permission_resolves_repository_from_path(monkeypatch):
    def handler(request):
        assert request.url.path == "/repos/acme/demo/collaborators/octocat/permission"
        return httpx.Response(200, json={
            "permission": "write", "role_name": "write",
        }, request=request)

    monkeypatch.setattr(github_issues, "repo_info", lambda repo, remote="upstream": {
        "owner": "acme", "name": "demo", "full_name": "acme/demo",
    })
    connection = connected_db()
    mock_github(monkeypatch, handler)
    result = github_issues.review_permission(connection, "", repo_path="D:/repo", remote="origin")
    assert result["allowed"] is True


def test_review_permission_denies_when_github_is_not_connected():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    result = github_issues.review_permission(connection, "acme/demo")
    assert result["allowed"] is False
    assert result["login"] == ""
    assert "请先连接 GitHub" in result["reason"]

    github_pr.init(connection)
    result = github_issues.review_permission(connection, "acme/demo")
    assert result["allowed"] is False
    assert "请先连接 GitHub" in result["reason"]


def test_review_permission_denies_when_collaborator_not_found(monkeypatch):
    def handler(request):
        return httpx.Response(404, json={"message": "Not Found"}, request=request)

    connection = connected_db()
    mock_github(monkeypatch, handler)
    result = github_issues.review_permission(connection, "acme/demo")
    assert result["allowed"] is False
    assert result["reason"] == "仅仓库 owner 或具备写入权限的 collaborator 可通过评审"


def test_review_permission_falls_back_to_repository_permissions(monkeypatch):
    requested = []

    def handler(request):
        requested.append(request.url.path)
        if "/collaborators/" in request.url.path:
            return httpx.Response(404, json={"message": "Not Found"}, request=request)
        return httpx.Response(200, json={
            "owner": {"login": "acme"},
            "permissions": {"admin": True, "maintain": True, "push": True, "pull": True},
        }, request=request)

    connection = connected_db("org-owner")
    mock_github(monkeypatch, handler)
    result = github_issues.review_permission(connection, "acme/demo")

    assert result["allowed"] is True
    assert result["permission"] == "admin"
    assert result["role_name"] == "admin"
    assert requested == [
        "/repos/acme/demo/collaborators/org-owner/permission",
        "/repos/acme/demo",
    ]


def test_review_permission_denies_when_permission_cannot_be_confirmed(monkeypatch):
    def handler(request):
        return httpx.Response(502, json={"message": "Bad Gateway"}, request=request)

    connection = connected_db()
    mock_github(monkeypatch, handler)
    result = github_issues.review_permission(connection, "acme/demo")
    assert result["allowed"] is False
    assert result["login"] == "octocat"
    assert "无法确认 GitHub 评审权限" in result["reason"]


def test_has_valid_issue_link_excludes_unlinked_cards():
    assert github_issues.has_valid_issue_link({
        "source": "github",
        "github_number": 7,
        "github_issue_deleted": False,
    })
    assert not github_issues.has_valid_issue_link({
        "source": "github",
        "github_number": None,
        "github_issue_deleted": True,
    })
    assert not github_issues.has_valid_issue_link({
        "source": "local",
        "github_number": 7,
    })


def test_response_error_maps_deleted_issue_410():
    response = httpx.Response(
        410,
        json={"message": "This issue has been deleted."},
        request=httpx.Request("GET", "https://api.github.com/repos/acme/demo/issues/7"),
    )

    error = github_pr._response_error(response)

    assert error.status_code == 410
    assert error.code == "issue_deleted"
    assert "Issue 已删除" in str(error)
    assert github_pr.is_issue_deleted_error(error)


def _mock_pull_pages(monkeypatch, handler):
    connection = connected_db()
    monkeypatch.setattr(github_issues, "repo_info", lambda repo, remote="upstream": {
        "owner": "acme",
        "name": "demo",
        "full_name": "acme/demo",
        "html_url": "https://github.com/acme/demo",
    })
    mock_github(monkeypatch, handler)
    return connection


def test_pull_issues_marks_truncated_pagination_incomplete(monkeypatch):
    requested_pages = []

    def handler(request):
        page = int(request.url.params["page"])
        requested_pages.append(page)
        issues = [
            make_issue(
                number=(page - 1) * 100 + index + 1,
                labels=[{"name": "fp:doing"}],
                assignees=[{"login": "octocat"}],
            )
            for index in range(100)
        ]
        return httpx.Response(200, json=issues, request=request)

    connection = _mock_pull_pages(monkeypatch, handler)
    monkeypatch.setattr(github_issues, "MAX_PAGES", 2)

    result = github_issues.pull_issues(connection, "D:/repo")

    assert requested_pages == [1, 2]
    assert len(result["issues"]) == 200
    assert result["list_complete"] is False


def test_pull_issues_marks_short_list_complete(monkeypatch):
    def handler(request):
        issue = make_issue(
            labels=[{"name": "fp:doing"}],
            assignees=[{"login": "octocat"}],
        )
        return httpx.Response(200, json=[issue], request=request)

    connection = _mock_pull_pages(monkeypatch, handler)

    result = github_issues.pull_issues(connection, "D:/repo")

    assert len(result["issues"]) == 1
    assert result["list_complete"] is True


def test_pull_issues_deduplicates_issue_across_pages(monkeypatch):
    requested_pages = []

    def handler(request):
        page = int(request.url.params["page"])
        requested_pages.append(page)
        issue = make_issue(
            labels=[{"name": "fp:doing"}],
            assignees=[{"login": "octocat"}],
        )
        return httpx.Response(
            200,
            json=[issue] * 100 if page == 1 else [],
            request=request,
        )

    connection = _mock_pull_pages(monkeypatch, handler)

    result = github_issues.pull_issues(connection, "D:/repo")

    assert requested_pages == [1, 2]
    assert len(result["issues"]) == 1
    assert result["issues"][0]["github_number"] == 7
    assert result["list_complete"] is True


@pytest.mark.parametrize(
    ("status", "payload", "expected"),
    [
        (200, make_issue(), False),
        (410, {"message": "This issue has been deleted."}, True),
        (404, {"message": "Not Found"}, False),
        (500, {"message": "Server Error"}, False),
    ],
)
def test_verify_issue_deleted_only_trusts_gone_response(
    monkeypatch, status, payload, expected,
):
    def handler(request):
        return httpx.Response(status, json=payload, request=request)

    connection = connected_db()
    mock_github(monkeypatch, handler)

    result = github_issues.verify_issue_deleted(
        connection,
        "D:/repo",
        {"github_repo": "acme/demo", "github_number": 7},
    )

    assert result is expected
