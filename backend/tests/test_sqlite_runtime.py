import sqlite3

import pytest

import sqlite_runtime


def test_busy_timeout_is_explicit_and_bounded(monkeypatch):
    monkeypatch.setenv("FLOWPILOT_SQLITE_TIMEOUT_MS", "1234")
    assert sqlite_runtime.busy_timeout_ms() == 1234

    monkeypatch.setenv("FLOWPILOT_SQLITE_TIMEOUT_MS", "999999")
    assert sqlite_runtime.busy_timeout_ms() == sqlite_runtime.MAX_BUSY_TIMEOUT_MS

    monkeypatch.setenv("FLOWPILOT_SQLITE_TIMEOUT_MS", "not-a-number")
    assert sqlite_runtime.busy_timeout_ms() == sqlite_runtime.DEFAULT_BUSY_TIMEOUT_MS


def test_short_transaction_commits_and_rolls_back(tmp_path):
    database = tmp_path / "runtime.sqlite3"
    conn = sqlite_runtime.connect(database)
    conn.execute("CREATE TABLE item(id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
    conn.commit()

    with sqlite_runtime.short_transaction(conn, "写入测试记录"):
        conn.execute("INSERT INTO item VALUES(1, 'committed')")
    with sqlite_runtime.connect(database) as observer:
        assert observer.execute("SELECT name FROM item WHERE id=1").fetchone()[0] == "committed"

    with pytest.raises(RuntimeError, match="rollback"):
        with sqlite_runtime.short_transaction(conn, "回滚测试记录"):
            conn.execute("INSERT INTO item VALUES(2, 'rolled-back')")
            raise RuntimeError("rollback")
    assert conn.execute("SELECT COUNT(*) FROM item WHERE id=2").fetchone()[0] == 0


def test_release_write_transaction_commits_pending_write(tmp_path):
    conn = sqlite_runtime.connect(tmp_path / "release.sqlite3")
    conn.execute("CREATE TABLE item(id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.execute("INSERT INTO item VALUES(1)")
    assert conn.in_transaction is True

    assert sqlite_runtime.release_write_transaction(conn, "提交短事务") is True
    assert conn.in_transaction is False

    with sqlite_runtime.connect(tmp_path / "release.sqlite3") as observer:
        assert observer.execute("SELECT id FROM item").fetchone()[0] == 1


def test_busy_timeout_reports_operation_and_wait(tmp_path):
    database = tmp_path / "busy.sqlite3"
    reader = sqlite_runtime.connect(
        database,
        operation="保存主 Agent 消息",
        timeout_ms=60,
    )
    reader.execute("PRAGMA journal_mode=WAL")
    reader.execute("CREATE TABLE message(id INTEGER PRIMARY KEY, body TEXT)")
    reader.commit()

    blocker = sqlite3.connect(database, timeout=0.1)
    blocker.execute("BEGIN IMMEDIATE")
    blocker.execute("INSERT INTO message VALUES(1, 'held')")
    try:
        with pytest.raises(sqlite_runtime.SQLiteBusyTimeout) as raised:
            reader.execute("INSERT INTO message VALUES(2, 'blocked')")
    finally:
        blocker.rollback()
        blocker.close()

    error = raised.value
    assert error.operation == "保存主 Agent 消息"
    assert error.wait_ms == 60
    assert "60ms" in str(error)
    assert "database is locked" in str(error)
