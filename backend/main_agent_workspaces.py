"""Background worktree calibration for main-agent session summaries."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading
import time

import repositories


_STATE_LOCK = threading.Lock()
_SERVICES: dict[object, "_CalibrationService"] = {}
_WAKE = threading.Event()
_WORKER: threading.Thread | None = None
_DEBOUNCE_SECONDS = 0.08


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _path_key(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return os.path.normcase(os.path.abspath(text))


def _context(value: object) -> dict:
    if isinstance(value, dict):
        source = value
    else:
        try:
            source = json.loads(str(value or "{}"))
        except (TypeError, json.JSONDecodeError):
            source = {}
    return source if isinstance(source, dict) else {}


def _workspace(context: dict) -> dict:
    value = context.get("workspace")
    return value if isinstance(value, dict) else {}


def calibration_signature(rows) -> tuple:
    records = []
    for raw in rows:
        row = dict(raw)
        context = _context(row.get("context_json"))
        if row.get("archived_at") or context.get("released_at"):
            continue
        workspace = _workspace(context)
        records.append((
            str(row.get("id") or ""),
            str(row.get("requirement_id") or ""),
            _path_key(row.get("repo_root")),
            _path_key(row.get("worktree_path")),
            str(row.get("branch") or ""),
            _path_key(workspace.get("git_dir")),
        ))
    return tuple(sorted(records))


def _read_git_dir(path: Path) -> Path | None:
    dotgit = path / ".git"
    try:
        if dotgit.is_dir():
            return dotgit.resolve()
        if not dotgit.is_file():
            return None
        text = dotgit.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if not text.lower().startswith("gitdir:"):
        return None
    value = text.split(":", 1)[1].strip()
    if not value:
        return None
    target = Path(value)
    if not target.is_absolute():
        target = path / target
    try:
        return target.resolve()
    except OSError:
        return None


def _head_branch(git_dir: Path | None) -> str:
    if not git_dir:
        return ""
    try:
        text = (git_dir / "HEAD").read_text(
            encoding="utf-8", errors="replace",
        ).strip()
    except OSError:
        return ""
    prefix = "ref: refs/heads/"
    return text[len(prefix):].strip() if text.startswith(prefix) else ""


def _common_git_dir(root: Path) -> Path | None:
    git_dir = _read_git_dir(root)
    if not git_dir:
        return None
    if git_dir.parent.name.lower() == "worktrees":
        return git_dir.parent.parent
    return git_dir


def _belongs_to_repository(git_dir: Path | None, common_dir: Path | None) -> bool:
    if not git_dir or not common_dir:
        return False
    try:
        resolved = git_dir.resolve()
        common = common_dir.resolve()
    except OSError:
        return False
    return resolved == common or (
        resolved.parent.name.lower() == "worktrees"
        and resolved.parent.parent == common
    )


def _snapshot(path: Path, branch: str = "", common_dir: Path | None = None) -> dict | None:
    try:
        resolved = path.resolve()
    except OSError:
        return None
    if not resolved.is_dir():
        return None
    git_dir = _read_git_dir(resolved)
    if not git_dir or not _belongs_to_repository(git_dir, common_dir):
        return None
    branch = str(branch or "").strip()
    if branch.startswith("refs/heads/"):
        branch = branch[len("refs/heads/"):]
    if not branch:
        branch = _head_branch(git_dir)
    if not branch:
        return None
    return {
        "path": resolved,
        "branch": branch,
        "git_dir": git_dir,
    }


def _parse_worktree_list(output: str) -> list[dict]:
    entries: list[dict] = []
    current: dict = {}
    for line in output.splitlines():
        if not line.strip():
            if current.get("path"):
                entries.append(current)
            current = {}
            continue
        if line.startswith("worktree "):
            if current.get("path"):
                entries.append(current)
            current = {"path": line[9:].strip(), "branch": ""}
        elif line.startswith("branch ") and current:
            current["branch"] = line[7:].strip()
    if current.get("path"):
        entries.append(current)
    return entries


def _repo_candidates(root: Path, agents: list[dict]) -> tuple[dict[str, dict], str]:
    common_dir = _common_git_dir(root)
    candidates: dict[str, dict] = {}
    error = ""
    try:
        output = repositories._git(
            root, "worktree", "list", "--porcelain",
        ).decode("utf-8", "replace")
        for entry in _parse_worktree_list(output):
            snapshot = _snapshot(
                Path(entry["path"]), entry.get("branch") or "", common_dir,
            )
            if snapshot:
                candidates[_path_key(snapshot["path"])] = snapshot
    except Exception as exc:
        error = str(exc) or type(exc).__name__

    parents = {
        Path(str(agent.get("worktree_path") or "")).parent
        for agent in agents
        if str(agent.get("worktree_path") or "").strip()
    }
    for parent in parents:
        try:
            children = list(parent.iterdir())
        except OSError:
            continue
        for child in children:
            key = _path_key(child)
            if key in candidates or not child.is_dir():
                continue
            snapshot = _snapshot(child, common_dir=common_dir)
            if snapshot:
                candidates[key] = snapshot
    return candidates, error


def _occupied_by_other(
    path: str,
    agent_id: str,
    requirement_id: str,
    agent_owners: dict[str, set[str]],
    requirement_owners: dict[str, set[str]],
) -> bool:
    key = _path_key(path)
    return any(owner != agent_id for owner in agent_owners.get(key, set())) or any(
        owner != requirement_id for owner in requirement_owners.get(key, set())
    )


def _choose_workspace(
    row: dict,
    context: dict,
    candidates: dict[str, dict],
    agent_owners: dict[str, set[str]],
    requirement_owners: dict[str, set[str]],
) -> dict | None:
    current = candidates.get(_path_key(row.get("worktree_path")))
    if current:
        return current

    available = [
        candidate for candidate in candidates.values()
        if not _occupied_by_other(
            str(candidate["path"]),
            str(row.get("id") or ""),
            str(row.get("requirement_id") or ""),
            agent_owners,
            requirement_owners,
        )
    ]
    expected_git_dir = _path_key(_workspace(context).get("git_dir"))
    if expected_git_dir:
        identity = [
            candidate for candidate in available
            if _path_key(candidate["git_dir"]) == expected_git_dir
        ]
        if len(identity) == 1:
            return identity[0]
    branch = str(row.get("branch") or "")
    branch_matches = [
        candidate for candidate in available if candidate["branch"] == branch
    ]
    return branch_matches[0] if len(branch_matches) == 1 else None


def _apply_plans(conn, plans: list[dict]) -> int:
    updated = 0
    timestamp = _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        for plan in plans:
            row = conn.execute(
                "SELECT * FROM wb_main_agent WHERE id=?",
                (plan["id"],),
            ).fetchone()
            if not row or row["archived_at"]:
                continue
            current = dict(row)
            context = _context(current.get("context_json"))
            workspace = _workspace(context)
            if context.get("released_at"):
                continue
            if (
                str(current.get("worktree_path") or "") != plan["original_path"]
                or str(current.get("branch") or "") != plan["original_branch"]
                or str(workspace.get("git_dir") or "") != plan["original_git_dir"]
            ):
                continue

            live = plan["live"]
            target_path = str(live["path"]) if live else str(current.get("worktree_path") or "")
            target_branch = str(live["branch"]) if live else str(current.get("branch") or "")
            if live:
                workspace.update({
                    "repo_root": plan["repo_root"],
                    "worktree_path": target_path,
                    "branch": target_branch,
                    "git_dir": str(live["git_dir"]),
                })
            workspace.update({
                "exists": bool(live),
                "status": "ok" if live else ("error" if plan["error"] else "missing"),
                "error": "" if live else plan["error"],
                "checked_at": timestamp,
                "exists_for_path": target_path,
                "exists_for_branch": target_branch,
            })
            context["workspace"] = workspace
            encoded = json.dumps(context, ensure_ascii=False, sort_keys=True)
            changed = (
                encoded != str(current.get("context_json") or '{}')
                or target_path != str(current.get("worktree_path") or "")
                or target_branch != str(current.get("branch") or "")
            )
            if changed:
                conn.execute(
                    """
                    UPDATE wb_main_agent
                    SET worktree_path=?, branch=?, context_json=?
                    WHERE id=? AND archived_at=''
                    """,
                    (target_path, target_branch, encoded, plan["id"]),
                )
                updated += 1

            if live and current.get("requirement_id"):
                conn.execute(
                    """
                    UPDATE requirement
                    SET branch=?, worktree=?, updated=?
                    WHERE id=? AND (branch<>? OR worktree<>?)
                    """,
                    (
                        target_branch,
                        target_path,
                        timestamp,
                        current["requirement_id"],
                        target_branch,
                        target_path,
                    ),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return updated


def calibrate_database(connect) -> tuple[dict, tuple]:
    with connect() as conn:
        rows = [
            dict(row) for row in conn.execute(
                "SELECT * FROM wb_main_agent WHERE archived_at=''"
            ).fetchall()
        ]
        requirements = conn.execute(
            "SELECT id, branch, worktree FROM requirement"
        ).fetchall()

    signature = calibration_signature(rows)
    agent_owners: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        path = str(row.get("worktree_path") or "")
        if path:
            agent_owners[_path_key(path)].add(str(row.get("id") or ""))
    requirement_owners: dict[str, set[str]] = defaultdict(set)
    for requirement in requirements:
        path = str(requirement["worktree"] or "")
        if path:
            requirement_owners[_path_key(path)].add(str(requirement["id"] or ""))

    groups: dict[str, tuple[Path, list[dict]]] = {}
    for row in rows:
        context = _context(row.get("context_json"))
        if context.get("released_at"):
            continue
        root_text = str(row.get("repo_root") or "").strip()
        if not root_text:
            continue
        root = Path(root_text).resolve()
        groups.setdefault(_path_key(root), (root, []))[1].append(row)

    plans: list[dict] = []
    for root, agents in groups.values():
        candidates, error = _repo_candidates(root, agents)
        for row in agents:
            context = _context(row.get("context_json"))
            workspace = _workspace(context)
            plans.append({
                "id": str(row.get("id") or ""),
                "original_path": str(row.get("worktree_path") or ""),
                "original_branch": str(row.get("branch") or ""),
                "original_git_dir": str(workspace.get("git_dir") or ""),
                "repo_root": str(root),
                "live": _choose_workspace(
                    row, context, candidates, agent_owners, requirement_owners,
                ),
                "error": error,
            })

    updated = 0
    if plans:
        with connect() as conn:
            updated = _apply_plans(conn, plans)
    return {
        "agents": len(rows),
        "repositories": len(groups),
        "updated": updated,
    }, signature


class _CalibrationService:
    def __init__(self, connect):
        self.connect = connect
        self.lock = threading.Lock()
        self.idle = threading.Condition(self.lock)
        self.desired = None
        self.completed = None
        self.in_flight = False
        self.last_stats: dict = {}

    def request(self, signature: tuple) -> bool:
        with self.lock:
            if signature == self.desired or (
                not self.in_flight and signature == self.completed
            ):
                return False
            self.desired = signature
            return True

    def run_pending(self) -> bool:
        with self.lock:
            target = self.desired
            if target is None or target == self.completed:
                self.idle.notify_all()
                return False
            self.in_flight = True
        try:
            stats, completed = calibrate_database(self.connect)
        except Exception as exc:
            stats = {"error": str(exc) or type(exc).__name__}
            completed = target
        with self.lock:
            self.last_stats = stats
            self.completed = completed
            self.in_flight = False
            if self.desired == target:
                self.desired = completed
            self.idle.notify_all()
            return self.desired != self.completed

    def wait(self, timeout: float) -> bool:
        with self.lock:
            return self.idle.wait_for(
                lambda: not self.in_flight and self.desired == self.completed,
                timeout=timeout,
            )


def _service_for(connect) -> _CalibrationService:
    with _STATE_LOCK:
        service = _SERVICES.get(connect)
        if service is None:
            service = _CalibrationService(connect)
            _SERVICES[connect] = service
        return service


def _worker_loop() -> None:
    while True:
        _WAKE.wait()
        _WAKE.clear()
        time.sleep(_DEBOUNCE_SECONDS)
        while True:
            with _STATE_LOCK:
                services = tuple(_SERVICES.values())
            if not any(service.run_pending() for service in services):
                break


def _ensure_worker() -> None:
    global _WORKER
    with _STATE_LOCK:
        if _WORKER and _WORKER.is_alive():
            return
        _WORKER = threading.Thread(
            target=_worker_loop,
            name="flowpilot-main-agent-workspaces",
            daemon=True,
        )
        _WORKER.start()


def request_calibration(connect, rows) -> bool:
    signature = calibration_signature(rows)
    if not signature:
        return False
    service = _service_for(connect)
    if not service.request(signature):
        return False
    _ensure_worker()
    _WAKE.set()
    return True


def wait_for_calibration(connect, timeout: float = 5.0) -> bool:
    service = _service_for(connect)
    return service.wait(timeout)


def calibration_stats(connect) -> dict:
    return dict(_service_for(connect).last_stats)
