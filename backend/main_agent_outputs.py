"""On-demand storage for large main-agent tool outputs and test logs."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import attachments


SUMMARY_CHARS = 800
MAX_READ_CHARS = 50000
_OUTPUT_TABLE = "wb_main_agent_output"
_MESSAGE_OUTPUT_EVENTS = {
    "tool_call",
    "tool_result",
    "command_call",
    "command_result",
    "file_change",
    "subtask_summary",
    "run_error",
    "cancelled",
}
_EVENT_OUTPUT_KINDS = {
    "tool_result",
    "command",
    "command_result",
    "error",
    "file_change",
    "text",
}
_RAW_MESSAGE_FIELDS = (
    "result",
    "output",
    "stdout",
    "stderr",
    "error",
    "arguments",
    "changes",
    "tasks",
)
_TEST_COMMAND_RE = re.compile(
    r"(?i)(?:^|[\s;&|])(?:pytest|py\.test|vitest|jest|mocha|"
    r"npm\s+(?:run\s+)?test|pnpm\s+(?:run\s+)?test|yarn\s+test|"
    r"python(?:\.exe)?\s+-m\s+pytest|go\s+test|cargo\s+test|dotnet\s+test)"
)


def init_tables(conn: sqlite3.Connection) -> None:
    with conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS wb_main_agent_output (
                id TEXT PRIMARY KEY,
                agent_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT '',
                source_id TEXT NOT NULL DEFAULT '',
                storage_path TEXT NOT NULL,
                chars INTEGER NOT NULL,
                bytes INTEGER NOT NULL,
                sha256 TEXT NOT NULL,
                created TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_wb_ma_output_agent
                ON wb_main_agent_output(agent_id, created);
            CREATE INDEX IF NOT EXISTS idx_wb_ma_output_source
                ON wb_main_agent_output(agent_id, source, source_id);
            """
        )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _preview(text: str, limit: int = SUMMARY_CHARS) -> str:
    value = str(text or "")
    if len(value) <= limit:
        return value
    marker = f"\n…（已折叠 {len(value) - limit} 字）…\n"
    room = max(2, limit - len(marker))
    head = room * 2 // 3
    tail = room - head
    if not tail:
        return value[:limit]
    return value[:head] + marker + value[-tail:]


def _parse_json(value: object, default: object) -> object:
    if isinstance(value, (dict, list)):
        return value
    if not isinstance(value, str):
        return default
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _base_dir(base_dir: str | Path | None = None) -> Path:
    root = Path(base_dir) if base_dir else attachments._get_base_dir()
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _output_dir(root: Path, agent_id: str, output_id: str) -> Path:
    return attachments._safe_resolve_path(root, agent_id, output_id)


def _table_ready(conn: sqlite3.Connection) -> bool:
    try:
        return bool(
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (_OUTPUT_TABLE,),
            ).fetchone()
        )
    except sqlite3.Error:
        return False


def _reference_for_row(row: sqlite3.Row | dict) -> dict:
    data = dict(row)
    return {
        "id": data["id"],
        "output_id": data["id"],
        "agent_id": str(data.get("agent_id") or ""),
        "has_raw": True,
        "stored": True,
        "source": "output",
        "kind": data["kind"],
        "chars": int(data["chars"]),
        "bytes": int(data["bytes"]),
        "sha256": data["sha256"],
    }


