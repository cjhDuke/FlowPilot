"""Background polling for the GitHub Issues-backed requirement board."""

from __future__ import annotations

import threading
from datetime import datetime, timezone

import github_pr
import kanban

DEFAULT_INTERVAL_SECONDS = 30.0
DEFAULT_MIN_INTERVAL_SECONDS = 10.0
DEFAULT_MAX_INTERVAL_SECONDS = 3600.0


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _error_message(error):
    detail = getattr(error, "detail", None)
    if isinstance(detail, dict):
        message = detail.get("message") or detail.get("code")
        if message:
            return str(message)
    return str(error).strip() or error.__class__.__name__


def interval_seconds(value, default=DEFAULT_INTERVAL_SECONDS):
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        seconds = default
    if seconds <= 0:
        seconds = default
    return max(DEFAULT_MIN_INTERVAL_SECONDS, min(seconds, DEFAULT_MAX_INTERVAL_SECONDS))


class GithubIssueAutoSync:
    """Pull the active GitHub-backed board on a background timer."""

    def __init__(self, connect, interval=DEFAULT_INTERVAL_SECONDS):
        self.connect = connect
        try:
            seconds = float(interval)
        except (TypeError, ValueError):
            seconds = DEFAULT_INTERVAL_SECONDS
        self.interval = seconds if seconds > 0 else DEFAULT_INTERVAL_SECONDS
        self._stop = threading.Event()
        self._thread = None
        self._state_lock = threading.Lock()
        self._last_attempt = ""
        self._last_success = ""
        self._last_error = ""
        self._last_result = None

    def snapshot(self):
        with self._state_lock:
            return {
                "enabled": self._thread is not None and self._thread.is_alive(),
                "interval_seconds": self.interval,
                "last_attempt": self._last_attempt,
                "last_success": self._last_success,
                "last_error": self._last_error,
                "last_result": dict(self._last_result) if self._last_result else None,
            }

    def sync_once(self):
        with self._state_lock:
            self._last_attempt = _now()
        try:
            result = kanban.sync_github_board(self.connect, require_github=False)
        except Exception as error:
            with self._state_lock:
                self._last_error = _error_message(error)
            return None
        if result is None:
            with self._state_lock:
                self._last_error = ""
            return None
        with self._state_lock:
            self._last_success = result.get("synced") or _now()
            self._last_error = ""
            self._last_result = {
                "repository": result.get("repository", ""),
                "imported": result.get("imported", 0),
                "updated": result.get("updated", 0),
                "unchanged": result.get("unchanged", 0),
                "total": result.get("total", 0),
            }
        return result

    def _run(self):
        while not self._stop.is_set():
            try:
                github_pr.sync_requirement_pr_states(self.connect)
            except Exception:
                pass
            self.sync_once()
            self._stop.wait(self.interval)

    def start(self):
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="flowpilot-github-issue-sync", daemon=True,
        )
        self._thread.start()
        return self

    def stop(self, timeout=5.0):
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout)
        self._thread = None
        return self
