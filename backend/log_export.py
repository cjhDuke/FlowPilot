"""Read-only, module-scoped masked log preview and export APIs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
import json
import math
import re
from typing import Any, Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

import maintenance


ENTRIES_PER_SOURCE = 100
MAX_BYTES = 8 * 1024 * 1024

ModuleId = Literal["main_agent", "conflict", "changes", "git", "parallel", "workflow"]


@dataclass(frozen=True)
class SourceSpec:
    table: str
    columns: tuple[str, ...]
    json_fields: tuple[str, ...] = ()
    time_fields: tuple[str, ...] = ()
    json_time_field: str | None = None


@dataclass(frozen=True)
class ModuleSpec:
    id: ModuleId
    label: str
    description: str
    sources: tuple[SourceSpec, ...]


MODULES = (
    ModuleSpec(
        "main_agent",
        "主 Agent",
        "主 Agent 会话、子任务状态与运行事件",
        (
            SourceSpec(
                "wb_main_agent_event",
                (
                    "id", "agent_id", "turn_message_id", "task_id", "actor",
                    "kind", "title", "detail", "data", "created",
                ),
                json_fields=("data",),
                time_fields=("created",),
            ),
            SourceSpec(
                "wb_main_agent_task",
                (
                    "id", "agent_id", "title", "task_type", "executor_kind",
                    "executor_id", "executor_name", "model", "reasoning_effort",
                    "status", "error", "created", "started", "finished", "updated",
                ),
                time_fields=("updated", "finished", "started", "created"),
            ),
        ),
    ),
    ModuleSpec(
        "conflict",
        "冲突合并",
        "冲突会话状态与处理事件",
        (
            SourceSpec(
                "wb_conflict_event",
                ("id", "session_id", "kind", "title", "detail", "data", "created"),
                json_fields=("data",),
                time_fields=("created",),
            ),
            SourceSpec(
                "wb_conflict_session",
                ("id", "pr_number", "status", "last_error", "created", "updated"),
                time_fields=("updated", "created"),
            ),
        ),
    ),
    ModuleSpec(
        "changes",
        "变更与验证",
        "变更请求、验证结果与检查输出",
        (
            SourceSpec(
                "wb_change_event",
                ("seq", "task", "created", "status", "digest", "request_id", "action", "detail"),
                time_fields=("created",),
            ),
            SourceSpec(
                "wb_check_run",
                ("id", "task", "repo", "status", "data"),
                json_fields=("data",),
                json_time_field="created",
            ),
        ),
    ),
    ModuleSpec(
        "git",
        "Git 与工作树",
        "Git 操作与冲突工作树会话",
        (
            SourceSpec(
                "git_operation_log",
                (
                    "id", "repo", "action", "status", "branch", "target",
                    "before_sha", "after_sha", "message", "created",
                ),
                time_fields=("created",),
            ),
            SourceSpec(
                "git_agent_session",
                (
                    "session", "repo", "path", "target", "phase", "status",
                    "harness", "executor", "summary", "changed_files", "tests",
                    "error", "validation", "created", "updated",
                ),
                json_fields=("changed_files", "tests", "validation"),
                time_fields=("updated", "created"),
            ),
        ),
    ),
    ModuleSpec(
        "parallel",
        "并行协作",
        "并行计划事件与审查交接事件",
        (
            SourceSpec(
                "wb_parallel_event",
                ("seq", "plan_id", "workstream_id", "created", "event_type", "actor", "summary", "detail"),
                time_fields=("created",),
            ),
            SourceSpec(
                "wb_handoff_event",
                (
                    "seq", "review_id", "change_id", "created", "actor", "target",
                    "attempt", "event_type", "ack_status", "request_id", "detail",
                ),
                time_fields=("created",),
            ),
        ),
    ),
    ModuleSpec(
        "workflow",
        "工作流模板",
        "工作流运行摘要与节点事件",
        (
            SourceSpec(
                "wb_workflow_run_event",
                (
                    "seq", "run_id", "created", "event_type", "node_key",
                    "actor", "status", "summary", "detail", "data",
                ),
                json_fields=("data",),
                time_fields=("created",),
            ),
            SourceSpec(
                "wb_workflow_run",
                (
                    "id", "repository_id", "template_key", "template_version",
                    "status", "created", "updated",
                ),
                time_fields=("updated", "created"),
            ),
        ),
    ),
)

_MODULE_BY_ID = {module.id: module for module in MODULES}
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MAX_FIELD_CHARS = 20_000
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class LogExportRequest(BaseModel, extra="forbid"):
    modules: list[ModuleId] = Field(min_length=1)


@dataclass(eq=False)
class _Candidate:
    module_index: int
    source_index: int
    record_index: int
    record: dict[str, Any]
    timestamp: str | None
    redacted_count: int


@dataclass
class _SourceState:
    spec: SourceSpec
    total_count: int
    latest: str | None
    candidates: list[_Candidate]
    truncated_by_limit: bool


@dataclass
class _ModuleState:
    spec: ModuleSpec
    total_count: int
    latest: str | None
    sources: list[_SourceState]


def _quote_identifier(name: str) -> str:
    if not _IDENTIFIER_RE.fullmatch(name):
        raise ValueError(f"unsafe SQL identifier: {name}")
    return f'"{name}"'


def _table_exists(conn, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
        (table,),
    ).fetchone()
    return row is not None


def _table_columns(conn, table: str) -> tuple[str, ...]:
    rows = conn.execute(f"PRAGMA table_info({_quote_identifier(table)})").fetchall()
    return tuple(str(row[1]) for row in rows)


def _row_mapping(row: Any, columns: list[str]) -> dict[str, Any]:
    if isinstance(row, dict):
        return {column: row.get(column) for column in columns}
    try:
        return {column: row[column] for column in columns}
    except (KeyError, IndexError, TypeError):
        return dict(zip(columns, row))


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    return str(value)


def _parse_json_text(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def _clip_long_strings(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _clip_long_strings(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clip_long_strings(item) for item in value]
    if isinstance(value, str) and len(value) > MAX_FIELD_CHARS:
        omitted = len(value) - MAX_FIELD_CHARS
        return value[:MAX_FIELD_CHARS] + f"\n…（已截断 {omitted} 字符）"
    return value


def _timestamp_key(value: Any) -> tuple[int, Any]:
    if value is None:
        return (0, "")
    text = str(value).strip()
    if not text:
        return (0, "")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        parsed = parsed.astimezone(timezone.utc)
        return (1, (parsed - _EPOCH).total_seconds())
    except (TypeError, ValueError):
        return (0, text)


def _latest_value(values: list[Any]) -> str | None:
    populated = [str(value) for value in values if value is not None and str(value).strip()]
    if not populated:
        return None
    return max(populated, key=_timestamp_key)


def _json_time_sql(column: str, field: str) -> str:
    quoted = _quote_identifier(column)
    return (
        f"CASE WHEN json_valid({quoted}) "
        f"THEN COALESCE(json_extract({quoted}, '$.{field}'), '') ELSE '' END"
    )


def _order_expression(spec: SourceSpec, columns: tuple[str, ...]) -> str:
    if spec.json_time_field and "data" in columns:
        return _json_time_sql("data", spec.json_time_field)
    present_times = [column for column in spec.time_fields if column in columns]
    if present_times:
        terms = [f"COALESCE({_quote_identifier(column)}, '')" for column in present_times]
        return terms[0] if len(terms) == 1 else f"MAX({', '.join(terms)})"
    return "rowid"


def _source_latest(conn, spec: SourceSpec, columns: tuple[str, ...]) -> str | None:
    table = _quote_identifier(spec.table)
    if spec.json_time_field and "data" in columns:
        row = conn.execute(
            f"SELECT MAX({_json_time_sql('data', spec.json_time_field)}) FROM {table}"
        ).fetchone()
        return _latest_value([row[0] if row else None])
    present_times = [column for column in spec.time_fields if column in columns]
    if not present_times:
        return None
    selects = [f"MAX({_quote_identifier(column)})" for column in present_times]
    row = conn.execute(f"SELECT {', '.join(selects)} FROM {table}").fetchone()
    if row is None:
        return None
    try:
        values = [row[index] for index in range(len(present_times))]
    except (IndexError, TypeError):
        values = list(row)[: len(present_times)]
    return _latest_value(values)


def _record_timestamp(record: dict[str, Any], spec: SourceSpec) -> str | None:
    values = [record.get(column) for column in spec.time_fields]
    if spec.json_time_field:
        data = record.get("data")
        if isinstance(data, dict):
            values.append(data.get(spec.json_time_field))
    return _latest_value(values)


def _prepare_record(raw: dict[str, Any], spec: SourceSpec) -> tuple[dict[str, Any], int]:
    record = dict(raw)
    for field in spec.json_fields:
        if field not in record:
            continue
        parsed = _parse_json_text(record[field])
        record[field] = _clip_long_strings(parsed)
    safe_record = _json_safe(record)
    sanitized, redacted_count = maintenance.sanitize_value(safe_record)
    return sanitized, int(redacted_count)


def _read_source(
    conn,
    spec: SourceSpec,
    *,
    module_index: int,
    source_index: int,
    include_records: bool,
) -> tuple[int, str | None, list[_Candidate]]:
    if not _table_exists(conn, spec.table):
        return 0, None, []
    table = _quote_identifier(spec.table)
    total_count = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    available = _table_columns(conn, spec.table)
    latest = _source_latest(conn, spec, available)
    if not include_records:
        return total_count, latest, []

    available_set = set(available)
    selected = [column for column in spec.columns if column in available_set]
    if not selected:
        return total_count, latest, []

    selected_sql = ", ".join(_quote_identifier(column) for column in selected)
    order_sql = _order_expression(spec, available)
    rows = conn.execute(
        f"SELECT {selected_sql} FROM {table} "
        f"ORDER BY ({order_sql}) DESC, rowid DESC LIMIT ?",
        (ENTRIES_PER_SOURCE,),
    ).fetchall()

    candidates: list[_Candidate] = []
    for record_index, row in enumerate(rows):
        raw = _row_mapping(row, selected)
        record, redacted_count = _prepare_record(raw, spec)
        candidates.append(
            _Candidate(
                module_index=module_index,
                source_index=source_index,
                record_index=record_index,
                record=record,
                timestamp=_record_timestamp(record, spec),
                redacted_count=redacted_count,
            )
        )
    return total_count, latest, candidates


def _selected_modules(module_ids: list[str] | tuple[str, ...]) -> tuple[ModuleSpec, ...]:
    wanted = set(module_ids)
    if not wanted or not wanted.issubset(_MODULE_BY_ID):
        raise ValueError("modules must be a non-empty subset of known modules")
    return tuple(module for module in MODULES if module.id in wanted)


def _collect(conn, modules: tuple[ModuleSpec, ...]) -> tuple[list[_ModuleState], list[_Candidate]]:
    module_states: list[_ModuleState] = []
    all_candidates: list[_Candidate] = []
    for module_index, module in enumerate(modules):
        source_states: list[_SourceState] = []
        module_latest_values: list[str] = []
        for source_index, source in enumerate(module.sources):
            total_count, latest, candidates = _read_source(
                conn,
                source,
                module_index=module_index,
                source_index=source_index,
                include_records=True,
            )
            if latest:
                module_latest_values.append(latest)
            source_states.append(
                _SourceState(
                    spec=source,
                    total_count=total_count,
                    latest=latest,
                    candidates=candidates,
                    truncated_by_limit=total_count > len(candidates),
                )
            )
            all_candidates.extend(candidates)
        module_states.append(
            _ModuleState(
                spec=module,
                total_count=sum(source.total_count for source in source_states),
                latest=_latest_value(module_latest_values),
                sources=source_states,
            )
        )
    return module_states, all_candidates


def _limits() -> dict[str, int]:
    return {"entries_per_source": ENTRIES_PER_SOURCE, "max_bytes": MAX_BYTES}


def module_catalog(conn) -> dict[str, Any]:
    modules = []
    for module in MODULES:
        total_count = 0
        latest_values: list[str] = []
        for source in module.sources:
            count, latest, _ = _read_source(
                conn,
                source,
                module_index=0,
                source_index=0,
                include_records=False,
            )
            total_count += count
            if latest:
                latest_values.append(latest)
        modules.append({
            "id": module.id,
            "label": module.label,
            "description": module.description,
            "count": total_count,
            "latest": _latest_value(latest_values),
        })
    return {"modules": modules, "limits": _limits()}


def _drop_order(candidates: list[_Candidate]) -> list[_Candidate]:
    return sorted(
        candidates,
        key=lambda candidate: (
            _timestamp_key(candidate.timestamp),
            -candidate.record_index,
            candidate.module_index,
            candidate.source_index,
        ),
    )


def _render(
    module_states: list[_ModuleState],
    dropped_keys: set[tuple[int, int, int]],
    generated_at: str,
    max_bytes: int,
) -> tuple[str, list[dict[str, Any]], int, bool, int]:
    payload_modules = []
    metadata_modules = []
    redacted_count = 0
    top_truncated = False

    for module_index, module_state in enumerate(module_states):
        module_sources = []
        included_count = 0
        module_truncated = False
        for source_index, source_state in enumerate(module_state.sources):
            kept_records = []
            for candidate in source_state.candidates:
                key = (module_index, source_index, candidate.record_index)
                if key in dropped_keys:
                    continue
                kept_records.append(candidate.record)
                redacted_count += candidate.redacted_count
            source_truncated = source_state.truncated_by_limit or len(kept_records) < len(source_state.candidates)
            module_truncated = module_truncated or source_truncated
            included_count += len(kept_records)
            module_sources.append({"table": source_state.spec.table, "records": kept_records})
        top_truncated = top_truncated or module_truncated
        payload_modules.append({
            "id": module_state.spec.id,
            "label": module_state.spec.label,
            "description": module_state.spec.description,
            "total_count": module_state.total_count,
            "included_count": included_count,
            "truncated": module_truncated,
            "sources": module_sources,
        })
        metadata_modules.append({
            "id": module_state.spec.id,
            "label": module_state.spec.label,
            "description": module_state.spec.description,
            "total_count": module_state.total_count,
            "included_count": included_count,
            "latest": module_state.latest,
            "truncated": module_truncated,
        })

    payload = {
        "format": "flowpilot-masked-logs-v1",
        "generated_at": generated_at,
        "limits": {"entries_per_source": ENTRIES_PER_SOURCE, "max_bytes": max_bytes},
        "truncated": top_truncated,
        "modules": payload_modules,
    }
    json_text = json.dumps(payload, ensure_ascii=False, indent=2)
    return json_text, metadata_modules, redacted_count, top_truncated, len(json_text.encode("utf-8"))


def build_masked_logs(
    conn,
    module_ids: list[str] | tuple[str, ...],
    *,
    max_bytes: int | None = None,
) -> dict[str, Any]:
    modules = _selected_modules(module_ids)
    max_bytes = MAX_BYTES if max_bytes is None else max_bytes
    generated_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    module_states, all_candidates = _collect(conn, modules)
    drop_order = _drop_order(all_candidates)

    def render(drop_count: int):
        dropped_keys = {
            (candidate.module_index, candidate.source_index, candidate.record_index)
            for candidate in drop_order[:drop_count]
        }
        return _render(module_states, dropped_keys, generated_at, max_bytes)

    json_text, module_metadata, redacted_count, truncated, size_bytes = render(0)
    if size_bytes > max_bytes and all_candidates:
        lower = 1
        upper = len(all_candidates)
        while lower < upper:
            middle = (lower + upper) // 2
            _, _, _, _, candidate_size = render(middle)
            if candidate_size <= max_bytes:
                upper = middle
            else:
                lower = middle + 1
        json_text, module_metadata, redacted_count, truncated, size_bytes = render(lower)

    return {
        "modules": module_metadata,
        "redacted_count": redacted_count,
        "size_bytes": size_bytes,
        "truncated": truncated,
        "generated_at": generated_at,
        "json_text": json_text,
    }


def register(router: APIRouter, connect):
    @router.get("/maintenance/logs/modules")
    def logs_modules():
        with connect() as conn:
            return module_catalog(conn)

    @router.post("/maintenance/logs/preview")
    def logs_preview(body: LogExportRequest):
        with connect() as conn:
            return build_masked_logs(conn, body.modules)

    @router.post("/maintenance/logs/export")
    def logs_export(body: LogExportRequest):
        with connect() as conn:
            result = build_masked_logs(conn, body.modules)
        generated = datetime.fromisoformat(result["generated_at"].replace("Z", "+00:00"))
        stamp = generated.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        headers = {
            "Content-Disposition": f'attachment; filename="flowpilot-masked-logs-{stamp}.json"'
        }
        return Response(
            content=result["json_text"],
            media_type="application/json",
            headers=headers,
        )
