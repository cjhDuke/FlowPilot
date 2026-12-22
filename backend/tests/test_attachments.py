"""Tests for backend attachments storage, parsing and validation."""
from __future__ import annotations

import sqlite3
from pathlib import Path
import pytest

from attachments import (
    init_attachment_schema,
    save_and_parse_attachment,
    get_attachment,
    list_draft_attachments,
    list_attachments_for_message,
    bind_attachments_to_message,
    delete_attachment,
    read_attachment_text,
    format_attachments_for_prompt,
    sanitize_filename,
    MAX_FILE_SIZE_BYTES,
    MAX_ATTACHMENTS_PER_MESSAGE,
)


@pytest.fixture
def db_conn():
    conn = sqlite3.connect(":memory:")
    init_attachment_schema(conn)
    yield conn
    conn.close()


@pytest.fixture
def tmp_base(tmp_path):
    return tmp_path / "attachments_store"


def test_sanitize_filename():
    assert sanitize_filename("normal_file.txt") == "normal_file.txt"
    assert sanitize_filename("..\\..\\etc/passwd.txt") == "_.._etc_passwd.txt"
    assert sanitize_filename("") == "unnamed_file"
    assert sanitize_filename("   ") == "unnamed_file"


def test_text_and_markdown_upload(db_conn, tmp_base):
    agent_id = "agent_test_1"
    content = b"# Hello Markdown\nThis is a test document with python code:\nprint('hello')"
    
    att = save_and_parse_attachment(
        db_conn, agent_id, "test_doc.md", content, base_dir=tmp_base
    )

    assert att["filename"] == "test_doc.md"
    assert att["kind"] == "text"
    assert att["parse_status"] == "parsed"
    assert "Hello Markdown" in att["preview_text"]

    att_id = att["id"]
    fetched = get_attachment(db_conn, agent_id, att_id)
    assert fetched is not None
    assert fetched["filename"] == "test_doc.md"

    # Test pagination
    paginated = read_attachment_text(fetched, offset=0, limit=20, base_dir=tmp_base)
    assert paginated["text"] != ""
    assert paginated["has_more"] is True


def test_csv_tsv_upload(db_conn, tmp_base):
    agent_id = "agent_test_csv"
    csv_content = b"name,age,city\nAlice,30,New York\nBob,25,London"
    att = save_and_parse_attachment(
        db_conn, agent_id, "data.csv", csv_content, base_dir=tmp_base
    )
    assert att["kind"] == "text"
    assert att["parse_status"] == "parsed"
    assert "Alice" in att["preview_text"]


def test_image_upload_and_pillow(db_conn, tmp_base):
    agent_id = "agent_test_img"
    from PIL import Image
    import io

    img = Image.new("RGB", (100, 50), color="red")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    img_bytes = buf.getvalue()

    att = save_and_parse_attachment(
        db_conn, agent_id, "sample.png", img_bytes, base_dir=tmp_base
    )
    assert att["kind"] == "image"
    assert att["parse_status"] == "parsed"
    assert att["summary"]["width"] == 100
    assert att["summary"]["height"] == 50


def test_pdf_upload(db_conn, tmp_base):
    agent_id = "agent_test_pdf"
    # Minimal valid PDF or text-based bytes if pypdf handles it, or generate simple pdf via reportlab / pypdf if available.
    # If pypdf cannot parse raw dummy bytes, it will mark parse_status='failed' gracefully without crashing.
    dummy_pdf = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj 3 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R/Resources<<>>>>endobj xref\n0 4\n0000000000 65535 f \ntrailer<</Size 4/Root 1 0 R>>\nstartxref\n99\n%%EOF"
    att = save_and_parse_attachment(
        db_conn, agent_id, "sample.pdf", dummy_pdf, base_dir=tmp_base
    )
    assert att["kind"] == "pdf"
    # Should not crash regardless of strict pypdf PDF structure parsing on dummy header
    assert att["parse_status"] in ("parsed", "failed")


