import base64
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import git_proxy
import git_tree
import github_pr
import key_store
from main import create_app

TOKEN = "github_pat_flowpilot_test_secret_1234567890"


def git(repo, *args):
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def make_repo(tmp_path, remote="https://github.com/acme/demo.git"):
    repo = tmp_path / "demo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "FlowPilot Test")
    git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("initial\n", encoding="utf-8")
    git(repo, "add", "README.md")
    git(repo, "commit", "-m", "initial commit")
    git(repo, "branch", "feature/one")
    git(repo, "remote", "add", "origin", remote)
    return repo


def fake_encrypt(token):
    raw = bytes(byte ^ 0x5A for byte in token.encode("utf-8"))
    return b"test-enc:" + base64.b64encode(raw)


def fake_decrypt(ciphertext):
    assert ciphertext.startswith(b"test-enc:")
    raw = base64.b64decode(ciphertext[len("test-enc:"):])
    return bytes(byte ^ 0x5A for byte in raw).decode("utf-8")


class GitHubMock:
    def __init__(self):
        self.routes = {}
        self.calls = []
        self.lock = threading.Lock()

    def set(self, method, path, payload, status=200, headers=None):
        self.routes[(method, path)] = (status, payload, headers or {})

    def __call__(self, request):
        with self.lock:
            try:
                payload = json.loads(request.content.decode("utf-8")) if request.content else None
            except (ValueError, UnicodeDecodeError):
                payload = None
            self.calls.append({
                "method": request.method,
                "path": request.url.path,
                "params": dict(request.url.params),
                "auth": request.headers.get("authorization", ""),
                "json": payload,
            })
            route = self.routes.get((request.method, request.url.path))
        if route is None:
            return httpx.Response(
                404, json={"message": "Not Found"}, request=request,
            )
        if callable(route):
            route = route(request)
        if isinstance(route, tuple) and len(route) == 3:
            status, payload, headers = route
        else:
            status, payload, headers = 200, route, {}
        return httpx.Response(status, json=payload, headers=headers, request=request)


