from __future__ import annotations

import functools
import os
import sqlite3
from contextlib import contextmanager
from typing import Any, Callable

DEFAULT_OPERATION = "访问 FlowPilot 数据库"
BUSY_TIMEOUT_ENV = "FLOWPILOT_SQLITE_TIMEOUT_MS"
DEFAULT_BUSY_TIMEOUT_MS = 5000
MAX_BUSY_TIMEOUT_MS = 30000

_BUSY_BASE_CODES = {
    getattr(sqlite3, "SQLITE_BUSY", 5),
    getattr(sqlite3, "SQLITE_LOCKED", 6),
}


class SQLiteBusyTimeout(sqlite3.OperationalError):
    """SQLite 锁等待超时，保留具体操作和等待毫秒数。"""

    def __init__(self, operation: str, wait_ms: int, original: BaseException):
        original_message = str(original) or "database is locked"
        super().__init__(
            f"{operation}：SQLite 数据库锁等待超时（等待 {wait_ms}ms）：{original_message}"
        )
        self.operation = operation
        self.wait_ms = int(wait_ms)
        self.original_message = original_message
        code = getattr(original, "sqlite_errorcode", None)
        name = getattr(original, "sqlite_errorname", None)
        if code is not None:
            self.sqlite_errorcode = code
        else:
            self.sqlite_errorcode = getattr(sqlite3, "SQLITE_BUSY", 5)
        if name:
            self.sqlite_errorname = name


def _parse_timeout_ms(value: Any, default: int) -> int:
    if value is None or isinstance(value, bool):
        return default
    try:
        parsed = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default
    if parsed < 0:
        return default
    return min(parsed, MAX_BUSY_TIMEOUT_MS)


def busy_timeout_ms() -> int:
    return _parse_timeout_ms(
        os.environ.get(BUSY_TIMEOUT_ENV),
        DEFAULT_BUSY_TIMEOUT_MS,
    )


def _resolve_timeout_ms(timeout_ms: int | None) -> int:
    if timeout_ms is None:
        return busy_timeout_ms()
    return _parse_timeout_ms(timeout_ms, busy_timeout_ms())


def _connection_timeout_ms(conn: Any) -> int:
    value = getattr(conn, "_flowpilot_wait_ms", None)
    if value is None:
        return busy_timeout_ms()
    try:
        return int(value)
    except (TypeError, ValueError):
        return busy_timeout_ms()


def _is_busy_error(error: BaseException) -> bool:
    if isinstance(error, SQLiteBusyTimeout):
        return True
    code = getattr(error, "sqlite_errorcode", None)
    if code is not None:
        try:
            if (int(code) & 0xFF) in _BUSY_BASE_CODES:
                return True
        except (TypeError, ValueError):
            pass
    message = str(error).lower()
    return any(
        token in message
        for token in (
            "database is locked",
            "database table is locked",
            "database schema is locked",
            "database is busy",
        )
    )


def _translate_busy_error(
    error: BaseException,
    operation: str,
    wait_ms: int,
) -> BaseException:
    if isinstance(error, SQLiteBusyTimeout) or not _is_busy_error(error):
        return error
    return SQLiteBusyTimeout(operation, wait_ms, error)


class FlowPilotCursor(sqlite3.Cursor):
    def _flowpilot_execute(self, method_name: str, *args, **kwargs):
        connection = self.connection
        operation = getattr(connection, "_flowpilot_operation", DEFAULT_OPERATION)
        wait_ms = _connection_timeout_ms(connection)
        try:
            return getattr(sqlite3.Cursor, method_name)(self, *args, **kwargs)
        except sqlite3.OperationalError as error:
            translated = _translate_busy_error(error, operation, wait_ms)
            if translated is error:
                raise
            raise translated from error

    def execute(self, *args, **kwargs):
        return self._flowpilot_execute("execute", *args, **kwargs)

    def executemany(self, *args, **kwargs):
        return self._flowpilot_execute("executemany", *args, **kwargs)

    def executescript(self, *args, **kwargs):
        return self._flowpilot_execute("executescript", *args, **kwargs)


