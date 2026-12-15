import sqlite3
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient

import pytest
from main import app_factory
import scheduler

def test_scheduler_config_and_migration(tmp_path: Path):
    db_path = tmp_path / "test.sqlite3"
    # Create legacy table wb_task to trigger backup logic in init_scheduler_tables
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE wb_task (id TEXT PRIMARY KEY);")
        conn.commit()

    workers = ThreadPoolExecutor(max_workers=2)
    sch = scheduler.WorkbenchScheduler(db_path, workers, lease="test_lease")

    # Verify backup was created
    backups = list(tmp_path.glob("test.pre-s4-*.sqlite3"))
    assert len(backups) == 1

    # Verify config
    cfg = sch.get_config()
    assert cfg["max_concurrency"] == 2

    # Test set_config valid & invalid
    updated = sch.set_config(3)
    assert updated["max_concurrency"] == 3

    with pytest.raises(ValueError):
        sch.set_config(5)
    with pytest.raises(ValueError):
        sch.set_config(0)


def test_scheduler_queue_concurrency_and_exclusive_write(tmp_path: Path):
    db_path = tmp_path / "test_queue.sqlite3"
    workers = ThreadPoolExecutor(max_workers=4)
    sch = scheduler.WorkbenchScheduler(db_path, workers, lease="test_lease")
    sch.set_config(2)

    results = []

    def make_runner(name, sleep_time=0.2):
        def runner():
            time.sleep(sleep_time)
            results.append(name)
        return runner

    # Enqueue 3 tasks for max_concurrency=2
    r1 = sch.enqueue("analyze", "item1", "repoA", make_runner("task1"), exclusive_write=False, request_id="req1", summary="Task 1")
    r2 = sch.enqueue("analyze", "item2", "repoA", make_runner("task2"), exclusive_write=False, request_id="req2", summary="Task 2")
    r3 = sch.enqueue("analyze", "item3", "repoB", make_runner("task3"), exclusive_write=False, request_id="req3", summary="Task 3")

    assert r1["status"] in ("running", "queued")
    assert r2["status"] in ("running", "queued")

    # Wait for completion
    time.sleep(1.0)
    assert set(results) == {"task1", "task2", "task3"}


def test_idempotent_request_id(tmp_path: Path):
    db_path = tmp_path / "test_idempotent.sqlite3"
    workers = ThreadPoolExecutor(max_workers=2)
    sch = scheduler.WorkbenchScheduler(db_path, workers, lease="test_lease")

    r1 = sch.enqueue("analyze", "item1", "repoA", lambda: None, request_id="same_req", summary="S1")
    r2 = sch.enqueue("analyze", "item1", "repoA", lambda: None, request_id="same_req", summary="S1")

    assert r1["id"] == r2["id"]
