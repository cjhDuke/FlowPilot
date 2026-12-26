"""Integration tests for main-agent attachment REST endpoints and Codex integration."""
from __future__ import annotations

import io
import json
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from PIL import Image

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import attachments  # noqa: E402
import codex_main_agent  # noqa: E402
import main_agents  # noqa: E402
import requirement_attachments  # noqa: E402


class _DummyScheduler:
    def __init__(self):
        self.items = []

    def enqueue(self, **kwargs):
        self.items.append(kwargs)
        return {"id": kwargs.get("request_id", "q1"), "status": "queued", "position": 1}

    def snapshot(self):
        return {"items": []}

    def queue_info(self, *_args, **_kwargs):
        return None


def _png_bytes(width: int = 32, height: int = 24) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color=(65, 118, 230))
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def env(tmp_path: Path):
    db_path = tmp_path / "wb.sqlite3"
    att_dir = tmp_path / "attachments"
    worktree_dir = tmp_path / "repo"
    worktree_dir.mkdir()
    worktree_dir_2 = tmp_path / "repo2"
    worktree_dir_2.mkdir()

    @contextmanager
    def connect():
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    with connect() as conn:
        main_agents.init_tables(conn)
        conn.execute(
            """
            INSERT INTO wb_main_agent(
                id, requirement_id, requirement_title, repo_root, worktree_path, branch, base_commit,
                executor_kind, executor_id, model, status, context_json, created, updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                "agent-1",
                "req-1",
                "测试需求",
                str(worktree_dir),
                str(worktree_dir),
                "feat/test",
                "deadbeef",
                "cli",
                "codex",
                "gpt-test",
                "idle",
                "{}",
                "2026-12-21T00:00:00+00:00",
                "2026-12-21T00:00:00+00:00",
            ),
        )
        conn.execute(
            """
            INSERT INTO wb_main_agent(
                id, requirement_id, requirement_title, repo_root, worktree_path, branch, base_commit,
                executor_kind, executor_id, model, status, context_json, created, updated
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                "agent-2",
                "req-2",
                "另一个需求",
                str(worktree_dir_2),
                str(worktree_dir_2),
                "feat/other",
                "deadbeef",
                "cli",
                "codex",
                "gpt-test",
                "idle",
                "{}",
                "2026-12-21T00:00:00+00:00",
                "2026-12-21T00:00:00+00:00",
            ),
        )
        conn.commit()

    app = FastAPI()
    router = APIRouter(prefix="/api/workbench")
    scheduler = _DummyScheduler()
    main_agents.register(router, connect, str(db_path), scheduler)
    app.include_router(router)

    with patch.object(attachments, "_get_base_dir", return_value=att_dir):
        with TestClient(app) as client:
            yield {
                "client": client,
                "connect": connect,
                "att_dir": att_dir,
                "worktree_dir": worktree_dir,
                "scheduler": scheduler,
            }