class FlowPilotConnection(sqlite3.Connection):
    def __init__(
        self,
        *args,
        _flowpilot_operation: str = DEFAULT_OPERATION,
        _flowpilot_wait_ms: int | None = None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self._flowpilot_operation = _flowpilot_operation
        self._flowpilot_wait_ms = _flowpilot_wait_ms

    def _flowpilot_run(self, action: Callable[[], Any]):
        operation = getattr(self, "_flowpilot_operation", DEFAULT_OPERATION)
        wait_ms = _connection_timeout_ms(self)
        try:
            return action()
        except sqlite3.OperationalError as error:
            translated = _translate_busy_error(error, operation, wait_ms)
            if translated is error:
                raise
            raise translated from error

    def execute(self, *args, **kwargs):
        return self.cursor().execute(*args, **kwargs)

    def executemany(self, *args, **kwargs):
        return self.cursor().executemany(*args, **kwargs)

    def executescript(self, *args, **kwargs):
        return self.cursor().executescript(*args, **kwargs)

    def cursor(self, factory=None):
        if factory is None:
            factory = FlowPilotCursor
        return super().cursor(factory)

    def commit(self):
        return self._flowpilot_run(lambda: sqlite3.Connection.commit(self))

    def __exit__(self, exc_type, exc_value, traceback):
        if exc_type is None:
            self.commit()
        else:
            try:
                sqlite3.Connection.rollback(self)
            except sqlite3.Error:
                pass
        return False


def connect(
    database,
    *,
    operation: str = DEFAULT_OPERATION,
    row_factory: bool | Callable = True,
    timeout_ms: int | None = None,
    check_same_thread: bool = True,
    uri: bool = False,
) -> FlowPilotConnection:
    wait_ms = _resolve_timeout_ms(timeout_ms)
    label = str(operation or DEFAULT_OPERATION)
    factory = functools.partial(
        FlowPilotConnection,
        _flowpilot_operation=label,
        _flowpilot_wait_ms=wait_ms,
    )
    connection = sqlite3.connect(
        os.fspath(database),
        timeout=wait_ms / 1000.0,
        check_same_thread=check_same_thread,
        uri=uri,
        factory=factory,
    )
    try:
        if row_factory is True:
            connection.row_factory = sqlite3.Row
        elif row_factory:
            connection.row_factory = row_factory
        connection.execute(f"PRAGMA busy_timeout = {int(wait_ms)}")
        connection.execute("PRAGMA foreign_keys = ON")
    except BaseException:
        connection.close()
        raise
    return connection


def _run_with_operation(conn: Any, operation: str, action: Callable[[], Any]):
    label = str(operation or DEFAULT_OPERATION)
    wait_ms = _connection_timeout_ms(conn)
    had_attr = hasattr(conn, "_flowpilot_operation")
    previous = getattr(conn, "_flowpilot_operation", None)
    if had_attr:
        try:
            conn._flowpilot_operation = label
        except Exception:
            pass
    try:
        return action()
    except sqlite3.OperationalError as error:
        translated = _translate_busy_error(error, label, wait_ms)
        if translated is error:
            raise
        raise translated from error
    finally:
        if had_attr:
            try:
                conn._flowpilot_operation = previous
            except Exception:
                pass


def release_write_transaction(conn: Any, operation: str = DEFAULT_OPERATION) -> bool:
    if conn is None:
        return False
    if not getattr(conn, "in_transaction", False):
        return False
    _run_with_operation(conn, operation, conn.commit)
    return True


@contextmanager
def short_transaction(
    conn: Any,
    operation: str = DEFAULT_OPERATION,
    *,
    immediate: bool = False,
):
    if conn is None:
        raise ValueError("short_transaction 需要有效的 SQLite 连接。")
    label = str(operation or DEFAULT_OPERATION)
    if getattr(conn, "in_transaction", False):
        _run_with_operation(conn, f"{label}（提交前置事务）", conn.commit)
    begin_sql = "BEGIN IMMEDIATE" if immediate else "BEGIN"
    _run_with_operation(conn, label, lambda: conn.execute(begin_sql))
    try:
        yield conn
    except BaseException:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise
    else:
        try:
            _run_with_operation(conn, label, conn.commit)
        except BaseException:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            raise
