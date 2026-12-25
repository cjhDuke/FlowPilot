"""Attachment storage, validation and serialization for requirement cards."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import attachments

try:
    from PIL import Image
except ImportError:
    Image = None


MAX_ATTACHMENTS_PER_REQUIREMENT = 20
MAX_FILES_PER_UPLOAD = 10
MAX_UPLOAD_BATCH_BYTES = 80 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000
INLINE_KINDS = {"image", "pdf"}
IMAGE_FORMATS = {
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".webp": "WEBP",
    ".gif": "GIF",
}


class AttachmentTooLarge(ValueError):
    """Raised when an uploaded file or batch exceeds the configured limit."""


def init(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS requirement_attachment (
            id TEXT PRIMARY KEY,
            requirement_id TEXT NOT NULL,
            filename TEXT NOT NULL,
            safe_name TEXT NOT NULL,
            ext TEXT NOT NULL,
            mime_type TEXT NOT NULL,
            kind TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            storage_path TEXT NOT NULL,
            summary_json TEXT NOT NULL DEFAULT '{}',
            created TEXT NOT NULL
        )"""
    )
    conn.execute(
        """CREATE INDEX IF NOT EXISTS requirement_attachment_item
           ON requirement_attachment(requirement_id,created)"""
    )


def _get_base_dir() -> Path:
    configured = os.environ.get("FLOWPILOT_REQUIREMENT_ATTACHMENT_DIR", "").strip()
    base = Path(configured) if configured else Path(__file__).parent / "data" / "requirement-attachments"
    base.mkdir(parents=True, exist_ok=True)
    return base.resolve()


def _safe_resolve(base: Path, *segments: str) -> Path:
    target = base.joinpath(*segments).resolve()
    if not target.is_relative_to(base.resolve()):
        raise ValueError("附件路径无效。")
    return target


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _public_item(row: sqlite3.Row | dict) -> dict:
    item = dict(row)
    try:
        summary = json.loads(item.pop("summary_json", "{}") or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        summary = {}
    item["summary"] = summary if isinstance(summary, dict) else {}
    item.pop("storage_path", None)
    item["is_image"] = item.get("kind") == "image"
    requirement_id = quote(str(item.get("requirement_id") or ""), safe="")
    attachment_id = quote(str(item.get("id") or ""), safe="")
    item["url"] = f"/api/kanban/{requirement_id}/attachments/{attachment_id}/content"
    return item


def list_for_requirement(conn: sqlite3.Connection, requirement_id: str) -> list[dict]:
    rows = conn.execute(
        """SELECT * FROM requirement_attachment
           WHERE requirement_id=? ORDER BY created,rowid""",
        (requirement_id,),
    ).fetchall()
    return [_public_item(row) for row in rows]


def list_for_requirements(conn: sqlite3.Connection, requirement_ids: list[str]) -> dict[str, list[dict]]:
    ids = list(dict.fromkeys(str(item) for item in requirement_ids if item))
    grouped: dict[str, list[dict]] = {item_id: [] for item_id in ids}
    if not ids:
        return grouped
    for start in range(0, len(ids), 400):
        chunk = ids[start:start + 400]
        placeholders = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"""SELECT * FROM requirement_attachment
                WHERE requirement_id IN ({placeholders})
                ORDER BY created,rowid""",
            chunk,
        ).fetchall()
        for row in rows:
            item = _public_item(row)
            grouped.setdefault(item["requirement_id"], []).append(item)
    return grouped


def get_record(
    conn: sqlite3.Connection,
    requirement_id: str,
    attachment_id: str,
) -> dict | None:
    row = conn.execute(
        """SELECT * FROM requirement_attachment
           WHERE id=? AND requirement_id=?""",
        (attachment_id, requirement_id),
    ).fetchone()
    return dict(row) if row else None


def count_for_requirement(conn: sqlite3.Connection, requirement_id: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS total FROM requirement_attachment WHERE requirement_id=?",
        (requirement_id,),
    ).fetchone()
    return int(row["total"] if row else 0)