def test_attachment_upload_download_delete_lifecycle(env):
    client = env["client"]

    # Upload PNG image
    r_img = client.post(
        "/api/workbench/main-agents/agent-1/attachments",
        files={"file": ("diagram.png", _png_bytes(40, 20), "image/png")},
    )
    assert r_img.status_code == 201, r_img.text
    img_att = r_img.json()["attachment"]
    assert img_att["kind"] == "image"
    assert img_att["summary"]["width"] == 40
    assert img_att["summary"]["height"] == 20
    assert "internal_path" not in img_att
    assert "internal_extracted_path" not in img_att

    # Upload TXT document
    r_txt = client.post(
        "/api/workbench/main-agents/agent-1/attachments",
        files={"file": ("spec.txt", "hello world\n" * 500, "text/plain")},
    )
    assert r_txt.status_code == 201, r_txt.text
    txt_att = r_txt.json()["attachment"]
    assert txt_att["kind"] == "text"
    assert txt_att["parse_status"] == "parsed"

    # Draft listing
    r_list = client.get("/api/workbench/main-agents/agent-1/attachments")
    assert r_list.status_code == 200
    assert {item["id"] for item in r_list.json()["attachments"]} == {img_att["id"], txt_att["id"]}

    # Detail preview
    r_detail = client.get(f"/api/workbench/main-agents/agent-1/attachments/{txt_att['id']}")
    assert r_detail.status_code == 200
    assert "hello world" in r_detail.json()["attachment"]["preview_text"]

    # Content headers: image inline, doc attachment, both nosniff
    r_img_content = client.get(f"/api/workbench/main-agents/agent-1/attachments/{img_att['id']}/content")
    assert r_img_content.status_code == 200
    assert r_img_content.headers["x-content-type-options"] == "nosniff"
    assert r_img_content.headers["content-disposition"].startswith("inline")

    r_txt_content = client.get(f"/api/workbench/main-agents/agent-1/attachments/{txt_att['id']}/content")
    assert r_txt_content.status_code == 200
    assert r_txt_content.headers["x-content-type-options"] == "nosniff"
    assert r_txt_content.headers["content-disposition"].startswith("attachment")

    # Reject legacy Office & unsupported extensions
    r_doc = client.post(
        "/api/workbench/main-agents/agent-1/attachments",
        files={"file": ("old.doc", b"fake", "application/msword")},
    )
    assert r_doc.status_code == 400
    assert "旧版" in r_doc.json()["detail"]

    r_exe = client.post(
        "/api/workbench/main-agents/agent-1/attachments",
        files={"file": ("bad.exe", b"MZ", "application/octet-stream")},
    )
    assert r_exe.status_code == 400

    # Delete draft succeeds
    r_del = client.delete(f"/api/workbench/main-agents/agent-1/attachments/{img_att['id']}")
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] is True


def test_attachment_size_limit_413(env):
    client = env["client"]
    oversized = b"a" * (attachments.MAX_FILE_SIZE_BYTES + 1)
    res = client.post(
        "/api/workbench/main-agents/agent-1/attachments",
        files={"file": ("big.txt", oversized, "text/plain")},
    )
    assert res.status_code == 413


def test_send_message_with_attachments_only_and_bound_protection(env):
    client = env["client"]
    connect = env["connect"]

    r_txt = client.post(
        "/api/workbench/main-agents/agent-1/attachments",
        files={"file": ("notes.md", b"# Plan\nItem 1\nItem 2", "text/markdown")},
    )
    assert r_txt.status_code == 201
    att_id = r_txt.json()["attachment"]["id"]

    # Empty text & empty attachments rejected
    r_empty = client.post(
        "/api/workbench/main-agents/agent-1/messages",
        json={"content": "   ", "attachment_ids": []},
    )
    assert r_empty.status_code == 400

    with patch.object(main_agents, "_validate_bound_workspace"), patch.object(
        main_agents, "_reconcile_agent_workspace", side_effect=lambda _conn, row: dict(row)
    ), patch.object(
        main_agents, "_validate_selection", return_value=("cli", "codex", "gpt-test", "", "code", {})
    ):
        r_msg = client.post(
            "/api/workbench/main-agents/agent-1/messages",
            json={"content": "", "attachment_ids": [att_id]},
        )
    assert r_msg.status_code == 202, r_msg.text

    # Bound attachment cannot be deleted as draft
    r_del = client.delete(f"/api/workbench/main-agents/agent-1/attachments/{att_id}")
    assert r_del.status_code == 409

    # Persisted metadata.attachments has safe fields
    with connect() as conn:
        assert not main_agents._messages(conn, "agent-1")
        pending = main_agents.followups.pending_messages(conn, "agent-1")
        assert [row["id"] for row in pending] == [r_msg.json()["message_id"]]
        assert main_agents.followups.take_next(conn, "agent-1") == pending[0]["id"]
        msgs = main_agents._messages(conn, "agent-1")
    assert len(msgs) == 1
    meta_atts = msgs[0]["metadata"]["attachments"]
    assert len(meta_atts) == 1
    assert meta_atts[0]["id"] == att_id
    assert "internal_path" not in meta_atts[0]

    # Prompt injection includes attachment summary and read_attachment hint
    prompt_block = main_agents._codex_initial_input(msgs, msgs[0]["id"], "")
    assert "notes.md" in prompt_block
    assert "read_attachment" in prompt_block


