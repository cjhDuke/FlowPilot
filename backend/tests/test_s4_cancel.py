import os
import time
import sys
import subprocess
import sqlite3
import pytest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import scheduler

@pytest.fixture
def test_db(tmp_path):
    db = tmp_path / "test_flowpilot.sqlite3"
    return db

@pytest.fixture
def sched(test_db):
    executor = ThreadPoolExecutor(max_workers=4)
    s = scheduler.WorkbenchScheduler(test_db, executor, "test_lease")
    yield s
    executor.shutdown(wait=False)

def test_cancel_queued_dispatch(sched, test_db):
    # To keep item in queued state, we can add an exclusive write blocker on repo_1 first
    sched.enqueue(
        kind="task",
        item_id="blocker",
        repository_id="repo_1",
        runner=lambda: time.sleep(3),
        exclusive_write=True,
        summary="Blocker"
    )
    time.sleep(0.1)

    # Second exclusive write task on repo_1 will be queued because repo_1 has an active exclusive write task
    res = sched.enqueue(
        kind="task",
        item_id="task_1",
        repository_id="repo_1",
        runner=lambda: None,
        exclusive_write=True,
        summary="Test Queued Cancel"
    )
    assert res["status"] == "queued"

    # Request cancel on queued task
    cancelled = sched.request_cancel("task", "task_1")
    assert cancelled["status"] == "stopped_dispatch"
    assert cancelled["wait_reason"] == "已停止派发"

def test_cancel_running_process(sched, test_db):
    import subprocess
    proc_ref = {}
    queue_id_ref = {}

    def runner_with_proc():
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        proc_ref["p"] = p
        sched.register_process(queue_id_ref["id"], pid=p.pid, proc=p, reliable=True)
        p.wait()

    res = sched.enqueue(
        kind="task",
        item_id="task_run_1",
        repository_id="repo_2",
        runner=runner_with_proc,
        exclusive_write=True,
        summary="Test Running Cancel"
    )
    queue_id_ref["id"] = res["id"]

    # Wait for running status
    time.sleep(0.4)
    with sqlite3.connect(test_db) as conn:
        row = conn.execute("SELECT status FROM wb_queue WHERE id=?", (res["id"],)).fetchone()
        assert row[0] == "running"

    # Request cancel
    canceled_res = sched.request_cancel("task", "task_run_1")
    assert canceled_res["status"] == "cancelled"

    if "p" in proc_ref:
        assert proc_ref["p"].poll() is not None

def test_cancel_uncertain_exclusive_write_block(sched, test_db):
    def runner_unreliable():
        time.sleep(10)

    res = sched.enqueue(
        kind="task",
        item_id="task_unreliable",
        repository_id="repo_3",
        runner=runner_unreliable,
        exclusive_write=True,
        cancel_reliable=False,
        summary="Test Unreliable Cancel"
    )

    time.sleep(0.4)
    canceled_res = sched.request_cancel("task", "task_unreliable")
    assert canceled_res["status"] == "cancel_uncertain"
    assert "不支持可靠取消" in canceled_res["error"]

    run_called = []
    res2 = sched.enqueue(
        kind="task",
        item_id="task_blocked",
        repository_id="repo_3",
        runner=lambda: run_called.append(True),
        exclusive_write=True,
        summary="Test Blocked Task"
    )
    time.sleep(0.4)
    assert not run_called
    with sqlite3.connect(test_db) as conn:
        row = conn.execute("SELECT wait_reason FROM wb_queue WHERE id=?", (res2["id"],)).fetchone()
        assert "无法确认停止的写任务" in row[0]


def test_dead_uncertain_process_releases_blocked_task(sched, test_db):
    old_process = subprocess.Popen(
        [sys.executable, "-c", "pass"],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    old_process.wait(timeout=5)
    with sqlite3.connect(test_db) as conn:
        conn.execute(
            """
            INSERT INTO wb_queue (
                id, kind, item_id, repository_id, status, pid, error, created, ended
            ) VALUES (
                'q_old', 'main_agent', 'agent_old', 'repo_dead', 'cancel_uncertain',
                ?, '原任务执行失败；清理失败，无法确认子进程已退出。',
                '2026-01-01T00:00:00Z', '2026-01-01T00:01:00Z'
            )
            """,
            (old_process.pid,),
        )
        conn.commit()

    executed = []
    result = sched.enqueue(
        kind="main_agent",
        item_id="agent_new",
        repository_id="repo_dead",
        runner=lambda: executed.append(True),
        summary="继续主 Agent",
    )
    deadline = time.time() + 5
    while not executed and time.time() < deadline:
        time.sleep(0.05)

    assert executed == [True]
    deadline = time.time() + 5
    while time.time() < deadline:
        with sqlite3.connect(test_db) as conn:
            new_row = conn.execute(
                "SELECT status FROM wb_queue WHERE id=?", (result["id"],)
            ).fetchone()
        if new_row and new_row[0] == "completed":
            break
        time.sleep(0.05)
    with sqlite3.connect(test_db) as conn:
        conn.row_factory = sqlite3.Row
        old_row = conn.execute("SELECT * FROM wb_queue WHERE id='q_old'").fetchone()
        new_row = conn.execute(
            "SELECT status FROM wb_queue WHERE id=?", (result["id"],)
        ).fetchone()
    assert old_row["status"] == "interrupted"
    assert "已确认原进程退出，自动解除同仓库阻塞" in old_row["error"]
    assert old_row["lease"] == ""
    assert new_row["status"] == "completed"


def test_alive_uncertain_process_releases_task_after_exit(sched, test_db):
    old_process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        with sqlite3.connect(test_db) as conn:
            conn.execute(
                """
                INSERT INTO wb_queue (
                    id, kind, item_id, repository_id, status, pid, error, created, ended
                ) VALUES (
                    'q_old_alive', 'main_agent', 'agent_old', 'repo_alive',
                    'cancel_uncertain', ?, '清理失败，无法确认子进程已退出。',
                    '2026-01-01T00:00:00Z', '2026-01-01T00:01:00Z'
                )
                """,
                (old_process.pid,),
            )
            conn.commit()

        executed = []
        result = sched.enqueue(
            kind="main_agent",
            item_id="agent_new",
            repository_id="repo_alive",
            runner=lambda: executed.append(True),
            summary="继续主 Agent",
        )
        time.sleep(0.4)
        assert not executed
        with sqlite3.connect(test_db) as conn:
            row = conn.execute(
                "SELECT status, wait_reason FROM wb_queue WHERE id=?",
                (result["id"],),
            ).fetchone()
        assert row[0] == "queued"
        assert "无法确认停止" in row[1]

        old_process.terminate()
        old_process.wait(timeout=5)
        deadline = time.time() + 5
        while not executed and time.time() < deadline:
            time.sleep(0.05)

        assert executed == [True]
        with sqlite3.connect(test_db) as conn:
            row = conn.execute(
                "SELECT status FROM wb_queue WHERE id='q_old_alive'"
            ).fetchone()
            assert row[0] == "interrupted"
    finally:
        if old_process.poll() is None:
            old_process.terminate()
            old_process.wait(timeout=5)
