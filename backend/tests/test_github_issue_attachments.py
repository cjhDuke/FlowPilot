from __future__ import annotations

import io
import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

import github_issue_attachments
import github_issues
import github_pr
import kanban
import requirement_attachments


def png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (40, 24), color=(65, 118, 230)).save(buffer, format="PNG")
    return buffer.getvalue()


def connected_db() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    kanban.init(connection)
    github_pr.init(connection)
    connection.execute(
        "INSERT INTO github_connection(id,login,name,avatar_url,ciphertext,updated) "
        "VALUES(1,'octocat','','',?,'2026-12-17T00:00:00Z')",
        (b"token",),
    )
    return connection


def github_raw(number: int = 7, body: str = "需求说明") -> dict:
    return {
        "number": number,
        "title": "同步需求附件",
        "body": body,
        "state": "open",
        "labels": [{"name": "priority:medium"}],
        "assignees": [],
        "html_url": f"https://github.com/acme/demo/issues/{number}",
        "created_at": "2026-12-17T08:00:00Z",
        "updated_at": "2026-12-17T09:00:00Z",
    }


def insert_github_card(
    conn: sqlite3.Connection,
    *,
    body: str = "需求说明",
    number: int = 7,
) -> dict:
    card = github_issues.normalize_issue(github_raw(number, body), "acme/demo")
    kanban._insert_github_card(conn, card, "D:/repo")
    conn.commit()
    return card


class FakeGitHub:
    def __init__(self):
        self.release = None
        self.assets = {}
        self.contents = {}
        self.issue_body = "需求说明"
        self.calls = []
        self.inline_images = {}
        self.patch_failures = 0

    def asset(self, name: str, content: bytes, content_type: str) -> dict:
        asset_id = 700 + len(self.assets)
        asset = {
            "id": asset_id,
            "name": name,
            "content_type": content_type,
            "size": len(content),
            "browser_download_url": (
                "https://github.com/acme/demo/releases/download/"
                f"{github_issue_attachments.RELEASE_TAG}/{quote(name, safe='')}"
            ),
        }
        self.assets[name] = asset
        self.contents[name] = content
        return asset

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.method
        path = request.url.path
        self.calls.append((method, request.url.host, path))
        if method == "GET" and path == (
            f"/repos/acme/demo/releases/tags/{github_issue_attachments.RELEASE_TAG}"
        ):
            if self.release is None:
                return httpx.Response(404, json={"message": "Not Found"}, request=request)
            return httpx.Response(200, json=self.release, request=request)
        if method == "POST" and path == "/repos/acme/demo/releases":
            if self.release is not None:
                return httpx.Response(422, json={"message": "already_exists"}, request=request)
            self.release = {
                "id": 501,
                "tag_name": github_issue_attachments.RELEASE_TAG,
                "name": github_issue_attachments.RELEASE_NAME,
            }
            return httpx.Response(201, json=self.release, request=request)
        if (
            method == "POST"
            and request.url.host == "uploads.github.com"
            and path == "/repos/acme/demo/releases/501/assets"
        ):
            if self.release is None:
                return httpx.Response(404, json={"message": "Not Found"}, request=request)
            name = request.url.params["name"]
            if name in self.assets:
                return httpx.Response(422, json={"message": "already_exists"}, request=request)
            content_type = request.headers.get("content-type", "application/octet-stream")
            return httpx.Response(
                201,
                json=self.asset(name, request.content, content_type),
                request=request,
            )
        if method == "GET" and path == "/repos/acme/demo/releases/501/assets":
            if self.release is None:
                return httpx.Response(404, json={"message": "Not Found"}, request=request)
            return httpx.Response(200, json=list(self.assets.values()), request=request)
        if method == "GET" and path.startswith("/repos/acme/demo/releases/assets/"):
            asset_id = int(path.rsplit("/", 1)[-1])
            for name, asset in self.assets.items():
                if asset["id"] == asset_id:
                    return httpx.Response(
                        200,
                        content=self.contents[name],
                        headers={"content-type": asset["content_type"]},
                        request=request,
                    )
            return httpx.Response(404, json={"message": "Not Found"}, request=request)
        if method == "DELETE" and path.startswith("/repos/acme/demo/releases/assets/"):
            asset_id = int(path.rsplit("/", 1)[-1])
            for name, asset in list(self.assets.items()):
                if asset["id"] == asset_id:
                    self.assets.pop(name)
                    self.contents.pop(name, None)
                    return httpx.Response(204, request=request)
            return httpx.Response(404, json={"message": "Not Found"}, request=request)
        if method == "GET" and path == "/repos/acme/demo/issues/7":
            return httpx.Response(
                200,
                json={**github_raw(7, self.issue_body)},
                request=request,
            )
        if method == "PATCH" and path == "/repos/acme/demo/issues/7":
            if self.patch_failures > 0:
                self.patch_failures -= 1
                return httpx.Response(
                    500,
                    json={"message": "patch failed"},
                    request=request,
                )
            payload = json.loads(request.content.decode("utf-8"))
            self.issue_body = payload.get("body", self.issue_body)
            return httpx.Response(
                200,
                json={**github_raw(7, self.issue_body), **payload},
                request=request,
            )
        if method == "GET" and path == "/repos/acme/demo/labels":
            return httpx.Response(200, json=[], request=request)
        if method == "POST" and path == "/repos/acme/demo/labels":
            payload = json.loads(request.content.decode("utf-8"))
            return httpx.Response(201, json={"name": payload["name"]}, request=request)
        if method == "GET" and path in self.inline_images:
            content, content_type = self.inline_images[path]
            return httpx.Response(
                200,
                content=content,
                headers={"content-type": content_type},
                request=request,
            )
        return httpx.Response(404, json={"message": "Not Found"}, request=request)

    def install(self, monkeypatch) -> None:
        monkeypatch.setattr(github_pr, "_read_connection", lambda conn: "token")
        monkeypatch.setattr(
            github_pr,
            "_make_client",
            lambda token=None: httpx.Client(
                base_url=github_pr.API_ROOT,
                transport=httpx.MockTransport(self.handler),
                trust_env=False,
            ),
        )


