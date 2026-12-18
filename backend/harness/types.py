from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class HarnessEvent:
    id: str
    kind: str  # "text", "tool_call", "tool_result", "command", "file_change", "progress", "error", "status"
    actor: str  # "main_agent" or "sub_agent"
    agent_id: str
    task_id: str = ""
    turn_message_id: str = ""
    title: str = ""
    detail: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    created: str = field(default_factory=now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "actor": self.actor,
            "agent_id": self.agent_id,
            "task_id": self.task_id,
            "turn_message_id": self.turn_message_id,
            "title": self.title,
            "detail": self.detail,
            "data": self.data,
            "created": self.created,
        }


@dataclass
class HarnessResult:
    ok: bool
    text: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    commands: list[dict[str, Any]] = field(default_factory=list)
    file_changes: list[dict[str, Any]] = field(default_factory=list)
    status: str = "done"  # "done" / "failed" / "cancelled"
    exit_code: int | None = 0
    error: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "text": self.text,
            "events": self.events,
            "tool_calls": self.tool_calls,
            "commands": self.commands,
            "file_changes": self.file_changes,
            "status": self.status,
            "exit_code": self.exit_code,
            "error": self.error,
            "metadata": self.metadata,
        }