def test_codex_turn_params_local_image_and_read_attachment_tool(env):
    img_path = env["att_dir"] / "sample.png"
    img_path.parent.mkdir(parents=True, exist_ok=True)
    img_path.write_bytes(_png_bytes(16, 16))

    params = codex_main_agent._turn_params(
        "thread-1",
        str(env["worktree_dir"]),
        "请看这张图",
        "code",
        "gpt-test",
        image_paths=[str(img_path)],
    )
    assert params["input"][0]["type"] == "text"
    assert params["input"][1] == {"type": "localImage", "path": str(img_path)}

    # Without images, keeps exact single text item
    params_text = codex_main_agent._turn_params(
        "thread-1",
        str(env["worktree_dir"]),
        "纯文本",
        "code",
        "gpt-test",
    )
    assert len(params_text["input"]) == 1

    # read_attachment tool pagination & cross-agent isolation
    client = env["client"]
    r_txt = client.post(
        "/api/workbench/main-agents/agent-1/attachments",
        files={"file": ("paged.txt", ("0123456789" * 100).encode("utf-8"), "text/plain")},
    )
    att_id = r_txt.json()["attachment"]["id"]

    res_ok = main_agents._execute_tool(
        env["connect"],
        {"id": "agent-1"},
        "msg-1",
        "read_attachment",
        json.dumps({"attachment_id": att_id, "offset": 10, "limit": 20}),
        {},
    )
    assert res_ok["ok"] is True
    assert res_ok["text"] == "01234567890123456789"
    assert res_ok["has_more"] is True

    res_cross = main_agents._execute_tool(
        env["connect"],
        {"id": "agent-2"},
        "msg-2",
        "read_attachment",
        json.dumps({"attachment_id": att_id, "offset": 0, "limit": 20}),
        {},
    )
    assert res_cross["ok"] is False


def test_requirement_attachments_are_part_of_packaged_requirement_context(env, monkeypatch):
    monkeypatch.setattr(requirement_attachments, "_get_base_dir", lambda: env["att_dir"])
    spec_text = "# 验收规范\n\n" + ("附件里的验收步骤。" * 400)
    with env["connect"]() as conn:
        saved = requirement_attachments.save_many(
            conn,
            "req-1",
            [
                ("验收规范.md", spec_text.encode("utf-8")),
                ("界面草图.png", _png_bytes(80, 48)),
            ],
        )
        other = requirement_attachments.save_many(
            conn,
            "req-2",
            [("其他需求.txt", b"REQ_TWO_ONLY")],
        )
        conn.commit()
        row = conn.execute("SELECT * FROM wb_main_agent WHERE id='agent-1'").fetchone()
        agent = main_agents._public_agent(row)
        agent["context_packet"] = {
            "requirement": {
                "id": "req-1",
                "title": "测试需求",
                "detail": "这是需求正文。",
                "priority": "high",
                "tags": ["附件"],
            },
            "workspace": {},
        }
        context = main_agents._context_text(agent, conn, delegation_enabled=False)
        requirement_image_paths = requirement_attachments.image_paths_for_requirement(conn, "req-1")

    requirement_start = context.index("## 已打包需求")
    detail_index = context.index("这是需求正文。")
    attachment_index = context.index("### 需求附件")
    workspace_index = context.index("## 绑定工作区")
    assert requirement_start < detail_index < attachment_index < workspace_index
    assert "验收规范.md" in context
    assert "附件里的验收步骤。" in context
    assert "界面草图.png" in context
    assert "80x48" in context
    assert "read_attachment" in context
    assert "REQ_TWO_ONLY" not in context
    assert "其他需求.txt" not in context
    assert len(requirement_image_paths) == 1
    assert Path(requirement_image_paths[0]).name == "界面草图.png"

    markdown_attachment = next(item for item in saved if item["filename"] == "验收规范.md")
    result = main_agents._execute_tool(
        env["connect"],
        {"id": "agent-1", "requirement_id": "req-1"},
        "msg-1",
        "read_attachment",
        json.dumps({"attachment_id": markdown_attachment["id"], "offset": 10, "limit": 12}),
        {},
    )
    assert result["ok"] is True
    assert result["text"] == spec_text[10:22]
    assert result["has_more"] is True

    denied = main_agents._execute_tool(
        env["connect"],
        {"id": "agent-2", "requirement_id": "req-2"},
        "msg-2",
        "read_attachment",
        json.dumps({"attachment_id": markdown_attachment["id"]}),
        {},
    )
    assert denied["ok"] is False
    assert other[0]["id"] != markdown_attachment["id"]