def test_issue_attachment_block_roundtrip_and_inline_image_refs():
    detail = "## 说明\n\n手工内容"
    items = [
        {
            "filename": "截图 (1).png",
            "safe_name": "截图 (1).png",
            "kind": "image",
            "remote_kind": "release-asset",
            "remote_name": "fp-7-id-截图 (1).png",
            "remote_url": github_issue_attachments._release_url(
                "acme/demo", "fp-7-id-截图 (1).png",
            ),
        },
        {
            "filename": "验收规范.pdf",
            "safe_name": "验收规范.pdf",
            "kind": "file",
            "remote_kind": "release-asset",
            "remote_name": "fp-7-id-验收规范.pdf",
            "remote_url": github_issue_attachments._release_url(
                "acme/demo", "fp-7-id-验收规范.pdf",
            ),
        },
    ]

    body = github_issue_attachments.render_issue_body(
        detail,
        items,
        repo="acme/demo",
    )
    assert github_issue_attachments.BLOCK_START in body
    assert github_issue_attachments.BLOCK_END in body
    assert "![截图 (1).png]" in body
    assert "- [验收规范.pdf]" in body
    assert github_issue_attachments.strip_managed_block(body) == detail

    refs = github_issue_attachments.extract_attachment_refs(body, "acme/demo")
    assert [(ref["source"], ref["filename"], ref["kind"]) for ref in refs] == [
        ("managed", "截图 (1).png", "image"),
        ("managed", "验收规范.pdf", "file"),
    ]
    assert refs[0]["remote_name"] == "fp-7-id-截图 (1).png"

    inline_body = (
        f"{body}\n\n![网页截图](https://github.com/user-attachments/assets/demo-image)"
    )
    refs = github_issue_attachments.extract_attachment_refs(inline_body, "acme/demo")
    assert refs[-1]["source"] == "inline"
    assert refs[-1]["filename"] == "网页截图"
    assert refs[-1]["url"] == "https://github.com/user-attachments/assets/demo-image"

    legacy_body = (
        "![旧版截图](https://user-images.githubusercontent.com/123/old.png)"
    )
    legacy_refs = github_issue_attachments.extract_attachment_refs(
        legacy_body,
        "acme/demo",
    )
    assert legacy_refs[0]["source"] == "inline"
    assert legacy_refs[0]["filename"] == "旧版截图"

    github_issue_attachments._validate_download_host(
        "https://release-assets.githubusercontent.com/github-production-release-asset/1"
    )
    github_issue_attachments._validate_download_host(
        "https://github-production-release-asset-2e65be.s3.amazonaws.com/1"
    )
    for invalid in (
        "http://github.com/user-attachments/assets/x",
        "https://github.com.evil.example/x",
        "https://github.com:8443/user-attachments/assets/x",
    ):
        with pytest.raises(github_pr.GitHubError):
            github_issue_attachments._validate_download_host(invalid)