def _image_summary(content: bytes, ext: str) -> dict:
    if Image is None:
        raise ValueError("当前环境缺少图片校验组件，无法上传图片。")
    try:
        with Image.open(io.BytesIO(content)) as image:
            width, height = image.size
            if width <= 0 or height <= 0:
                raise ValueError("图片尺寸无效。")
            if width * height > MAX_IMAGE_PIXELS:
                raise ValueError("图片尺寸过大，请压缩后重试。")
            image_format = image.format or ext.lstrip(".").upper()
            if IMAGE_FORMATS.get(ext) != image_format:
                raise ValueError("图片内容与文件扩展名不匹配。")
            mode = image.mode
            image.verify()
    except ValueError:
        raise
    except Exception:
        raise ValueError("图片文件无效或无法读取。") from None
    return {"width": width, "height": height, "format": image_format, "mode": mode}


def validate_file(filename: str, content: bytes) -> dict:
    raw_name = str(filename or "").strip().replace("\\", "/").split("/")[-1]
    if not raw_name:
        raise ValueError("附件文件名不能为空。")
    safe_name = attachments.sanitize_filename(raw_name)
    size_bytes = len(content)
    if size_bytes == 0:
        raise ValueError(f"附件「{safe_name}」内容为空。")
    if size_bytes > attachments.MAX_FILE_SIZE_BYTES:
        limit = attachments.MAX_FILE_SIZE_BYTES // (1024 * 1024)
        raise AttachmentTooLarge(f"附件「{safe_name}」超过单文件大小上限（{limit} MB）。")

    ext = Path(safe_name).suffix.lower()
    if ext in attachments.LEGACY_OFFICE_EXTENSIONS:
        raise ValueError("暂不支持旧版 Office 格式（.doc/.ppt/.xls），请另存为新版格式后上传。")
    type_info = attachments.SUPPORTED_EXTENSIONS.get(ext)
    if type_info is None:
        raise ValueError(f"不支持的文件类型：{ext or '无扩展名'}。")
    kind, mime_type = type_info
    summary = _image_summary(content, ext) if kind == "image" else {}
    return {
        "filename": safe_name,
        "safe_name": safe_name,
        "ext": ext,
        "mime_type": mime_type,
        "kind": kind,
        "size_bytes": size_bytes,
        "sha256": hashlib.sha256(content).hexdigest(),
        "summary": summary,
    }