def test_workspace_image_endpoint_reads_valid_worktree_images(env):
    client = env["client"]
    screens = env["worktree_dir"] / "screens"
    screens.mkdir()
    png = _png_bytes(21, 13)
    (screens / "home.png").write_bytes(png)
    jpeg_buf = io.BytesIO()
    Image.new("RGB", (9, 7), color=(10, 20, 30)).save(jpeg_buf, format="JPEG")
    jpeg = jpeg_buf.getvalue()
    (screens / "photo.JPG").write_bytes(jpeg)

    response = client.get(
        "/api/workbench/main-agents/agent-1/workspace-images",
        params={"path": "screens/home.png"},
    )
    assert response.status_code == 200, response.text
    assert response.content == png
    assert response.headers["content-type"] == "image/png"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"].startswith("inline")
    assert response.headers["cache-control"] == "private, max-age=300"

    absolute = client.get(
        "/api/workbench/main-agents/agent-1/workspace-images",
        params={"path": str(screens / "home.png")},
    )
    assert absolute.status_code == 200, absolute.text
    assert absolute.content == png

    jpeg_response = client.get(
        "/api/workbench/main-agents/agent-1/workspace-images",
        params={"path": "screens/photo.JPG"},
    )
    assert jpeg_response.status_code == 200, jpeg_response.text
    assert jpeg_response.content == jpeg
    assert jpeg_response.headers["content-type"] == "image/jpeg"


def test_workspace_image_endpoint_rejects_escapes_and_invalid_files(env):
    client = env["client"]
    worktree = env["worktree_dir"]
    png = _png_bytes(6, 6)
    outside = worktree.parent / "outside.png"
    outside.write_bytes(png)
    other = worktree.parent / "repo2" / "other.png"
    other.write_bytes(png)
    (worktree / "notes.txt").write_text("not an image", encoding="utf-8")
    (worktree / "fake.png").write_bytes(b"not a png")
    (worktree / "folder.png").mkdir()

    for raw_path in ("../outside.png", str(outside), str(other)):
        response = client.get(
            "/api/workbench/main-agents/agent-1/workspace-images",
            params={"path": raw_path},
        )
        assert response.status_code == 403, (raw_path, response.text)

    for raw_path in ("", "   ", "fake.png\x00.png"):
        response = client.get(
            "/api/workbench/main-agents/agent-1/workspace-images",
            params={"path": raw_path},
        )
        assert response.status_code == 400, (raw_path, response.text)

    missing = client.get(
        "/api/workbench/main-agents/agent-1/workspace-images",
        params={"path": "missing.png"},
    )
    assert missing.status_code == 404

    folder = client.get(
        "/api/workbench/main-agents/agent-1/workspace-images",
        params={"path": "folder.png"},
    )
    assert folder.status_code == 404

    for raw_path in ("notes.txt", "fake.png"):
        response = client.get(
            "/api/workbench/main-agents/agent-1/workspace-images",
            params={"path": raw_path},
        )
        assert response.status_code == 415, (raw_path, response.text)

    unknown_agent = client.get(
        "/api/workbench/main-agents/missing-agent/workspace-images",
        params={"path": "fake.png"},
    )
    assert unknown_agent.status_code == 404