def test_upload_sync_preserves_issue_update_context_and_delete(monkeypatch):
    connection = connected_db()
    card = insert_github_card(connection)
    card.pop("attachment_refs", None)
    image = png_bytes()
    markdown = "# 验收步骤\n\n打开页面并点击保存。".encode("utf-8")
    saved = requirement_attachments.save_many_records(
        connection,
        card["id"],
        [("界面.png", image), ("验收.md", markdown)],
    )
    connection.commit()
    state = FakeGitHub()
    state.issue_body = "协作者刚更新的说明"
    state.install(monkeypatch)

    summary = github_issue_attachments.sync_issue_attachments(
        connection,
        "D:/repo",
        card,
        upload_pending=True,
    )

    assert summary["uploaded"] == 2
    assert summary["failed"] == 0
    assert "协作者刚更新的说明" in state.issue_body
    assert "![界面.png]" in state.issue_body
    assert "- [验收.md]" in state.issue_body
    records = requirement_attachments.list_records_for_requirement(
        connection, card["id"],
    )
    assert {record["remote_kind"] for record in records} == {"release-asset"}
    assert all(record["sync_status"] == "synced" for record in records)
    assert all(record["remote_url"] for record in records)
    assert all(record["remote_name"].isascii() for record in records)
    assert all(name.isascii() for name in state.assets)
    assert {
        record["filename"] for record in records
    } == {"界面.png", "验收.md"}

    # Existing main-agent injection reads the same local records and files.
    prompt_items = requirement_attachments.prompt_items_for_requirement(
        connection, card["id"],
    )
    assert [item["filename"] for item in prompt_items] == ["界面.png", "验收.md"]
    assert "验收步骤" in prompt_items[1]["preview_text"]
    assert len(requirement_attachments.image_paths_for_requirement(
        connection, card["id"],
    )) == 1

    # Updating title/status must keep the managed attachment section.
    updated = github_issues.update_issue(
        connection,
        "D:/repo",
        {
            **card,
            "title": "更新后的标题",
            "detail": "更新后的说明",
            "status": "doing",
            "priority": "high",
            "assignee": "octocat",
            "tags": [],
        },
        remote="upstream",
    )
    assert updated["detail"] == "更新后的说明"
    assert "更新后的说明" in state.issue_body
    assert "![界面.png]" in state.issue_body
    assert "- [验收.md]" in state.issue_body

    image_record = next(
        record for record in records if record["filename"] == "界面.png"
    )
    calls_before_delete = len(state.calls)
    github_issue_attachments.delete_remote_attachment(
        connection,
        "D:/repo",
        card,
        image_record,
    )
    delete_calls = state.calls[calls_before_delete:]
    patch_index = next(
        index for index, call in enumerate(delete_calls) if call[0] == "PATCH"
    )
    delete_index = next(
        index for index, call in enumerate(delete_calls) if call[0] == "DELETE"
    )
    assert patch_index < delete_index
    assert "![界面.png]" not in state.issue_body
    assert "- [验收.md]" in state.issue_body
    assert len(state.assets) == 1
    assert len(saved) == 2


def test_patch_failure_retries_on_next_upload_sync(monkeypatch):
    connection = connected_db()
    card = insert_github_card(connection)
    requirement_attachments.save_many_records(
        connection,
        card["id"],
        [("界面.png", png_bytes())],
    )
    connection.commit()
    state = FakeGitHub()
    state.patch_failures = 1
    state.install(monkeypatch)

    first = github_issue_attachments.sync_issue_attachments(
        connection,
        "D:/repo",
        card,
        upload_pending=True,
        known_refs=[],
    )
    assert first["uploaded"] == 1
    assert first["failed"] == 1
    assert github_issue_attachments.BLOCK_START not in state.issue_body
    record = requirement_attachments.list_records_for_requirement(
        connection, card["id"],
    )[0]
    assert record["remote_url"]
    assert record["sync_status"] == "error"

    latest = github_issues.normalize_issue(
        github_raw(7, state.issue_body),
        "acme/demo",
    )
    second = github_issue_attachments.sync_issue_attachments(
        connection,
        "D:/repo",
        latest,
        upload_pending=True,
    )
    assert second["failed"] == 0
    record = requirement_attachments.list_records_for_requirement(
        connection, card["id"],
    )[0]
    assert record["sync_status"] == "synced"
    assert "![界面.png]" in state.issue_body
    assert len(state.assets) == 1