def _persist(
    conn: sqlite3.Connection,
    requirement_id: str,
    validated: dict,
    content: bytes,
) -> dict:
    attachment_id = f"reqatt_{uuid4().hex[:16]}"
    base = _get_base_dir()
    owner = hashlib.sha256(requirement_id.encode("utf-8")).hexdigest()[:24]
    attachment_dir = _safe_resolve(base, owner, attachment_id)
    attachment_dir.mkdir(parents=True, exist_ok=True)
    file_path = _safe_resolve(base, owner, attachment_id, validated["safe_name"])
    file_path.write_bytes(content)
    created = _now()
    record = {
        "id": attachment_id,
        "requirement_id": requirement_id,
        **validated,
        "summary_json": json.dumps(validated["summary"], ensure_ascii=False),
        "storage_path": str(file_path),
        "created": created,
    }
    try:
        conn.execute(
            """INSERT INTO requirement_attachment (
                id,requirement_id,filename,safe_name,ext,mime_type,kind,size_bytes,
                sha256,storage_path,summary_json,created
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                record["id"],
                record["requirement_id"],
                record["filename"],
                record["safe_name"],
                record["ext"],
                record["mime_type"],
                record["kind"],
                record["size_bytes"],
                record["sha256"],
                record["storage_path"],
                record["summary_json"],
                record["created"],
            ),
        )
    except Exception:
        _remove_file(file_path)
        raise
    return record


def _remove_file(path: Path) -> None:
    try:
        base = _get_base_dir()
        target = path.resolve()
        if not target.is_relative_to(base):
            return
        target.unlink(missing_ok=True)
        parent = target.parent
        if parent.is_relative_to(base) and parent != base:
            parent.rmdir()
    except OSError:
        pass


def validate_uploads(
    uploads: list[tuple[str, bytes]],
    *,
    existing_count: int = 0,
    max_files: int | None = None,
) -> list[tuple[dict, bytes]]:
    if not uploads:
        raise ValueError("请选择要上传的附件。")
    file_limit = MAX_FILES_PER_UPLOAD if max_files is None else max_files
    if len(uploads) > file_limit:
        raise ValueError(f"单次最多上传 {file_limit} 个附件。")
    if existing_count + len(uploads) > MAX_ATTACHMENTS_PER_REQUIREMENT:
        remaining = max(0, MAX_ATTACHMENTS_PER_REQUIREMENT - existing_count)
        raise ValueError(f"每条需求最多保留 {MAX_ATTACHMENTS_PER_REQUIREMENT} 个附件，当前还可上传 {remaining} 个。")

    validated_items: list[tuple[dict, bytes]] = []
    batch_bytes = 0
    for filename, content in uploads:
        validated = validate_file(filename, content)
        batch_bytes += validated["size_bytes"]
        if batch_bytes > MAX_UPLOAD_BATCH_BYTES:
            limit = MAX_UPLOAD_BATCH_BYTES // (1024 * 1024)
            raise AttachmentTooLarge(f"单次上传总量不能超过 {limit} MB。")
        validated_items.append((validated, content))
    return validated_items


def persist_validated(
    conn: sqlite3.Connection,
    requirement_id: str,
    validated_items: list[tuple[dict, bytes]],
) -> list[dict]:
    records: list[dict] = []
    try:
        for validated, content in validated_items:
            records.append(_persist(conn, requirement_id, validated, content))
    except Exception:
        for record in records:
            _remove_file(Path(str(record["storage_path"])))
        raise
    return records


def public_items(records: list[dict]) -> list[dict]:
    return [_public_item(record) for record in records]


def save_many(
    conn: sqlite3.Connection,
    requirement_id: str,
    uploads: list[tuple[str, bytes]],
) -> list[dict]:
    current = count_for_requirement(conn, requirement_id)
    validated_items = validate_uploads(uploads, existing_count=current)
    return public_items(persist_validated(conn, requirement_id, validated_items))


def delete_record(
    conn: sqlite3.Connection,
    requirement_id: str,
    attachment_id: str,
) -> dict | None:
    record = get_record(conn, requirement_id, attachment_id)
    if record is None:
        return None
    conn.execute(
        "DELETE FROM requirement_attachment WHERE id=? AND requirement_id=?",
        (attachment_id, requirement_id),
    )
    return record


def delete_for_requirements(
    conn: sqlite3.Connection,
    requirement_ids: list[str],
) -> list[dict]:
    ids = list(dict.fromkeys(str(item) for item in requirement_ids if item))
    records: list[dict] = []
    for start in range(0, len(ids), 400):
        chunk = ids[start:start + 400]
        placeholders = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"SELECT * FROM requirement_attachment WHERE requirement_id IN ({placeholders})",
            chunk,
        ).fetchall()
        records.extend(dict(row) for row in rows)
        conn.execute(
            f"DELETE FROM requirement_attachment WHERE requirement_id IN ({placeholders})",
            chunk,
        )
    return records


def remove_file(record: dict) -> None:
    requirement_id = str(record.get("requirement_id") or "").strip()
    attachment_id = str(record.get("id") or "").strip()
    if requirement_id and attachment_id:
        try:
            _remove_cache_file(_extracted_cache_path(requirement_id, attachment_id))
        except (OSError, ValueError):
            pass
    raw_path = str(record.get("storage_path") or "").strip()
    if raw_path:
        _remove_file(Path(raw_path))


def content_path(record: dict) -> Path | None:
    raw_path = str(record.get("storage_path") or "").strip()
    if not raw_path:
        return None
    try:
        base = _get_base_dir()
        target = Path(raw_path).resolve()
    except OSError:
        return None
    if not target.is_relative_to(base) or not target.is_file():
        return None
    return target


def _extracted_cache_path(requirement_id: str, attachment_id: str) -> Path:
    owner = hashlib.sha256(requirement_id.encode("utf-8")).hexdigest()[:24]
    return _safe_resolve(_get_base_dir(), "_extracted", owner, f"{attachment_id}.txt")


def _remove_cache_file(path: Path) -> None:
    try:
        base = _get_base_dir()
        target = path.resolve()
        if not target.is_relative_to(base):
            return
        target.unlink(missing_ok=True)
        parent = target.parent
        if parent.is_relative_to(base) and parent != base:
            parent.rmdir()
    except OSError:
        pass


def _extract_prompt_text(record: dict, file_path: Path) -> tuple[str, str, str]:
    cache_path = _extracted_cache_path(
        str(record.get("requirement_id") or ""),
        str(record.get("id") or ""),
    )
    try:
        if cache_path.is_file() and cache_path.stat().st_mtime_ns >= file_path.stat().st_mtime_ns:
            with cache_path.open("r", encoding="utf-8") as handle:
                preview = handle.read(attachments.MAX_INLINE_TEXT_CHARS)
            return str(cache_path), preview, ""
    except (OSError, UnicodeError):
        pass

    extracted, _, error = attachments.parse_attachment_file(
        file_path,
        str(record.get("ext") or ""),
        str(record.get("kind") or ""),
    )
    if error:
        return "", "", error
    if not extracted:
        return "", "", ""

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = cache_path.with_name(f".{cache_path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(extracted, encoding="utf-8")
        os.replace(temporary, cache_path)
    finally:
        temporary.unlink(missing_ok=True)
    return str(cache_path), extracted[:attachments.MAX_INLINE_TEXT_CHARS], ""


def _prompt_item(row: sqlite3.Row | dict) -> dict:
    raw = dict(row)
    item = _public_item(raw)
    file_path = content_path(raw)
    if file_path is None:
        item["internal_path"] = ""
        item["error"] = "附件文件不存在或不可读取。"
        return item

    item["internal_path"] = str(file_path)
    if raw.get("kind") == "image":
        return item

    extracted_path, preview, error = _extract_prompt_text(raw, file_path)
    if extracted_path:
        item["preview_text"] = preview
    if error:
        item["error"] = error
    return item


def prompt_items_for_requirement(conn: sqlite3.Connection, requirement_id: str) -> list[dict]:
    if not requirement_id:
        return []
    rows = conn.execute(
        """SELECT * FROM requirement_attachment
           WHERE requirement_id=? ORDER BY created,rowid""",
        (requirement_id,),
    ).fetchall()
    return [_prompt_item(row) for row in rows]


def image_paths_for_requirement(conn: sqlite3.Connection, requirement_id: str) -> list[str]:
    if not requirement_id:
        return []
    rows = conn.execute(
        """SELECT * FROM requirement_attachment
           WHERE requirement_id=? AND kind='image' ORDER BY created,rowid""",
        (requirement_id,),
    ).fetchall()
    paths: list[str] = []
    for row in rows:
        file_path = content_path(dict(row))
        if file_path is not None:
            paths.append(str(file_path))
    return paths


def read_prompt_text(
    conn: sqlite3.Connection,
    requirement_id: str,
    attachment_id: str,
    *,
    offset: int = 0,
    limit: int = 8000,
) -> dict | None:
    row = conn.execute(
        """SELECT * FROM requirement_attachment
           WHERE id=? AND requirement_id=?""",
        (attachment_id, requirement_id),
    ).fetchone()
    if row is None:
        return None

    raw = dict(row)
    file_path = content_path(raw)
    error = ""
    if file_path is None:
        error = "附件文件不存在或不可读取。"
    elif raw.get("kind") != "image":
        extracted_path, _, error = _extract_prompt_text(raw, file_path)
        if extracted_path:
            raw["internal_extracted_path"] = extracted_path
    result = attachments.read_attachment_text(raw, offset=offset, limit=limit)
    return {
        "attachment_id": attachment_id,
        "filename": raw.get("filename", ""),
        "kind": raw.get("kind", ""),
        "parse_status": "failed" if error else "parsed",
        "parse_error": error,
        **result,
    }
