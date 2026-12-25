from __future__ import annotations

import io
import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

import attachments
import kanban
import requirement_attachments


def png_bytes(width: int = 40, height: int = 24, image_format: str = "PNG") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color=(65, 118, 230)).save(buffer, format=image_format)
    return buffer.getvalue()


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    database = tmp_path / "kanban-attachments.sqlite3"
    attachment_dir = tmp_path / "requirement-attachments"

    @contextmanager
    def connect():
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    def base_dir() -> Path:
        attachment_dir.mkdir(parents=True, exist_ok=True)
        return attachment_dir.resolve()

    monkeypatch.setattr(requirement_attachments, "_get_base_dir", base_dir)
    with connect() as conn:
        kanban.init(conn)

    app = FastAPI()
    kanban.register(app, connect)
    with TestClient(app) as client:
        yield {
            "client": client,
            "connect": connect,
            "attachment_dir": attachment_dir,
        }


def create_card(client: TestClient, title: str = "带图需求") -> dict:
    response = client.post("/api/kanban", json={"title": title})
    assert response.status_code == 201, response.text
    return response.json()


def create_card_with_attachments(
    client: TestClient,
    files: list[tuple[str, bytes, str]],
    payload: dict | None = None,
):
    data = {"payload": json.dumps(payload or {"title": "带附件需求"}, ensure_ascii=False)}
    return client.post(
        "/api/kanban/create-with-attachments",
        data=data,
        files=[("files", (filename, content, mime)) for filename, content, mime in files],
    )