def test_delete_remote_attachment_keeps_asset_when_issue_patch_fails(monkeypatch):
    connection = connected_db()
    card = insert_github_card(connection)
    requirement_attachments.save_many_records(
        connection,
        card["id"],
        [("界面.png", png_bytes())],
    )
    connection.commit()
    state = FakeGitHub()
    state.install(monkeypatch)
    github_issue_attachments.sync_issue_attachments(
        connection,
        "D:/repo",
        card,
        upload_pending=True,
        known_refs=[],
    )
    record = requirement_attachments.list_records_for_requirement(
        connection, card["id"],
    )[0]

    state.patch_failures = 1
    with pytest.raises(github_pr.GitHubError):
        github_issue_attachments.delete_remote_attachment(
            connection,
            "D:/repo",
            card,
            record,
        )
    assert len(state.assets) == 1
    assert "![界面.png]" in state.issue_body

    github_issue_attachments.delete_remote_attachment(
        connection,
        "D:/repo",
        card,
        record,
    )
    assert len(state.assets) == 0
    assert "![界面.png]" not in state.issue_body


def test_update_issue_preserves_remote_managed_attachments(monkeypatch):
    connection = connected_db()
    remote_name = "fp-7-existing.png"
    remote_item = {
        "filename": "协作者截图.png",
        "kind": "image",
        "remote_kind": "release-asset",
        "remote_name": remote_name,
        "remote_url": github_issue_attachments._release_url(
            "acme/demo",
            remote_name,
        ),
    }
    state = FakeGitHub()
    state.issue_body = github_issue_attachments.render_issue_body(
        "远端说明",
        [remote_item],
        repo="acme/demo",
    )
    state.install(monkeypatch)
    card = insert_github_card(connection, body=state.issue_body)

    updated = github_issues.update_issue(
        connection,
        "D:/repo",
        {
            **card,
            "detail": "本地更新说明",
            "status": "doing",
        },
        remote="upstream",
    )
    assert updated["detail"] == "本地更新说明"
    assert "本地更新说明" in state.issue_body
    assert "![协作者截图.png]" in state.issue_body
    assert remote_name in state.issue_body


def test_update_issue_metadata_only_preserves_remote_detail_and_inline_image(monkeypatch):
    connection = connected_db()
    state = FakeGitHub()
    state.issue_body = (
        "协作者更新的说明\n\n"
        "![协作者截图](https://github.com/user-attachments/assets/new-image)"
    )
    state.install(monkeypatch)
    card = insert_github_card(connection, body="旧说明")

    updated = github_issues.update_issue(
        connection,
        "D:/repo",
        {**card, "status": "doing"},
        remote="upstream",
        detail_changed=False,
    )
    assert updated["detail"].startswith("协作者更新的说明")
    assert "![协作者截图]" in state.issue_body
    assert "旧说明" not in state.issue_body


def test_pull_sync_downloads_remote_attachments_and_inline_images(monkeypatch):
    connection = connected_db()
    state = FakeGitHub()
    state.release = {
        "id": 501,
        "tag_name": github_issue_attachments.RELEASE_TAG,
        "name": github_issue_attachments.RELEASE_NAME,
    }
    image = png_bytes()
    text = b"# checklist\n\nstep one"
    image_name = "fp-7-reqatt_remote-界面.png"
    text_name = "fp-7-reqatt_remote-验收.md"
    state.asset(image_name, image, "image/png")
    state.asset(text_name, text, "text/markdown")
    block = github_issue_attachments.render_issue_body(
        "需求说明",
        [
            {
                "filename": "界面.png",
                "kind": "image",
                "remote_kind": "release-asset",
                "remote_name": image_name,
                "remote_url": github_issue_attachments._release_url(
                    "acme/demo", image_name,
                ),
            },
            {
                "filename": "验收.md",
                "kind": "file",
                "remote_kind": "release-asset",
                "remote_name": text_name,
                "remote_url": github_issue_attachments._release_url(
                    "acme/demo", text_name,
                ),
            },
        ],
        repo="acme/demo",
    )
    state.inline_images["/user-attachments/assets/demo-image"] = (
        image,
        "image/png",
    )
    remote_body = (
        f"{block}\n\n![网页截图](https://github.com/user-attachments/assets/demo-image)"
    )
    state.issue_body = remote_body
    state.install(monkeypatch)
    card = github_issues.normalize_issue(
        github_raw(7, remote_body),
        "acme/demo",
    )
    kanban._insert_github_card(connection, card, "D:/repo")
    connection.commit()

    assert card["detail"].startswith("需求说明")
    assert github_issue_attachments.BLOCK_START not in card["detail"]
    assert "![网页截图]" in card["detail"]
    assert len(card["attachment_refs"]) == 3
    summary = github_issue_attachments.sync_issue_attachments(
        connection,
        "D:/repo",
        card,
        upload_pending=False,
    )

    assert summary["downloaded"] == 3
    assert summary["failed"] == 0
    records = requirement_attachments.list_records_for_requirement(
        connection, card["id"],
    )
    by_name = {record["filename"]: record for record in records}
    public_by_name = {
        item["filename"]: item
        for item in requirement_attachments.list_for_requirement(
            connection, card["id"],
        )
    }
    assert set(by_name) == {"界面.png", "验收.md", "网页截图.png"}
    assert by_name["界面.png"]["remote_kind"] == "release-asset"
    assert by_name["验收.md"]["remote_kind"] == "release-asset"
    assert by_name["网页截图.png"]["source"] == "github-inline"
    assert public_by_name["网页截图.png"]["can_delete"] is False
    assert Path(
        requirement_attachments.content_path(by_name["验收.md"])
    ).read_bytes() == text
    assert len(requirement_attachments.image_paths_for_requirement(
        connection, card["id"],
    )) == 2

    with pytest.raises(github_issue_attachments.InlineAttachmentError):
        github_issue_attachments.delete_remote_attachment(
            connection,
            "D:/repo",
            card,
            by_name["网页截图.png"],
        )