def test_docx_upload(db_conn, tmp_base):
    agent_id = "agent_test_docx"
    import docx
    import io

    doc = docx.Document()
    doc.add_paragraph("Hello Word Paragraph")
    doc.add_table(rows=2, cols=2)
    buf = io.BytesIO()
    doc.save(buf)
    docx_bytes = buf.getvalue()

    att = save_and_parse_attachment(
        db_conn, agent_id, "test.docx", docx_bytes, base_dir=tmp_base
    )
    assert att["kind"] == "docx"
    assert att["parse_status"] == "parsed"
    assert "Hello Word Paragraph" in att["preview_text"]


def test_xlsx_upload(db_conn, tmp_base):
    agent_id = "agent_test_xlsx"
    import openpyxl
    import io

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["Col1", "Col2"])
    ws.append(["Val1", "Val2"])
    buf = io.BytesIO()
    wb.save(buf)
    xlsx_bytes = buf.getvalue()

    att = save_and_parse_attachment(
        db_conn, agent_id, "test.xlsx", xlsx_bytes, base_dir=tmp_base
    )
    assert att["kind"] == "xlsx"
    assert att["parse_status"] == "parsed"
    assert "Val1" in att["preview_text"]


def test_pptx_upload(db_conn, tmp_base):
    agent_id = "agent_test_pptx"
    import pptx
    import io

    prs = pptx.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    slide.shapes.title.text = "Hello Presentation"
    buf = io.BytesIO()
    prs.save(buf)
    pptx_bytes = buf.getvalue()

    att = save_and_parse_attachment(
        db_conn, agent_id, "test.pptx", pptx_bytes, base_dir=tmp_base
    )
    assert att["kind"] == "pptx"
    assert att["parse_status"] == "parsed"
    assert "Hello Presentation" in att["preview_text"]


def test_validation_errors(db_conn, tmp_base):
    agent_id = "agent_test_err"

    # Unsupported extension
    with pytest.raises(ValueError, match="不支持的文件扩展名"):
        save_and_parse_attachment(db_conn, agent_id, "malware.exe", b"MZ...", base_dir=tmp_base)

    # Legacy office extension error
    with pytest.raises(ValueError, match="初版暂仅支持新版 Office 格式"):
        save_and_parse_attachment(db_conn, agent_id, "old.doc", b"doc data", base_dir=tmp_base)

    with pytest.raises(ValueError, match="初版暂仅支持新版 Office 格式"):
        save_and_parse_attachment(db_conn, agent_id, "old.xls", b"xls data", base_dir=tmp_base)


def test_binding_and_deletion(db_conn, tmp_base):
    agent_id = "agent_test_bind"
    att1 = save_and_parse_attachment(db_conn, agent_id, "file1.txt", b"content 1", base_dir=tmp_base)
    att2 = save_and_parse_attachment(db_conn, agent_id, "file2.txt", b"content 2", base_dir=tmp_base)

    drafts = list_draft_attachments(db_conn, agent_id)
    assert len(drafts) == 2

    # Bind to message
    msg_id = "msg_123"
    bound = bind_attachments_to_message(db_conn, agent_id, [att1["id"], att2["id"]], msg_id)
    assert len(bound) == 2

    # Drafts should now be empty
    assert len(list_draft_attachments(db_conn, agent_id)) == 0

    # Message attachments list
    msg_atts = list_attachments_for_message(db_conn, agent_id, msg_id)
    assert len(msg_atts) == 2

    # Deleting bound attachment should raise ValueError
    with pytest.raises(ValueError, match="已绑定消息的附件不可删除"):
        delete_attachment(db_conn, agent_id, att1["id"], only_draft=True, base_dir=tmp_base)

    # Deleting draft that is not bound (if we create one)
    att3 = save_and_parse_attachment(db_conn, agent_id, "file3.txt", b"content 3", base_dir=tmp_base)
    success = delete_attachment(db_conn, agent_id, att3["id"], only_draft=True, base_dir=tmp_base)
    assert success is True
    assert get_attachment(db_conn, agent_id, att3["id"]) is None


def test_format_attachments_for_prompt(db_conn, tmp_base):
    agent_id = "agent_test_prompt"
    att = save_and_parse_attachment(db_conn, agent_id, "notes.md", b"# Notes\nImportant info", base_dir=tmp_base)
    formatted = format_attachments_for_prompt([att])
    assert "Notes" in formatted
    assert "Important info" in formatted