def test_requirement_image_upload_list_view_download_and_delete(env):
    client = env["client"]
    card = create_card(client)
    assert card["attachments"] == []

    image = png_bytes()
    uploaded = client.post(
        f"/api/kanban/{card['id']}/attachments",
        files={"files": ("界面草图.png", image, "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    item = uploaded.json()["attachment"]
    assert item["filename"] == "界面草图.png"
    assert item["kind"] == "image"
    assert item["is_image"] is True
    assert item["summary"]["width"] == 40
    assert item["summary"]["height"] == 24
    assert item["summary"]["format"] == "PNG"
    assert "storage_path" not in item
    assert item["url"] == f"/api/kanban/{card['id']}/attachments/{item['id']}/content"

    cards = client.get("/api/kanban").json()
    assert [entry["id"] for entry in cards[0]["attachments"]] == [item["id"]]

    listing = client.get(f"/api/kanban/{card['id']}/attachments")
    assert listing.status_code == 200
    assert listing.json()["count"] == 1
    assert listing.json()["max_attachments"] == requirement_attachments.MAX_ATTACHMENTS_PER_REQUIREMENT
    assert listing.json()["max_file_size"] == attachments.MAX_FILE_SIZE_BYTES

    content = client.get(item["url"])
    assert content.status_code == 200
    assert content.content == image
    assert content.headers["content-type"] == "image/png"
    assert content.headers["x-content-type-options"] == "nosniff"
    assert content.headers["content-disposition"].startswith("inline")
    assert "max-age=300" in content.headers["cache-control"]

    download = client.get(item["url"] + "?download=1")
    assert download.status_code == 200
    assert download.headers["content-disposition"].startswith("attachment")

    text = client.post(
        f"/api/kanban/{card['id']}/attachments",
        files={"file": ("说明.txt", "验收步骤\n".encode(), "text/plain")},
    )
    assert text.status_code == 201, text.text
    text_item = text.json()["attachment"]
    text_content = client.get(text_item["url"])
    assert text_content.status_code == 200
    assert text_content.headers["content-disposition"].startswith("attachment")

    with env["connect"]() as conn:
        stored = conn.execute(
            "SELECT storage_path FROM requirement_attachment WHERE id=?",
            (item["id"],),
        ).fetchone()["storage_path"]
    assert Path(stored).is_file()

    deleted = client.delete(f"/api/kanban/{card['id']}/attachments/{item['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "id": item["id"]}
    assert not Path(stored).exists()
    assert client.get(item["url"]).status_code == 404
    assert client.get(f"/api/kanban/{card['id']}/attachments").json()["count"] == 1


def test_requirement_attachments_are_scoped_to_their_card(env):
    client = env["client"]
    first = create_card(client, "需求一")
    second = create_card(client, "需求二")
    uploaded = client.post(
        f"/api/kanban/{first['id']}/attachments",
        files={"files": ("a.png", png_bytes(), "image/png")},
    ).json()["attachment"]

    assert client.get(
        f"/api/kanban/{second['id']}/attachments/{uploaded['id']}/content"
    ).status_code == 404
    assert client.delete(
        f"/api/kanban/{second['id']}/attachments/{uploaded['id']}"
    ).status_code == 404
    assert client.get(f"/api/kanban/{second['id']}/attachments").json()["attachments"] == []


@pytest.mark.parametrize(
    ("filename", "content", "message"),
    [
        ("fake.png", b"not an image", "图片文件无效"),
        ("mismatch.png", png_bytes(image_format="JPEG"), "扩展名不匹配"),
        ("bad.exe", b"MZ", "不支持的文件类型"),
        ("legacy.doc", b"fake", "旧版 Office"),
        ("empty.txt", b"", "内容为空"),
    ],
)
def test_requirement_attachment_validation(env, filename, content, message):
    client = env["client"]
    card = create_card(client)
    response = client.post(
        f"/api/kanban/{card['id']}/attachments",
        files={"files": (filename, content, "application/octet-stream")},
    )
    assert response.status_code == 400, response.text
    assert message in response.json()["detail"]
    assert client.get(f"/api/kanban/{card['id']}/attachments").json()["count"] == 0


def test_requirement_attachment_rejects_size_batch_and_count_overflows(env, monkeypatch):
    client = env["client"]
    card = create_card(client)

    monkeypatch.setattr(attachments, "MAX_FILE_SIZE_BYTES", 64)
    oversized = client.post(
        f"/api/kanban/{card['id']}/attachments",
        files={"files": ("large.txt", b"x" * 65, "text/plain")},
    )
    assert oversized.status_code == 413, oversized.text
    monkeypatch.setattr(attachments, "MAX_FILE_SIZE_BYTES", 20 * 1024 * 1024)

    monkeypatch.setattr(requirement_attachments, "MAX_ATTACHMENTS_PER_REQUIREMENT", 2)
    too_many = client.post(
        f"/api/kanban/{card['id']}/attachments",
        files=[
            ("files", ("a.txt", b"one", "text/plain")),
            ("files", ("b.txt", b"two", "text/plain")),
            ("files", ("c.txt", b"three", "text/plain")),
        ],
    )
    assert too_many.status_code == 400, too_many.text
    assert client.get(f"/api/kanban/{card['id']}/attachments").json()["count"] == 0


def test_requirement_attachment_batch_is_atomic_when_one_file_is_invalid(env):
    client = env["client"]
    card = create_card(client)
    response = client.post(
        f"/api/kanban/{card['id']}/attachments",
        files=[
            ("files", ("valid.png", png_bytes(), "image/png")),
            ("files", ("invalid.exe", b"MZ", "application/octet-stream")),
        ],
    )
    assert response.status_code == 400, response.text
    assert client.get(f"/api/kanban/{card['id']}/attachments").json()["count"] == 0
    assert list(env["attachment_dir"].rglob("*")) == []


def test_requirement_attachment_list_preserves_batch_upload_order(env):
    client = env["client"]
    card = create_card(client)
    response = client.post(
        f"/api/kanban/{card['id']}/attachments",
        files=[
            ("files", ("first.txt", b"first", "text/plain")),
            ("files", ("second.txt", b"second", "text/plain")),
            ("files", ("third.txt", b"third", "text/plain")),
        ],
    )
    assert response.status_code == 201, response.text
    assert [item["filename"] for item in response.json()["attachments"]] == [
        "first.txt",
        "second.txt",
        "third.txt",
    ]
    listed = client.get(f"/api/kanban/{card['id']}/attachments").json()["attachments"]
    assert [item["filename"] for item in listed] == ["first.txt", "second.txt", "third.txt"]


def test_requirement_attachment_filename_is_sanitized(env):
    client = env["client"]
    card = create_card(client)
    response = client.post(
        f"/api/kanban/{card['id']}/attachments",
        files={"files": ("../../escape.png", png_bytes(), "image/png")},
    )
    assert response.status_code == 201, response.text
    item = response.json()["attachment"]
    assert item["filename"] == "escape.png"
    with env["connect"]() as conn:
        stored = Path(
            conn.execute(
                "SELECT storage_path FROM requirement_attachment WHERE id=?",
                (item["id"],),
            ).fetchone()["storage_path"]
        ).resolve()
    assert stored.is_relative_to(env["attachment_dir"].resolve())


def test_requirement_attachments_survive_soft_delete_restore_and_reinitialize(env):
    client = env["client"]
    card = create_card(client)
    item = client.post(
        f"/api/kanban/{card['id']}/attachments",
        files={"files": ("keep.png", png_bytes(), "image/png")},
    ).json()["attachment"]

    assert client.delete(f"/api/kanban/{card['id']}").status_code == 204
    assert client.post(
        f"/api/kanban/{card['id']}/attachments",
        files={"files": ("blocked.txt", b"x", "text/plain")},
    ).status_code == 404

    restored = client.post(f"/api/kanban/{card['id']}/restore")
    assert restored.status_code == 200
    assert [entry["id"] for entry in restored.json()["attachments"]] == [item["id"]]
    assert client.get(item["url"]).status_code == 200

    with env["connect"]() as conn:
        kanban.init(conn)
        listed = requirement_attachments.list_for_requirement(conn, card["id"])
    assert [entry["id"] for entry in listed] == [item["id"]]


def test_complete_claim_response_keeps_attachments(env):
    client = env["client"]
    card = create_card(client)
    item = client.post(
        f"/api/kanban/{card['id']}/attachments",
        files={"files": ("claim.png", png_bytes(), "image/png")},
    ).json()["attachment"]

    claimed = kanban.complete_claim(
        env["connect"],
        card["id"],
        repo="D:/repo",
        branch="feat/claim-attachments",
        worktree="D:/worktrees/claim-attachments",
    )
    assert claimed["status"] == "doing"
    assert [entry["id"] for entry in claimed["attachments"]] == [item["id"]]


def test_clear_trash_removes_attachments_only_for_selected_board(env):
    client = env["client"]
    board_a, board_b = "D:/boards/a", "D:/boards/b"
    target = client.post(
        "/api/kanban",
        json={"title": "清空附件", "project_repo": board_a},
    ).json()
    other = client.post(
        "/api/kanban",
        json={"title": "保留附件", "project_repo": board_b},
    ).json()
    target_item = client.post(
        f"/api/kanban/{target['id']}/attachments",
        files={"files": ("clear.png", png_bytes(), "image/png")},
    ).json()["attachment"]
    other_item = client.post(
        f"/api/kanban/{other['id']}/attachments",
        files={"files": ("keep.png", png_bytes(), "image/png")},
    ).json()["attachment"]
    with env["connect"]() as conn:
        paths = {
            row["id"]: Path(row["storage_path"])
            for row in conn.execute(
                "SELECT id,storage_path FROM requirement_attachment WHERE id IN (?,?)",
                (target_item["id"], other_item["id"]),
            ).fetchall()
        }

    assert client.delete(f"/api/kanban/{target['id']}").status_code == 204
    assert client.delete(f"/api/kanban/{other['id']}").status_code == 204
    cleared = client.delete("/api/kanban/trash", params={"repo": board_a})
    assert cleared.status_code == 200
    assert cleared.json() == {"cleared": 1}

    assert not paths[target_item["id"]].exists()
    assert paths[other_item["id"]].is_file()
    assert client.get(target_item["url"]).status_code == 404
    assert client.get(other_item["url"]).status_code == 200
    with env["connect"]() as conn:
        assert requirement_attachments.get_record(
            conn, target["id"], target_item["id"]
        ) is None
        assert requirement_attachments.get_record(
            conn, other["id"], other_item["id"]
        ) is not None
    assert client.post(f"/api/kanban/{target['id']}/restore").status_code == 404


def test_create_card_with_attachments_saves_card_and_attachments_together(env):
    client = env["client"]
    image = png_bytes()
    payload = {
        "title": "新建时上传附件",
        "detail": "保存需求时一并上传",
        "status": "doing",
        "priority": "high",
        "assignee": "Codex",
        "tags": ["附件", "看板"],
        "project_repo": "D:/boards/create-with-attachments",
    }
    response = create_card_with_attachments(
        client,
        [
            ("界面草图.png", image, "image/png"),
            ("验收说明.txt", "保存时上传".encode(), "text/plain"),
        ],
        payload,
    )
    assert response.status_code == 201, response.text
    card = response.json()
    assert card["title"] == "新建时上传附件"
    assert card["detail"] == "保存需求时一并上传"
    assert card["status"] == "doing"
    assert card["priority"] == "high"
    assert card["assignee"] == "Codex"
    assert card["tags"] == ["附件", "看板"]
    assert card["project_repo"] == "D:/boards/create-with-attachments"
    assert [item["filename"] for item in card["attachments"]] == ["界面草图.png", "验收说明.txt"]
    image_item, text_item = card["attachments"]
    assert image_item["kind"] == "image"
    assert image_item["summary"]["width"] == 40
    assert image_item["summary"]["height"] == 24
    assert "storage_path" not in image_item
    assert client.get(image_item["url"]).content == image
    assert client.get(text_item["url"]).content == "保存时上传".encode()

    listing = client.get("/api/kanban").json()
    assert [item["id"] for item in listing] == [card["id"]]
    assert [item["id"] for item in listing[0]["attachments"]] == [
        image_item["id"],
        text_item["id"],
    ]
    assert client.get(f"/api/kanban/{card['id']}/attachments").json()["count"] == 2


@pytest.mark.parametrize(
    ("filename", "content", "message"),
    [
        ("bad.exe", b"MZ", "不支持的文件类型"),
        ("legacy.doc", b"fake", "旧版 Office"),
        ("empty.txt", b"", "内容为空"),
        ("fake.png", b"not an image", "图片文件无效"),
        ("mismatch.png", png_bytes(image_format="JPEG"), "扩展名不匹配"),
    ],
)
def test_create_card_with_attachments_rejects_invalid_file_without_creating_card(
    env,
    filename,
    content,
    message,
):
    client = env["client"]
    response = create_card_with_attachments(
        client,
        [
            ("valid.txt", b"valid", "text/plain"),
            (filename, content, "application/octet-stream"),
        ],
        {"title": "不应创建"},
    )
    assert response.status_code == 400, response.text
    assert message in response.json()["detail"]
    assert client.get("/api/kanban").json() == []
    assert list(env["attachment_dir"].rglob("*")) == []
    with env["connect"]() as conn:
        assert conn.execute("SELECT COUNT(*) FROM requirement").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM requirement_attachment").fetchone()[0] == 0


def test_create_card_with_attachments_enforces_size_batch_and_count_limits(env, monkeypatch):
    client = env["client"]

    monkeypatch.setattr(attachments, "MAX_FILE_SIZE_BYTES", 64)
    oversized = create_card_with_attachments(
        client,
        [("large.txt", b"x" * 65, "text/plain")],
        {"title": "单文件超限"},
    )
    assert oversized.status_code == 413, oversized.text
    assert client.get("/api/kanban").json() == []
    monkeypatch.setattr(attachments, "MAX_FILE_SIZE_BYTES", 20 * 1024 * 1024)

    monkeypatch.setattr(requirement_attachments, "MAX_UPLOAD_BATCH_BYTES", 20)
    batched = create_card_with_attachments(
        client,
        [
            ("a.txt", b"x" * 15, "text/plain"),
            ("b.txt", b"y" * 6, "text/plain"),
        ],
        {"title": "批次超限"},
    )
    assert batched.status_code == 413, batched.text
    assert "单次上传总量" in batched.json()["detail"]
    monkeypatch.setattr(requirement_attachments, "MAX_UPLOAD_BATCH_BYTES", 80 * 1024 * 1024)

    monkeypatch.setattr(requirement_attachments, "MAX_ATTACHMENTS_PER_REQUIREMENT", 2)
    too_many = create_card_with_attachments(
        client,
        [
            ("a.txt", b"one", "text/plain"),
            ("b.txt", b"two", "text/plain"),
            ("c.txt", b"three", "text/plain"),
        ],
        {"title": "数量超限"},
    )
    assert too_many.status_code == 400, too_many.text
    assert "最多保留 2 个附件" in too_many.json()["detail"]
    assert client.get("/api/kanban").json() == []
    assert list(env["attachment_dir"].rglob("*")) == []


def test_create_card_with_attachments_rejects_invalid_payload(env):
    client = env["client"]
    response = client.post(
        "/api/kanban/create-with-attachments",
        data={"payload": json.dumps({"title": ""})},
        files=[("files", ("ok.txt", b"ok", "text/plain"))],
    )
    assert response.status_code == 422, response.text
    assert client.get("/api/kanban").json() == []
    assert list(env["attachment_dir"].rglob("*")) == []


def test_create_card_with_attachments_validates_files_before_creating_card(env, monkeypatch):
    client = env["client"]
    called = {"create": False}

    def unexpected_create(conn, body):
        called["create"] = True
        raise AssertionError("附件校验失败时不应创建需求。")

    monkeypatch.setattr(kanban, "_create_card_record", unexpected_create)
    response = create_card_with_attachments(
        client,
        [("bad.exe", b"MZ", "application/octet-stream")],
        {"title": "不应创建"},
    )
    assert response.status_code == 400, response.text
    assert called["create"] is False


def test_create_card_with_attachments_rolls_back_card_and_files_when_storage_fails(
    env,
    monkeypatch,
):
    client = env["client"]
    original = requirement_attachments._persist
    calls = {"count": 0}

    def flaky_persist(conn, requirement_id, validated, content):
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("模拟写入失败")
        return original(conn, requirement_id, validated, content)

    monkeypatch.setattr(requirement_attachments, "_persist", flaky_persist)
    with pytest.raises(OSError, match="模拟写入失败"):
        create_card_with_attachments(
            client,
            [
                ("first.txt", b"first", "text/plain"),
                ("second.txt", b"second", "text/plain"),
            ],
            {"title": "失败回滚"},
        )
    assert client.get("/api/kanban").json() == []
    assert not [path for path in env["attachment_dir"].rglob("*") if path.is_file()]
    with env["connect"]() as conn:
        assert conn.execute("SELECT COUNT(*) FROM requirement").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM requirement_attachment").fetchone()[0] == 0


def test_existing_attachment_upload_and_delete_still_work_after_creation(env):
    client = env["client"]
    created = create_card_with_attachments(
        client,
        [("first.txt", b"first", "text/plain")],
        {"title": "继续上传"},
    ).json()
    assert len(created["attachments"]) == 1

    uploaded = client.post(
        f"/api/kanban/{created['id']}/attachments",
        files={"files": ("second.txt", b"second", "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text
    assert client.get(f"/api/kanban/{created['id']}/attachments").json()["count"] == 2

    deleted = client.delete(
        f"/api/kanban/{created['id']}/attachments/{created['attachments'][0]['id']}"
    )
    assert deleted.status_code == 200
    remaining = client.get(f"/api/kanban/{created['id']}/attachments").json()["attachments"]
    assert [item["filename"] for item in remaining] == ["second.txt"]