def test_kanban_github_attachment_api_roundtrip(tmp_path: Path, monkeypatch):
    database = tmp_path / "kanban-github-attachments.sqlite3"

    @contextmanager
    def connect():
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    with connect() as conn:
        kanban.init(conn)
        github_pr.init(conn)
        conn.execute(
            "INSERT INTO github_connection(id,login,name,avatar_url,ciphertext,updated) "
            "VALUES(1,'octocat','','',?,'2026-12-17T00:00:00Z')",
            (b"token",),
        )
        kanban.save_board_settings(
            conn,
            "D:/boards/demo",
            source="github",
            github_remote="upstream",
        )

    state = FakeGitHub()
    state.install(monkeypatch)
    monkeypatch.setattr(
        github_issues,
        "review_permission",
        lambda *args, **kwargs: {
            "allowed": True,
            "login": "octocat",
            "permission": "write",
            "role_name": "write",
            "reason": "当前账号具备仓库写权限，可通过评审。",
        },
    )
    monkeypatch.setattr(
        github_issues,
        "create_issue",
        lambda conn, repo_path, card, remote="upstream": github_issues.normalize_issue(
            github_raw(7, card["detail"]),
            "acme/demo",
        ),
    )
    monkeypatch.setattr(
        github_issues,
        "record_approval",
        lambda conn, repo_path, card, remote="upstream": {"id": 1},
    )
    monkeypatch.setattr(
        github_issues,
        "update_issue",
        lambda conn, repo_path, card, remote="upstream", **kwargs: github_issues.normalize_issue(
            {
                **github_raw(7, card["detail"]),
                "labels": [{"name": "fp:approved"}, {"name": "priority:medium"}],
                "assignees": [],
            },
            "acme/demo",
        ),
    )

    app = FastAPI()
    kanban.register(app, connect)
    with TestClient(app) as client:
        created = client.post(
            "/api/kanban/create-with-attachments",
            data={"payload": json.dumps({
                "title": "带图需求",
                "project_repo": "D:/boards/demo",
            }, ensure_ascii=False)},
            files=[("files", ("界面.png", png_bytes(), "image/png"))],
        )
        assert created.status_code == 201, created.text
        card = created.json()
        assert card["source"] == "github"
        assert card["attachments"][0]["sync_status"] == "synced"
        assert card["attachments"][0]["remote_url"].startswith(
            "https://github.com/acme/demo/releases/download/"
        )
        assert "![界面.png]" in state.issue_body

        uploaded = client.post(
            f"/api/kanban/{card['id']}/attachments",
            files={"files": ("验收.md", b"# step\n\nok", "text/markdown")},
        )
        assert uploaded.status_code == 201, uploaded.text
        uploaded_item = uploaded.json()["attachment"]
        assert uploaded_item["sync_status"] == "synced"
        assert "- [验收.md]" in state.issue_body

        deleted = client.delete(
            f"/api/kanban/{card['id']}/attachments/{card['attachments'][0]['id']}"
        )
        assert deleted.status_code == 200, deleted.text
        assert "![界面.png]" not in state.issue_body
        assert "- [验收.md]" in state.issue_body