def store_output(
    conn: sqlite3.Connection,
    agent_id: str,
    text: str,
    *,
    kind: str = "tool_output",
    title: str = "",
    source: str = "",
    source_id: str = "",
    base_dir: str | Path | None = None,
) -> dict:
    value = str(text or "")
    root = _base_dir(base_dir)
    existing = None
    if source and source_id:
        existing = conn.execute(
            """
            SELECT * FROM wb_main_agent_output
            WHERE agent_id=? AND source=? AND source_id=?
            ORDER BY created LIMIT 1
            """,
            (agent_id, source, source_id),
        ).fetchone()
    output_id = str(existing["id"]) if existing else f"out_{uuid4().hex}"
    target_dir = _output_dir(root, agent_id, output_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = attachments._safe_resolve_path(target_dir, "output.txt")
    temporary = target.with_name(f"output.{uuid4().hex}.tmp")
    encoded = value.encode("utf-8")
    sha256 = hashlib.sha256(encoded).hexdigest()
    try:
        temporary.write_bytes(encoded)
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()
    row = {
        "id": output_id,
        "agent_id": agent_id,
        "kind": str(kind or "tool_output"),
        "title": str(title or "")[:300],
        "source": str(source or ""),
        "source_id": str(source_id or ""),
        "storage_path": str(target),
        "chars": len(value),
        "bytes": len(encoded),
        "sha256": sha256,
        "created": str(existing["created"]) if existing else _now(),
    }
    conn.execute(
        """
        INSERT INTO wb_main_agent_output(
            id,agent_id,kind,title,source,source_id,storage_path,chars,bytes,sha256,created
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET
            agent_id=excluded.agent_id,
            kind=excluded.kind,
            title=excluded.title,
            source=excluded.source,
            source_id=excluded.source_id,
            storage_path=excluded.storage_path,
            chars=excluded.chars,
            bytes=excluded.bytes,
            sha256=excluded.sha256
        """,
        tuple(row[key] for key in (
            "id", "agent_id", "kind", "title", "source", "source_id",
            "storage_path", "chars", "bytes", "sha256", "created",
        )),
    )
    return _reference_for_row(row)


def _output_kind(event_kind: str, command: str = "") -> str:
    if _TEST_COMMAND_RE.search(str(command or "")):
        return "test_log"
    if event_kind in {"tool_result", "command", "command_result"}:
        return "tool_output"
    if event_kind in {"error", "run_error"}:
        return "error_output"
    return "execution_log"


def _message_kind(metadata: dict, content: str) -> str:
    event = str(metadata.get("event") or "")
    command = str(metadata.get("command") or "")
    if not command and event == "tool_result":
        arguments = metadata.get("arguments")
        if isinstance(arguments, dict):
            command = str(arguments.get("command") or "")
    if not command and _TEST_COMMAND_RE.search(content[:1000]):
        command = content[:1000]
    return _output_kind(event or "tool_result", command)


def _event_kind(event_kind: str, data: object, detail: str) -> str:
    command = ""
    if isinstance(data, dict):
        command = str(data.get("command") or data.get("cmd") or "")
        arguments = data.get("args")
        if not command and isinstance(arguments, dict):
            command = str(arguments.get("command") or "")
    if not command and _TEST_COMMAND_RE.search(detail[:1000]):
        command = detail[:1000]
    return _output_kind(str(event_kind or ""), command)


def _is_message(item: dict) -> bool:
    return "role" in item and "content" in item


def _is_output_message(item: dict) -> bool:
    role = str(item.get("role") or "")
    metadata = item.get("metadata")
    event = str(metadata.get("event") or "") if isinstance(metadata, dict) else ""
    return role == "tool" or event in _MESSAGE_OUTPUT_EVENTS


def _is_output_event(item: dict) -> bool:
    return str(item.get("kind") or "") in _EVENT_OUTPUT_KINDS


def _raw_message_text(content: object, metadata: dict) -> str:
    message_text = str(content or "")
    event = str(metadata.get("event") or "")
    parts = [message_text] if message_text else []
    for key in _RAW_MESSAGE_FIELDS:
        if key not in metadata or metadata.get(key) in (None, ""):
            continue
        value = metadata[key]
        if key == "result" and event == "tool_result" and message_text:
            continue
        rendered = value if isinstance(value, str) else _json_text(value)
        if rendered.strip() and rendered != message_text:
            parts.append(f"--- {key} ---\n{rendered}")
    if parts:
        return "\n\n".join(parts)
    remaining = {key: value for key, value in metadata.items() if key != "output"}
    return _json_text(remaining) if remaining else ""


def _raw_event_text(detail: object, data: object) -> str:
    parts: list[str] = []
    text = str(detail or "")
    if text:
        parts.append(text)
    if not isinstance(data, dict):
        if data not in (None, ""):
            parts.append(_json_text(data))
        return "\n\n".join(parts)

    remaining = {
        key: value for key, value in data.items()
        if key not in {"result", "output"}
    }
    output = data.get("output")
    if output not in (None, ""):
        rendered = output if isinstance(output, str) else _json_text(output)
        if rendered:
            parts.append(f"--- output ---\n{rendered}")
    result = data.get("result")
    if isinstance(result, dict):
        for key in ("stdout", "stderr"):
            value = str(result.get(key) or "")
            if value:
                parts.append(f"--- {key} ---\n{value}")
        summary = {
            key: value for key, value in result.items()
            if key not in {"stdout", "stderr"}
        }
        if summary:
            parts.append(f"--- result ---\n{_json_text(summary)}")
    elif result not in (None, ""):
        rendered = result if isinstance(result, str) else _json_text(result)
        if rendered:
            parts.append(f"--- result ---\n{rendered}")
    if remaining:
        parts.append(f"--- data ---\n{_json_text(remaining)}")
    return "\n\n".join(parts)


def _compact_value(value: object, depth: int = 0) -> object:
    if isinstance(value, str):
        return _preview(value)
    if isinstance(value, dict):
        if depth >= 6:
            return _preview(_json_text(value))
        return {
            key: _compact_value(item, depth + 1)
            for key, item in value.items()
        }
    rendered = _json_text(value) if isinstance(value, list) else str(value)
    return value if len(rendered) <= SUMMARY_CHARS else _preview(rendered)


def _compact_mapping(value: object) -> dict:
    if not isinstance(value, dict):
        return {}
    return {
        key: _compact_value(item)
        for key, item in value.items()
        if key != "output"
    }


def _legacy_reference(item: dict, raw: str, *, source: str, kind: str) -> dict:
    identifier = str(item.get("id") or "")
    encoded = raw.encode("utf-8")
    return {
        "id": identifier,
        "output_id": identifier,
        "agent_id": str(item.get("agent_id") or ""),
        "has_raw": bool(identifier and raw),
        "stored": False,
        "source": source,
        "kind": kind,
        "chars": len(raw),
        "bytes": len(encoded),
        "sha256": hashlib.sha256(encoded).hexdigest(),
    }


def _mark_reference(container: dict, reference: dict) -> None:
    container["output"] = reference
    container["output_id"] = reference["id"]
    container["has_raw_output"] = bool(reference.get("has_raw"))


def summarize(item: dict) -> dict:
    data = dict(item or {})
    if _is_message(data):
        metadata = _parse_json(data.get("metadata"), {})
        metadata = dict(metadata) if isinstance(metadata, dict) else {}
        existing = metadata.get("output")
        if isinstance(existing, dict) and existing.get("has_raw") and existing.get("id"):
            data["metadata"] = metadata
            data["output"] = existing
            data["output_id"] = existing["id"]
            data["has_raw_output"] = True
            return data
        if not _is_output_message(data):
            data["metadata"] = metadata
            return data
        content = str(data.get("content") or "")
        raw = _raw_message_text(content, metadata)
        if len(raw) <= SUMMARY_CHARS:
            data["metadata"] = metadata
            return data
        reference = _legacy_reference(
            data, raw, source="message",
            kind=_message_kind(metadata, content),
        )
        data["content"] = _preview(content or raw)
        summary_metadata = _compact_mapping(metadata)
        _mark_reference(summary_metadata, reference)
        data["metadata"] = summary_metadata
        _mark_reference(data, reference)
        return data

    event_data = _parse_json(data.get("data"), {})
    if not isinstance(event_data, dict):
        event_data = {"value": event_data}
    existing = event_data.get("output")
    if isinstance(existing, dict) and existing.get("has_raw") and existing.get("id"):
        data["data"] = event_data
        data["output"] = existing
        data["output_id"] = existing["id"]
        data["has_raw_output"] = True
        return data
    if "kind" not in data and "detail" not in data:
        data["data"] = event_data
        return data
    detail = str(data.get("detail") or "")
    if not _is_output_event(data):
        data["data"] = event_data
        return data
    raw = _raw_event_text(detail, event_data)
    if len(raw) <= SUMMARY_CHARS:
        data["data"] = event_data
        return data
    reference = _legacy_reference(
        data,
        raw,
        source="event",
        kind=_event_kind(str(data.get("kind") or ""), event_data, detail),
    )
    data["detail"] = _preview(detail or raw)
    summary_data = _compact_mapping(event_data)
    _mark_reference(summary_data, reference)
    data["data"] = summary_data
    _mark_reference(data, reference)
    return data


def capture_message(
    conn: sqlite3.Connection,
    agent_id: str,
    message_id: str,
    role: str,
    content: str,
    metadata: dict | None,
    *,
    base_dir: str | Path | None = None,
) -> tuple[str, dict]:
    payload = dict(metadata or {})
    existing = payload.get("output")
    if isinstance(existing, dict) and existing.get("has_raw") and existing.get("id"):
        return str(content or ""), payload
    item = {"role": role, "content": content, "metadata": payload}
    if not _is_output_message(item) or not _table_ready(conn):
        return str(content or ""), payload
    raw = _raw_message_text(content, payload)
    if len(raw) <= SUMMARY_CHARS:
        return str(content or ""), payload
    reference = store_output(
        conn,
        agent_id,
        raw,
        kind=_message_kind(payload, str(content or "")),
        title=str(payload.get("command") or payload.get("tool") or message_id),
        source="message",
        source_id=message_id,
        base_dir=base_dir,
    )
    summary = _compact_mapping(payload)
    _mark_reference(summary, reference)
    return _preview(str(content or "") or raw), summary


def capture_event(
    conn: sqlite3.Connection,
    agent_id: str,
    event_id: str,
    kind: str,
    detail: str,
    data: object,
    *,
    title: str = "",
    base_dir: str | Path | None = None,
) -> tuple[str, object]:
    payload = data if isinstance(data, dict) else ({} if data in (None, "") else {"value": data})
    existing = payload.get("output")
    if isinstance(existing, dict) and existing.get("has_raw") and existing.get("id"):
        return str(detail or ""), payload
    if kind not in _EVENT_OUTPUT_KINDS or not _table_ready(conn):
        return str(detail or ""), data
    raw = _raw_event_text(detail, payload)
    if len(raw) <= SUMMARY_CHARS:
        return str(detail or ""), data
    reference = store_output(
        conn,
        agent_id,
        raw,
        kind=_event_kind(kind, payload, str(detail or "")),
        title=title or str(payload.get("command") or event_id),
        source="event",
        source_id=event_id,
        base_dir=base_dir,
    )
    summary = _compact_mapping(payload)
    _mark_reference(summary, reference)
    return _preview(str(detail or "")) or _preview(raw), summary


def _row_text(row: sqlite3.Row, field: str) -> object:
    try:
        return row[field]
    except (IndexError, KeyError):
        return None


def _legacy_output(
    conn: sqlite3.Connection,
    agent_id: str,
    output_id: str,
) -> tuple[str, str, str, bool] | None:
    try:
        row = conn.execute(
            "SELECT * FROM wb_main_agent_message WHERE id=? AND agent_id=?",
            (output_id, agent_id),
        ).fetchone()
    except sqlite3.Error:
        row = None
    if row:
        metadata = _parse_json(_row_text(row, "metadata"), {})
        metadata = dict(metadata) if isinstance(metadata, dict) else {}
        content = str(_row_text(row, "content") or "")
        raw = _raw_message_text(content, metadata)
        return raw, _message_kind(metadata, content), "message", False
    try:
        row = conn.execute(
            "SELECT * FROM wb_main_agent_event WHERE id=? AND agent_id=?",
            (output_id, agent_id),
        ).fetchone()
    except sqlite3.Error:
        row = None
    if row:
        data = _parse_json(_row_text(row, "data"), {})
        detail = str(_row_text(row, "detail") or "")
        raw = _raw_event_text(detail, data)
        return (
            raw,
            _event_kind(str(_row_text(row, "kind") or ""), data, detail),
            "event",
            False,
        )
    return None


def read_output(
    conn: sqlite3.Connection,
    agent_id: str,
    output_id: str,
    *,
    offset: int = 0,
    limit: int = 20000,
    base_dir: str | Path | None = None,
) -> dict | None:
    safe_offset = max(0, int(offset or 0))
    safe_limit = max(1, min(MAX_READ_CHARS, int(limit or 20000)))
    text = ""
    kind = "tool_output"
    title = ""
    stored = False
    row = None
    if _table_ready(conn):
        row = conn.execute(
            "SELECT * FROM wb_main_agent_output WHERE id=? AND agent_id=?",
            (output_id, agent_id),
        ).fetchone()
    if row:
        try:
            path = attachments._safe_resolve_path(
                _output_dir(_base_dir(base_dir), agent_id, str(row["id"])),
                "output.txt",
            )
        except ValueError:
            path = None
        if not path or not path.is_file():
            return None
        text = path.read_text(encoding="utf-8")
        kind = str(row["kind"] or kind)
        title = str(row["title"] or "")
        stored = True
    else:
        legacy = _legacy_output(conn, agent_id, output_id)
        if legacy is None:
            return None
        text, kind, _, stored = legacy
    total = len(text)
    chunk = text[safe_offset:safe_offset + safe_limit]
    return {
        "id": output_id,
        "kind": kind,
        "title": title,
        "text": chunk,
        "offset": safe_offset,
        "limit": safe_limit,
        "total_chars": total,
        "next_offset": safe_offset + len(chunk),
        "has_more": safe_offset + len(chunk) < total,
        "stored": stored,
    }


def _remove_output_path(path: str | Path, root: Path) -> None:
    try:
        target = Path(path).resolve()
        if (
            target.is_relative_to(root)
            and target.name == "output.txt"
            and target.parent.name.startswith("out_")
        ):
            shutil.rmtree(target.parent, ignore_errors=True)
    except (OSError, ValueError):
        pass


def cleanup_agent(
    conn: sqlite3.Connection,
    agent_id: str,
    *,
    base_dir: str | Path | None = None,
) -> int:
    if not _table_ready(conn):
        return 0
    rows = conn.execute(
        "SELECT id,storage_path FROM wb_main_agent_output WHERE agent_id=?",
        (agent_id,),
    ).fetchall()
    conn.execute("DELETE FROM wb_main_agent_output WHERE agent_id=?", (agent_id,))
    root = _base_dir(base_dir)
    for row in rows:
        _remove_output_path(str(row["storage_path"] or ""), root)
    return len(rows)


def cleanup_orphans(
    conn: sqlite3.Connection,
    *,
    base_dir: str | Path | None = None,
) -> int:
    if not _table_ready(conn):
        return 0
    rows = conn.execute(
        "SELECT id,agent_id,source,source_id,storage_path FROM wb_main_agent_output"
    ).fetchall()
    root = _base_dir(base_dir)
    removed = 0
    for row in rows:
        source = str(row["source"] or "")
        source_id = str(row["source_id"] or "")
        table = {
            "message": "wb_main_agent_message",
            "event": "wb_main_agent_event",
        }.get(source)
        exists = True
        if table and source_id:
            try:
                exists = bool(
                    conn.execute(
                        f"SELECT 1 FROM {table} WHERE id=? AND agent_id=?",
                        (source_id, row["agent_id"]),
                    ).fetchone()
                )
            except sqlite3.Error:
                exists = True
        if exists:
            continue
        conn.execute("DELETE FROM wb_main_agent_output WHERE id=?", (row["id"],))
        _remove_output_path(str(row["storage_path"] or ""), root)
        removed += 1
    return removed