@pytest.fixture
def service(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    add_fork_remotes(repo)
    database = tmp_path / "github.sqlite3"
    mock = GitHubMock()
    for owner in ("acme", "fork-user"):
        mock.set("GET", f"/repos/{owner}/demo/git/matching-refs/tags/flowpilot/conflict-agent-lock", [])
    mock.set("GET", "/user", {
        "login": "tester",
        "name": "FlowPilot Tester",
        "avatar_url": "https://avatars.example/tester",
    })
    monkeypatch.setattr(github_pr, "_encrypt_token", fake_encrypt)
    monkeypatch.setattr(github_pr, "_decrypt_token", fake_decrypt)

    def client_factory(token=None, transport=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return httpx.Client(
            base_url=github_pr.API_ROOT,
            headers=headers,
            transport=transport or httpx.MockTransport(mock),
            trust_env=False,
            follow_redirects=False,
        )

    monkeypatch.setattr(github_pr, "_make_client", client_factory)
    with TestClient(create_app(database)) as client:
        yield client, repo, database, mock


def connect(client):
    response = client.put("/api/github/connection", json={"token": TOKEN})
    assert response.status_code == 200, response.text
    return response


def add_fork_remotes(repo):
    remotes = set(git(repo, "remote").splitlines())
    git(repo, "remote", "set-url", "origin", "https://github.com/fork-user/demo.git")
    if "upstream" in remotes:
        git(repo, "remote", "set-url", "upstream", "https://github.com/acme/demo.git")
    else:
        git(repo, "remote", "add", "upstream", "https://github.com/acme/demo.git")


def raw_pull(number=12, **overrides):
    value = {
        "number": number,
        "title": "Add pull request support",
        "state": "open",
        "draft": False,
        "merged": False,
        "body": "Implements PR workflow.",
        "html_url": f"https://github.com/acme/demo/pull/{number}",
        "created_at": "2026-12-14T01:00:00Z",
        "updated_at": "2026-12-14T02:00:00Z",
        "closed_at": None,
        "merged_at": None,
        "user": {"login": "alice", "avatar_url": "https://avatars.example/alice"},
        "base": {
            "ref": "main", "sha": "b" * 40, "label": "acme:main",
            "repo": {"full_name": "acme/demo"},
        },
        "head": {
            "ref": "feature/one", "sha": "a" * 40, "label": "acme:feature/one",
            "repo": {"full_name": "acme/demo"},
        },
        "mergeable": True,
        "rebaseable": True,
        "mergeable_state": "clean",
        "merge_commit_sha": None,
        "commits": 1,
        "changed_files": 2,
        "additions": 30,
        "deletions": 4,
        "comments": 1,
        "review_comments": 0,
        "labels": [{"name": "feature", "color": "1d76db"}],
    }
    value.update(overrides)
    return value


@pytest.mark.parametrize("remote,expected", [
    ("https://github.com/acme/demo.git", ("acme", "demo")),
    ("https://github.com/acme/demo/", ("acme", "demo")),
    ("http://github.com/acme/demo", ("acme", "demo")),
    ("git@github.com:acme/demo.git", ("acme", "demo")),
    ("ssh://git@github.com/acme/demo.git", ("acme", "demo")),
    ("ssh://git@github.com:22/acme/demo.git", ("acme", "demo")),
])
def test_parse_github_remote(remote, expected):
    parsed = github_pr.parse_github_remote(remote)
    assert parsed is not None
    assert (parsed["owner"], parsed["name"]) == expected
    assert parsed["full_name"] == "/".join(expected)
    assert parsed["html_url"] == "https://github.com/" + parsed["full_name"]


@pytest.mark.parametrize("remote", [
    "", "https://gitlab.com/acme/demo.git", "https://github.com/acme",
    "https://github.com/acme/demo/extra", "git@notgithub.com:acme/demo.git",
    "https://github.com/../demo.git", "ssh://git@github.com:2222/acme/demo.git",
])
def test_parse_github_remote_rejects_other_locations(remote):
    assert github_pr.parse_github_remote(remote) is None


def test_github_client_reuses_proxy_and_disables_environment_bypass(monkeypatch):
    captured = []

    class FakeClient:
        def __init__(self, **kwargs):
            captured.append(kwargs)

    monkeypatch.setattr(github_pr.httpx, "Client", FakeClient)
    monkeypatch.setattr(
        git_proxy, "proxy_settings",
        lambda environ=None: ("http://127.0.0.1:10808", False),
    )
    github_pr._make_client("probe-token")
    assert captured[0]["proxy"] == "http://127.0.0.1:10808"
    assert captured[0]["trust_env"] is False
    assert captured[0]["follow_redirects"] is False
    assert captured[0]["headers"]["Authorization"] == "Bearer probe-token"

    monkeypatch.setattr(git_proxy, "proxy_settings", lambda environ=None: (None, True))
    github_pr._make_client()
    assert "proxy" not in captured[1]
    assert captured[1]["trust_env"] is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI")
def test_dpapi_encrypts_github_token_and_binds_purpose():
    ciphertext = github_pr._encrypt_token(TOKEN)
    assert TOKEN.encode() not in ciphertext
    assert github_pr._decrypt_token(ciphertext) == TOKEN
    with pytest.raises(key_store.KeyStoreError):
        key_store.unprotect_secret(ciphertext, "another-flowpilot-purpose")


def test_connection_is_encrypted_persisted_and_never_returned(service):
    client, repo, database, _ = service
    response = connect(client)
    assert TOKEN not in response.text
    assert response.json()["connected"] is True
    assert response.json()["account"]["login"] == "tester"
    assert TOKEN.encode() not in database.read_bytes()

    status = client.get("/api/github/status", params={"repo": str(repo)}).json()
    assert status["connected"] is True
    assert status["repository"]["full_name"] == "acme/demo"
    assert status["origin_repository"]["full_name"] == "fork-user/demo"
    assert status["upstream_repository"]["full_name"] == "acme/demo"
    assert status["upstream_required"] is False
    assert status["storage"] == "windows-dpapi"
    assert TOKEN not in json.dumps(status, ensure_ascii=False)

    with TestClient(create_app(database)) as reopened:
        persisted = reopened.get("/api/github/status", params={"repo": str(repo)}).json()
        assert persisted["connected"] is True
        assert persisted["account"]["login"] == "tester"

    assert client.delete("/api/github/connection").status_code == 204
    cleared = client.get("/api/github/status", params={"repo": str(repo)}).json()
    assert cleared["connected"] is False and cleared["configured"] is False


def test_connection_rejects_invalid_token_without_storing_it(service):
    client, _, database, mock = service
    invalid = "short"
    response = client.put("/api/github/connection", json={"token": invalid})
    assert response.status_code == 422
    assert invalid not in response.text
    assert not mock.calls
    conn = sqlite3.connect(database)
    assert conn.execute("SELECT COUNT(*) FROM github_connection").fetchone()[0] == 0
    conn.close()


def test_login_reuses_existing_gcm_credential_without_browser(service, monkeypatch):
    client, _, database, _ = service
    monkeypatch.setattr(github_pr, "_gcm_available", lambda: True)
    monkeypatch.setattr(
        github_pr, "_read_gcm_credential",
        lambda username="": {"username": "tester", "token": TOKEN},
    )
    launched = []
    monkeypatch.setattr(
        github_pr, "_launch_gcm_login",
        lambda cancel_event, username="": launched.append(username),
    )

    response = client.post("/api/github/login", json={"force": False, "username": ""})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "connected"
    assert body["connection"]["connected"] is True
    assert body["connection"]["account"]["login"] == "tester"
    assert launched == []
    assert TOKEN.encode() not in database.read_bytes()


def test_login_browser_flow_polls_token_and_connects(service, monkeypatch):
    client, _, database, _ = service
    state = {"logged_in": False}
    monkeypatch.setattr(github_pr, "_gcm_available", lambda: True)

    def read(username=""):
        return {"username": "tester", "token": TOKEN} if state["logged_in"] else None

    def launch(cancel_event, username=""):
        state["logged_in"] = True

    monkeypatch.setattr(github_pr, "_read_gcm_credential", read)
    monkeypatch.setattr(github_pr, "_launch_gcm_login", launch)

    response = client.post("/api/github/login", json={"force": False})
    assert response.status_code == 200, response.text
    payload = response.json()
    login_id = payload["login_id"]
    assert payload["status"] == "pending"
    deadline = time.time() + 3
    while time.time() < deadline:
        current = client.get(f"/api/github/login/{login_id}")
        assert current.status_code == 200
        payload = current.json()
        if payload["status"] != "pending":
            break
        time.sleep(0.02)
    assert payload["status"] == "connected", payload
    assert payload["connection"]["account"]["login"] == "tester"
    status = client.get("/api/github/status").json()
    assert status["connected"] is True
    assert status["account"]["login"] == "tester"
    assert TOKEN.encode() not in database.read_bytes()


def test_login_browser_flow_can_be_cancelled(service, monkeypatch):
    client, _, _, _ = service
    launched = threading.Event()
    cancelled = threading.Event()
    monkeypatch.setattr(github_pr, "_gcm_available", lambda: True)
    monkeypatch.setattr(github_pr, "_read_gcm_credential", lambda username="": None)

    def launch(cancel_event, username=""):
        launched.set()
        if cancel_event.wait(5):
            cancelled.set()
            raise github_pr._LoginCancelled()

    monkeypatch.setattr(github_pr, "_launch_gcm_login", launch)
    response = client.post("/api/github/login", json={})
    assert response.status_code == 200, response.text
    login_id = response.json()["login_id"]
    assert launched.wait(2)
    assert client.delete(f"/api/github/login/{login_id}").status_code == 204
    assert cancelled.wait(2)
    current = client.get(f"/api/github/login/{login_id}")
    assert current.status_code == 200
    assert current.json()["status"] == "cancelled"


def test_force_login_opens_browser_instead_of_reusing_credential(service, monkeypatch):
    client, _, _, _ = service
    state = {"launched": False}
    monkeypatch.setattr(github_pr, "_gcm_available", lambda: True)

    def read(username=""):
        return {"username": "tester", "token": TOKEN} if state["launched"] else None

    def launch(cancel_event, username=""):
        state["launched"] = True

    monkeypatch.setattr(github_pr, "_read_gcm_credential", read)
    monkeypatch.setattr(github_pr, "_launch_gcm_login", launch)
    response = client.post("/api/github/login", json={"force": True})
    assert response.status_code == 200, response.text
    login_id = response.json()["login_id"]
    assert login_id
    deadline = time.time() + 3
    payload = {}
    while time.time() < deadline:
        payload = client.get(f"/api/github/login/{login_id}").json()
        if payload["status"] != "pending":
            break
        time.sleep(0.02)
    assert state["launched"] is True
    assert payload["status"] == "connected", payload


def test_login_reports_missing_git_credential_manager(service, monkeypatch):
    client, _, database, _ = service
    monkeypatch.setattr(github_pr, "_gcm_available", lambda: False)
    response = client.post("/api/github/login", json={})
    assert response.status_code == 503
    assert "Git Credential Manager" in response.json()["detail"]
    conn = sqlite3.connect(database)
    assert conn.execute("SELECT COUNT(*) FROM github_connection").fetchone()[0] == 0
    conn.close()


def test_gcm_executable_probe_detaches_stdin(monkeypatch):
    calls = []

    class Result:
        returncode = 0
        stdout = "C:/missing/git-core"

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return Result()

    monkeypatch.setattr(github_pr.shutil, "which", lambda name: None)
    monkeypatch.setattr(github_pr.subprocess, "run", fake_run)
    assert github_pr._gcm_executable() == ""
    assert calls and calls[0][0] == ["git", "--exec-path"]
    assert calls[0][1]["stdin"] is subprocess.DEVNULL


def test_missing_upstream_uses_origin_as_single_repository(service, tmp_path):
    client, _, _, mock = service
    solo_parent = tmp_path / "solo"
    solo_parent.mkdir()
    solo = make_repo(solo_parent)
    connect(client)

    status = client.get("/api/github/status", params={"repo": str(solo)}).json()
    assert status["repository"]["full_name"] == "acme/demo"
    assert status["origin_repository"]["full_name"] == "acme/demo"
    assert status["upstream_repository"] is None
    assert status["upstream_required"] is False
    assert status["fork"]["is_fork"] is False
    assert status["fork"]["upstream"] is None
    assert status["fork"]["upstream_remote"] == ""
    assert status["fork"]["upstream_required"] is False

    mock.set("GET", "/repos/acme/demo/pulls", [])
    response = client.get("/api/github/pulls", params={"repo": str(solo)})
    assert response.status_code == 200, response.text
    assert response.json()["repository"]["full_name"] == "acme/demo"

    mock.set("POST", "/repos/acme/demo/pulls", {
        "number": 9, "title": "Single repository PR", "body": "", "state": "open",
        "html_url": "https://github.com/acme/demo/pull/9",
        "base": {"ref": "main", "repo": {"full_name": "acme/demo"}},
        "head": {"ref": "feature/one", "repo": {"full_name": "acme/demo"}},
    })
    created = client.post("/api/github/pulls", json={
        "repo": str(solo), "base": "main", "head": "feature/one",
        "title": "Single repository PR", "body": "", "draft": False, "push": False,
    })
    assert created.status_code == 201, created.text
    assert mock.calls[-1]["json"]["head"] == "feature/one"


def test_configure_upstream_from_url_adds_and_updates_remote(service, tmp_path):
    client, _, _, _ = service
    solo_parent = tmp_path / "solo-configure"
    solo_parent.mkdir()
    solo = make_repo(solo_parent, remote="https://github.com/fork-user/demo.git")

    response = client.put("/api/github/upstream", json={
        "repo": str(solo), "url": "https://github.com/acme/demo",
    })
    assert response.status_code == 200, response.text
    status = response.json()
    assert status["fork"]["is_fork"] is True
    assert status["repository"]["full_name"] == "acme/demo"
    assert status["origin_repository"]["full_name"] == "fork-user/demo"
    assert status["upstream_required"] is False
    assert status["upstream_url"] == "https://github.com/acme/demo.git"
    assert git(solo, "remote", "get-url", "upstream") == "https://github.com/acme/demo.git"

    updated = client.put("/api/github/upstream", json={
        "repo": str(solo), "url": "github.com/original/demo",
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()["repository"]["full_name"] == "original/demo"
    assert git(solo, "remote", "get-url", "upstream") == "https://github.com/original/demo.git"


def test_configure_upstream_rejects_invalid_and_same_origin(service, tmp_path):
    client, _, _, _ = service
    solo_parent = tmp_path / "solo-invalid"
    solo_parent.mkdir()
    solo = make_repo(solo_parent, remote="https://github.com/fork-user/demo.git")
    before = git(solo, "remote", "get-url", "origin")

    invalid = client.put("/api/github/upstream", json={
        "repo": str(solo), "url": "https://gitlab.com/acme/demo.git",
    })
    assert invalid.status_code == 422
    assert "有效的 GitHub 仓库地址" in invalid.json()["detail"]

    same = client.put("/api/github/upstream", json={
        "repo": str(solo), "url": "https://github.com/fork-user/demo",
    })
    assert same.status_code == 422
    assert "不能与个人远端 origin 相同" in same.json()["detail"]

    remotes = git(solo, "remote").splitlines()
    assert "upstream" not in remotes
    assert git(solo, "remote", "get-url", "origin") == before


def test_list_pulls_uses_proxy_client_and_normalizes(service):
    client, repo, _, mock = service
    connect(client)
    mock.set("GET", "/repos/acme/demo/pulls", [raw_pull()])
    response = client.get(
        "/api/github/pulls",
        params={"repo": str(repo), "state": "all", "page": 2, "per_page": 20},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["repository"]["full_name"] == "acme/demo"
    assert body["pulls"][0]["number"] == 12
    assert body["pulls"][0]["head"]["ref"] == "feature/one"
    assert body["pulls"][0]["labels"] == [{"name": "feature", "color": "1d76db"}]
    call = next(item for item in mock.calls if item["path"].endswith("/pulls"))
    assert call["auth"] == f"Bearer {TOKEN}"
    assert call["params"] == {
        "state": "all", "page": "2", "per_page": "20",
        "sort": "updated", "direction": "desc",
    }


def test_fork_status_and_list_pulls_target_upstream(service):
    client, repo, _, mock = service
    add_fork_remotes(repo)
    connect(client)

    status = client.get("/api/github/status", params={"repo": str(repo)}).json()
    assert status["fork"]["is_fork"] is True
    assert status["fork"]["origin_remote"] == "origin"
    assert status["fork"]["upstream_remote"] == "upstream"
    assert status["repository"]["full_name"] == "acme/demo"
    assert status["origin_repository"]["full_name"] == "fork-user/demo"
    assert status["upstream_repository"]["full_name"] == "acme/demo"

    mock.set("GET", "/repos/acme/demo/pulls", [raw_pull(31)])
    response = client.get("/api/github/pulls", params={"repo": str(repo)})
    assert response.status_code == 200, response.text
    assert response.json()["repository"]["full_name"] == "acme/demo"
    assert response.json()["pulls"][0]["number"] == 31
    assert any(call["path"] == "/repos/acme/demo/pulls" for call in mock.calls)


def test_upstream_branch_detects_missing_tracking_ref(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    add_fork_remotes(repo)
    head = git(repo, "rev-parse", "HEAD")
    mock = GitHubMock()
    mock.set("GET", "/repos/acme/demo/branches/main", {"commit": {"sha": head}})
    monkeypatch.setattr(github_pr, "_read_connection", lambda _: TOKEN)
    monkeypatch.setattr(github_pr, "_make_client", lambda _: httpx.Client(
        base_url=github_pr.API_ROOT, transport=httpx.MockTransport(mock),
    ))

    body = github_pr.upstream_branch_status(None, repo=str(repo))

    assert body["upstream_sha"] == ""
    assert body["updated"] and body["remote_changed"]
    assert not body["local_differs"]
    assert not git(repo, "for-each-ref", "refs/remotes/upstream/main")


def test_upstream_branch_reports_new_main_commit_without_changing_local_refs(service):
    client, repo, _, mock = service
    connect(client)
    local_sha = git(repo, "rev-parse", "HEAD")
    git(repo, "update-ref", "refs/remotes/upstream/main", local_sha)
    remote_sha = "e" * 40
    mock.set("GET", "/repos/acme/demo/branches/main", {
        "name": "main", "commit": {"sha": remote_sha},
    })

    response = client.get("/api/github/upstream-branch", params={
        "repo": str(repo), "branch": "main",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["updated"] is True
    assert body["sha"] == remote_sha
    assert body["remote_changed"] is True
    assert body["origin_differs"] is False
    assert body["local_differs"] is True
    assert body["local_sha"] == local_sha
    assert git(repo, "rev-parse", "refs/remotes/upstream/main") == local_sha
    assert any(call["path"] == "/repos/acme/demo/branches/main" for call in mock.calls)

    mock.set("GET", "/repos/acme/demo/branches/main", {
        "name": "main", "commit": {"sha": local_sha},
    })
    current = client.get("/api/github/upstream-branch", params={
        "repo": str(repo), "branch": "main",
    }).json()
    assert current["updated"] is False
    assert current["remote_changed"] is False
    assert current["local_differs"] is False

    (repo / "local-main.txt").write_text("local\n", encoding="utf-8")
    git(repo, "add", "local-main.txt")
    git(repo, "commit", "-m", "local main advance")
    local_only = client.get("/api/github/upstream-branch", params={
        "repo": str(repo), "branch": "main",
    }).json()
    assert local_only["updated"] is True
    assert local_only["remote_changed"] is False
    assert local_only["local_differs"] is True
    new_local = git(repo, "rev-parse", "HEAD")
    mock.set("GET", "/repos/acme/demo/branches/main", {
        "name": "main", "commit": {"sha": new_local},
    })
    git(repo, "update-ref", "refs/remotes/upstream/main", new_local)
    git(repo, "update-ref", "refs/remotes/origin/main", local_sha)
    origin_only = client.get("/api/github/upstream-branch", params={
        "repo": str(repo), "branch": "main",
    }).json()
    assert origin_only["updated"] is True
    assert origin_only["remote_changed"] is False
    assert origin_only["origin_differs"] is True
    assert origin_only["local_differs"] is False


def test_fork_create_pull_uses_fork_head_and_upstream_base(service):
    client, repo, _, mock = service
    add_fork_remotes(repo)
    connect(client)
    mock.set("POST", "/repos/acme/demo/pulls", raw_pull(32))

    response = client.post("/api/github/pulls", json={
        "repo": str(repo), "base": "main", "head": "feature/one",
        "title": "Fork pull request", "body": "From fork", "draft": False, "push": False,
    })
    assert response.status_code == 201, response.text
    call = next(
        item for item in mock.calls
        if item["method"] == "POST" and item["path"] == "/repos/acme/demo/pulls"
    )
    assert call["json"]["head"] == "fork-user:feature/one"
    assert call["json"]["head_repo"] == "fork-user/demo"
    assert call["json"]["base"] == "main"


def test_fork_pull_detail_checks_use_head_repository(service):
    client, repo, _, mock = service
    add_fork_remotes(repo)
    connect(client)
    pull = raw_pull(33)
    pull["head"]["repo"]["full_name"] = "fork-user/demo"
    mock.set("GET", "/repos/acme/demo/pulls/33", pull)
    mock.set("GET", "/repos/acme/demo/pulls/33/commits", [])
    mock.set("GET", "/repos/acme/demo/pulls/33/files", [])
    mock.set("GET", "/repos/acme/demo/pulls/33/reviews", [])
    mock.set("GET", "/repos/acme/demo/issues/33/comments", [])
    mock.set("GET", "/repos/acme/demo/pulls/33/comments", [])
    mock.set("GET", f"/repos/fork-user/demo/commits/{'a' * 40}/check-runs", {
        "check_runs": [{
            "name": "CI", "status": "completed", "conclusion": "success",
            "html_url": "",
        }],
    })
    mock.set("GET", f"/repos/fork-user/demo/commits/{'a' * 40}/status", {
        "state": "success", "statuses": [],
    })

    response = client.get("/api/github/pulls/33", params={"repo": str(repo)})
    assert response.status_code == 200, response.text
    assert response.json()["checks"]["state"] == "success"
    assert any(
        call["path"] == f"/repos/fork-user/demo/commits/{'a' * 40}/check-runs"
        for call in mock.calls
    )
    assert not any(
        call["path"] == f"/repos/acme/demo/commits/{'a' * 40}/check-runs"
        for call in mock.calls
    )


def test_fork_merge_targets_upstream_repository(service, monkeypatch):
    client, repo, _, mock = service
    add_fork_remotes(repo)
    assert github_pr._workspace(repo)["base"]["git_url"] == "https://github.com/acme/demo.git"
    connect(client)
    mock.set("GET", "/repos/acme/demo/pulls/34", raw_pull(34))
    mock.set("PUT", "/repos/acme/demo/pulls/34/merge", {
        "merged": True, "sha": "d" * 40, "message": "merged",
    })
    monkeypatch.setattr(
        github_pr, "_sync_after_merge",
        lambda path, branch: {"status": "synced", "branch": branch, "message": "已快进"},
    )
    response = client.post("/api/github/pulls/34/merge", json={
        "repo": str(repo), "confirm": True, "sync": True,
    })
    assert response.status_code == 200, response.text
    assert any(
        call["method"] == "PUT" and call["path"] == "/repos/acme/demo/pulls/34/merge"
        for call in mock.calls
    )


def test_pull_detail_collects_commits_files_reviews_comments_and_checks(service):
    client, repo, _, mock = service
    connect(client)
    pull = raw_pull()
    mock.set("GET", "/repos/acme/demo/pulls/12", pull)
    mock.set("GET", "/repos/acme/demo/pulls/12/commits", [{
        "sha": "c" * 40,
        "commit": {
            "message": "feat: add PR center",
            "author": {"name": "Alice", "email": "alice@example.com",
                       "date": "2026-12-14T01:00:00Z"},
            "committer": {"name": "Alice", "date": "2026-12-14T01:00:00Z"},
        },
        "author": {"login": "alice"},
        "html_url": "https://github.com/acme/demo/commit/" + "c" * 40,
        "parents": [{"sha": "b" * 40}],
    }])
    mock.set("GET", "/repos/acme/demo/pulls/12/files", [{
        "filename": "frontend/dist/git-tree.js", "status": "modified",
        "additions": 12, "deletions": 2, "changes": 14, "patch": "@@ -1 +1 @@",
    }])
    mock.set("GET", "/repos/acme/demo/pulls/12/reviews", [{
        "id": 1, "user": {"login": "bob"}, "state": "APPROVED",
        "body": "Looks good", "submitted_at": "2026-12-14T03:00:00Z",
    }])
    mock.set("GET", "/repos/acme/demo/issues/12/comments", [{
        "id": 2, "user": {"login": "alice"}, "body": "Ready for review",
        "created_at": "2026-12-14T02:00:00Z",
    }])
    mock.set("GET", "/repos/acme/demo/pulls/12/comments", [{
        "id": 3, "user": {"login": "bob"}, "body": "Small nit",
        "path": "README.md", "line": 4, "created_at": "2026-12-14T02:30:00Z",
    }])
    mock.set("GET", f"/repos/acme/demo/commits/{'a' * 40}/check-runs",
             {"message": "Resource not accessible by personal access token"}, 403)
    mock.set("GET", f"/repos/acme/demo/commits/{'a' * 40}/status", {
        "state": "success",
        "statuses": [{"context": "ci/test", "state": "success",
                      "description": "passed", "target_url": ""}],
    })
    response = client.get("/api/github/pulls/12", params={"repo": str(repo)})
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["pull"]["body"] == "Implements PR workflow."
    assert detail["commits"][0]["short"] == "c" * 7
    assert detail["commits"][0]["author"]["login"] == "alice"
    assert detail["files"][0]["filename"] == "frontend/dist/git-tree.js"
    assert detail["files"][0]["patch"] == "@@ -1 +1 @@"
    assert detail["files"][0]["patch_truncated"] is False
    assert detail["reviews"][0]["state"] == "APPROVED"
    assert [item["kind"] for item in detail["comments"]] == ["issue", "review"]
    assert detail["comments"][1]["path"] == "README.md"
    assert detail["checks"]["state"] == "success"
    assert detail["checks"]["statuses"][0]["context"] == "ci/test"
    assert detail["warnings"]


def test_normalize_file_marks_truncated_patch():
    file = github_pr._normalize_file({
        "filename": "large.txt",
        "patch": "x" * (github_pr.PATCH_LIMIT + 1),
    })
    assert len(file["patch"]) == github_pr.PATCH_LIMIT
    assert file["patch_truncated"] is True


def test_pull_checks_endpoint_returns_ci_feedback_summary(service):
    client, repo, _, mock = service
    connect(client)
    mock.set("GET", "/repos/acme/demo/pulls/41", raw_pull(41))
    mock.set("GET", f"/repos/acme/demo/commits/{'a' * 40}/check-runs", {
        "check_runs": [
            {
                "name": "unit",
                "status": "completed",
                "conclusion": "success",
                "html_url": "https://github.com/acme/demo/runs/1",
                "started_at": "2026-12-15T01:00:00Z",
                "completed_at": "2026-12-15T01:00:42Z",
                "app": {"name": "GitHub Actions"},
            },
            {
                "name": "integration",
                "status": "in_progress",
                "conclusion": None,
                "html_url": "https://github.com/acme/demo/runs/2",
            },
        ],
    })
    mock.set("GET", f"/repos/acme/demo/commits/{'a' * 40}/status", {
        "state": "success",
        "statuses": [{
            "context": "ci/lint",
            "state": "success",
            "description": "lint passed",
            "target_url": "https://github.com/acme/demo/runs/3",
        }],
    })

    response = client.get(
        "/api/github/pulls/41/checks", params={"repo": str(repo)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["number"] == 41
    assert body["pull"]["head"]["ref"] == "feature/one"
    checks = body["checks"]
    assert checks["state"] == "pending"
    assert checks["summary"] == {
        "total": 3, "success": 2, "failure": 0, "pending": 1,
        "skipped": 0, "neutral": 0, "unknown": 0,
    }
    runs = {item["name"]: item for item in checks["runs"]}
    assert runs["unit"]["state"] == "success"
    assert runs["integration"]["state"] == "pending"
    assert checks["statuses"][0]["state"] == "success"
    assert existing_call_path(mock, "/repos/acme/demo/commits/" + "a" * 40 + "/check-runs")


def existing_call_path(mock, path):
    return any(call["path"] == path for call in mock.calls)


def test_list_pulls_can_include_ci_feedback_for_open_pulls(service):
    client, repo, _, mock = service
    connect(client)
    open_pull = raw_pull(51)
    closed_pull = raw_pull(52, state="closed")
    closed_pull["head"]["sha"] = "e" * 40
    mock.set("GET", "/repos/acme/demo/pulls", [open_pull, closed_pull])
    mock.set("GET", f"/repos/acme/demo/commits/{'a' * 40}/check-runs", {
        "check_runs": [{
            "name": "CI", "status": "completed", "conclusion": "failure",
        }],
    })
    mock.set("GET", f"/repos/acme/demo/commits/{'a' * 40}/status", {
        "state": "failure", "statuses": [],
    })
    mock.set("GET", f"/repos/acme/demo/commits/{'e' * 40}/check-runs", {
        "check_runs": [],
    })
    mock.set("GET", f"/repos/acme/demo/commits/{'e' * 40}/status", {
        "state": "", "statuses": [],
    })

    response = client.get("/api/github/pulls", params={
        "repo": str(repo), "state": "all", "include_checks": "true",
    })
    assert response.status_code == 200, response.text
    pulls = {item["number"]: item for item in response.json()["pulls"]}
    assert pulls[51]["checks"]["state"] == "failure"
    assert pulls[51]["checks"]["summary"]["failure"] == 1
    assert "checks" not in pulls[52]
    assert existing_call_path(
        mock, "/repos/acme/demo/commits/" + "a" * 40 + "/check-runs",
    )
    assert not existing_call_path(
        mock, "/repos/acme/demo/commits/" + "e" * 40 + "/check-runs",
    )


def test_list_pulls_ci_permission_error_degrades_to_unknown(service):
    client, repo, _, mock = service
    connect(client)
    mock.set("GET", "/repos/acme/demo/pulls", [raw_pull(61)])
    mock.set("GET", f"/repos/acme/demo/commits/{'a' * 40}/check-runs",
             {"message": "Resource not accessible by personal access token"}, 403)
    mock.set("GET", f"/repos/acme/demo/commits/{'a' * 40}/status",
             {"message": "Resource not accessible by personal access token"}, 403)

    response = client.get("/api/github/pulls", params={
        "repo": str(repo), "state": "open", "include_checks": "true",
    })
    assert response.status_code == 200, response.text
    checks = response.json()["pulls"][0]["checks"]
    assert checks["state"] == "unknown"
    assert checks["summary"]["total"] == 0


def test_create_pull_validates_branches_and_can_push_first(service, monkeypatch):
    client, repo, _, mock = service
    connect(client)
    mock.set("POST", "/repos/acme/demo/pulls", raw_pull(21))
    response = client.post("/api/github/pulls", json={
        "repo": str(repo), "base": "main", "head": "feature/one",
        "title": "Add PR support", "body": "Body", "draft": True, "push": False,
    })
    assert response.status_code == 201, response.text
    create_call = next(item for item in mock.calls if item["method"] == "POST")
    assert create_call["auth"] == f"Bearer {TOKEN}"

    pushed = []

    def fake_push(**kwargs):
        pushed.append(kwargs)
        return {"message": ""}

    monkeypatch.setattr(git_tree, "push_branch", fake_push)
    mock.set("POST", "/repos/acme/demo/pulls", raw_pull(22))
    response = client.post("/api/github/pulls", json={
        "repo": str(repo), "base": "main", "head": "feature/one",
        "title": "Push and create", "body": "", "draft": False, "push": True,
    })
    assert response.status_code == 201, response.text
    assert pushed[0]["branch"] == "feature/one"
    assert pushed[0]["remote"] == "origin"
    assert pushed[0]["force"] is False

    before = len(mock.calls)
    same = client.post("/api/github/pulls", json={
        "repo": str(repo), "base": "main", "head": "main",
        "title": "Invalid", "body": "", "draft": False, "push": False,
    })
    assert same.status_code == 422
    assert len(mock.calls) == before


def test_create_pull_maps_github_auth_error_without_leaking_token(service):
    client, repo, _, mock = service
    connect(client)
    mock.set("POST", "/repos/acme/demo/pulls",
             {"message": f"Bad credentials for {TOKEN}"}, 401)
    response = client.post("/api/github/pulls", json={
        "repo": str(repo), "base": "main", "head": "feature/one",
        "title": "Denied", "body": "", "draft": False, "push": False,
    })
    assert response.status_code == 401
    assert "登录凭据无效" in response.json()["detail"]
    assert TOKEN not in response.text


def test_update_and_comment_pull(service):
    client, repo, _, mock = service
    connect(client)
    mock.set("PATCH", "/repos/acme/demo/pulls/12",
             raw_pull(12, title="Updated title", state="closed"))
    response = client.patch("/api/github/pulls/12", json={
        "repo": str(repo), "title": "Updated title",
        "body": "Updated body", "state": "closed",
    })
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "closed"

    mock.set("POST", "/repos/acme/demo/issues/12/comments", {
        "id": 7, "user": {"login": "tester"}, "body": "Thanks",
        "created_at": "2026-12-14T04:00:00Z",
        "html_url": "https://github.com/acme/demo/pull/12#issuecomment-7",
    })
    response = client.post("/api/github/pulls/12/comments", json={
        "repo": str(repo), "body": "Thanks",
    })
    assert response.status_code == 200, response.text
    assert response.json()["comment"]["body"] == "Thanks"


def test_merge_requires_confirmation_draft_guard_and_local_sync(service, monkeypatch):
    client, repo, _, mock = service
    connect(client)
    before = len(mock.calls)
    refused = client.post("/api/github/pulls/55/merge", json={
        "repo": str(repo), "confirm": False,
    })
    assert refused.status_code == 409
    assert len(mock.calls) == before

    mock.set("GET", "/repos/acme/demo/pulls/55", raw_pull(55, draft=True))
    draft = client.post("/api/github/pulls/55/merge", json={
        "repo": str(repo), "confirm": True,
    })
    assert draft.status_code == 409 and "草稿" in draft.json()["detail"]

    mock.set("GET", "/repos/acme/demo/pulls/55", raw_pull(55))
    mock.set("PUT", "/repos/acme/demo/pulls/55/merge", {
        "merged": True, "sha": "d" * 40, "message": "Pull Request successfully merged",
    })
    synced = []

    def fake_sync(path, branch):
        synced.append((path, branch))
        return {"status": "synced", "branch": branch, "message": "已快进"}

    monkeypatch.setattr(github_pr, "_sync_after_merge", fake_sync)
    response = client.post("/api/github/pulls/55/merge", json={
        "repo": str(repo), "confirm": True, "sync": True,
        "method": "squash", "commit_title": "feat: merge PR",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["merged"] is True
    assert body["sha"] == "d" * 40
    assert body["local_sync"]["status"] == "synced"
    assert synced == [(str(repo), "main")]
    merge_call = next(item for item in mock.calls if item["method"] == "PUT")
    assert merge_call["path"].endswith("/pulls/55/merge")
    records = client.get("/api/git/topology", params={
        "repo": str(repo),
    }).json()["merge_records"]
    record = next(item for item in records if item["number"] == 55)
    assert record["method"] == "squash"
    assert record["source_sha"] == "a" * 40
    assert record["target_sha"] == "d" * 40


def test_merge_after_fetch_fast_forwards_clean_local_branch(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOWPILOT_GIT_PROXY", "direct")
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)],
                   check=True, capture_output=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(bare), str(seed)],
                   check=True, capture_output=True)
    git(seed, "config", "user.name", "Test")
    git(seed, "config", "user.email", "test@example.com")
    (seed / "README.md").write_text("initial\n", encoding="utf-8")
    git(seed, "add", "README.md")
    git(seed, "commit", "-m", "initial")
    git(seed, "branch", "-M", "main")
    git(seed, "push", "-u", "origin", "main")

    local = tmp_path / "local"
    subprocess.run(["git", "clone", str(bare), str(local)],
                   check=True, capture_output=True)
    git(local, "config", "user.name", "Test")
    git(local, "config", "user.email", "test@example.com")
    git(local, "switch", "-c", "feature/one")
    (local / "feature.txt").write_text("feature\n", encoding="utf-8")
    git(local, "add", "feature.txt")
    git(local, "commit", "-m", "feature work")
    git(local, "push", "-u", "origin", "feature/one")
    git(local, "switch", "main")

    remote_merge = tmp_path / "remote_merge"
    subprocess.run(["git", "clone", str(bare), str(remote_merge)],
                   check=True, capture_output=True)
    git(remote_merge, "config", "user.name", "Test")
    git(remote_merge, "config", "user.email", "test@example.com")
    git(remote_merge, "fetch", "origin")
    git(remote_merge, "merge", "--no-ff", "origin/feature/one", "-m", "merge PR")
    git(remote_merge, "push", "origin", "main")

    result = github_pr._sync_after_merge(str(local), "main")
    assert result["status"] == "synced"
    assert git(local, "rev-parse", "main") == git(bare, "rev-parse", "main")

    (remote_merge / "next.txt").write_text("next\n", encoding="utf-8")
    git(remote_merge, "add", "next.txt")
    git(remote_merge, "commit", "-m", "next remote commit")
    git(remote_merge, "push", "origin", "main")
    before = git(local, "rev-parse", "main")
    (local / "dirty.txt").write_text("uncommitted\n", encoding="utf-8")
    skipped = github_pr._sync_after_merge(str(local), "main")
    assert skipped["status"] == "skipped"
    assert "未提交改动" in skipped["message"]
    assert git(local, "rev-parse", "main") == before


def test_merge_after_fetch_fast_forwards_local_branch_from_upstream_fork(
        tmp_path, monkeypatch):
    monkeypatch.setenv("FLOWPILOT_GIT_PROXY", "direct")
    upstream = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(upstream)],
                   check=True, capture_output=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(upstream), str(seed)],
                   check=True, capture_output=True)
    git(seed, "config", "user.name", "Test")
    git(seed, "config", "user.email", "test@example.com")
    (seed / "README.md").write_text("initial\n", encoding="utf-8")
    git(seed, "add", "README.md")
    git(seed, "commit", "-m", "initial")
    git(seed, "branch", "-M", "main")
    git(seed, "push", "-u", "origin", "main")

    fork = tmp_path / "fork.git"
    subprocess.run(["git", "clone", "--bare", str(upstream), str(fork)],
                   check=True, capture_output=True)
    local = tmp_path / "local"
    subprocess.run(["git", "clone", str(fork), str(local)],
                   check=True, capture_output=True)
    git(local, "config", "user.name", "Test")
    git(local, "config", "user.email", "test@example.com")
    git(local, "remote", "add", "upstream", str(upstream))

    remote_merge = tmp_path / "upstream_writer"
    subprocess.run(["git", "clone", str(upstream), str(remote_merge)],
                   check=True, capture_output=True)
    git(remote_merge, "config", "user.name", "Test")
    git(remote_merge, "config", "user.email", "test@example.com")
    (remote_merge / "next.txt").write_text("upstream change\n", encoding="utf-8")
    git(remote_merge, "add", "next.txt")
    git(remote_merge, "commit", "-m", "upstream change")
    git(remote_merge, "push", "origin", "main")

    upstream_sha = git(upstream, "rev-parse", "main")
    fork_before = git(fork, "rev-parse", "main")
    result = github_pr._sync_after_merge(str(local), "main")
    assert result["status"] == "synced"
    assert git(local, "rev-parse", "main") == upstream_sha
    assert git(fork, "rev-parse", "main") == fork_before
    assert "Fork" in result["message"]


def test_requirement_pull_matches_fork_and_guards_tested_sha(service):
    client, repo, _, mock = service
    connect(client)
    pull = raw_pull(55)
    pull["head"]["repo"]["full_name"] = "fork-user/demo"
    mock.set("GET", "/repos/acme/demo/pulls", [raw_pull(54), pull])
    with client.app.state.connect() as conn:
        found = github_pr.find_branch_pull(conn, repo, "feature/one")
        assert found["number"] == 55 and found["body"] == pull["body"]
    mock.set("GET", "/repos/acme/demo/pulls/55", pull)
    mock.set("PUT", "/repos/acme/demo/pulls/55/merge", {"merged": True, "sha": "d" * 40})
    payload = {"repo": str(repo), "confirm": True, "sync": False, "expected_head": "feature/one",
               "expected_base": "main", "expected_sha": "f" * 40}
    assert client.post("/api/github/pulls/55/merge", json=payload).status_code == 409
    assert not any(call["method"] == "PUT" for call in mock.calls)
    payload["expected_sha"] = "a" * 40
    response = client.post("/api/github/pulls/55/merge", json=payload)
    assert response.status_code == 200, response.text
    assert next(call for call in mock.calls if call["method"] == "PUT")["json"]["sha"] == "a" * 40


def test_merge_recovers_after_local_write_failure_without_repeating_put(
    service, monkeypatch,
):
    client, repo, _, mock = service
    connect(client)
    state = {"merged": False}

    def current_pull(_request):
        if state["merged"]:
            return raw_pull(
                56,
                state="closed",
                merged=True,
                merge_commit_sha="d" * 40,
            )
        return raw_pull(56)

    def merge_pull(_request):
        state["merged"] = True
        return {"merged": True, "sha": "d" * 40}

    mock.routes[("GET", "/repos/acme/demo/pulls/56")] = current_pull
    mock.routes[("PUT", "/repos/acme/demo/pulls/56/merge")] = merge_pull
    original_record = github_pr._record_pr
    failed = {"value": False}

    def fail_once(conn, base, action, *args, strict=False, **kwargs):
        if action == "github-pr-merge" and strict and not failed["value"]:
            failed["value"] = True
            raise sqlite3.OperationalError("simulated local write failure")
        return original_record(conn, base, action, *args, strict=strict, **kwargs)

    monkeypatch.setattr(github_pr, "_record_pr", fail_once)
    body = github_pr.PullMergeRequest(
        repo=str(repo), confirm=True, sync=False, method="squash",
    )
    with client.app.state.connect() as conn:
        with pytest.raises(sqlite3.OperationalError, match="simulated"):
            github_pr.merge_pull(conn, 56, body)
        recovered = github_pr.merge_pull(conn, 56, body)
        rows = conn.execute(
            "SELECT action FROM git_operation_log WHERE action='github-pr-merge'"
        ).fetchall()
    put_calls = [
        call for call in mock.calls
        if call["method"] == "PUT" and call["path"].endswith("/pulls/56/merge")
    ]
    assert recovered["merged"] is True
    assert recovered["recovered"] is True
    assert len(put_calls) == 1
    assert len(rows) == 1
