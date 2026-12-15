import pytest
import sqlite3
import time
import subprocess
import sys
from pathlib import Path
from fastapi.testclient import TestClient

from scheduler import WorkbenchScheduler, init_scheduler_tables, register_recovery_endpoints
from main import create_app


@pytest.fixture
def temp_db(tmp_path):
    db_path = tmp_path / "test_flowpilot.sqlite3"
    init_scheduler_tables(db_path)
    return db_path


def test_reconcile_on_startup_queued_and_exited(temp_db, tmp_path):
    # Insert queued and running tasks with an old lease
    with sqlite3.connect(temp_db) as conn:
        conn.execute("INSERT INTO wb_repo VALUES ('repo_1', ?)", (str(tmp_path),))
        conn.execute(
            """
            INSERT INTO wb_queue (id, kind, item_id, repository_id, status, lease, created)
            VALUES ('q_queued', 'analyze', 'item_q', 'repo_1', 'queued', 'old_lease', '2026-01-01T00:00:00Z')
            """
        )
        # Running task with invalid/exited PID 999999
        conn.execute(
            """
            INSERT INTO wb_queue (id, kind, item_id, repository_id, status, lease, pid, created)
            VALUES ('q_running_dead', 'change', 'item_d', 'repo_1', 'running', 'old_lease', 999999, '2026-01-01T00:00:00Z')
            """
        )
        conn.commit()

    from concurrent.futures import ThreadPoolExecutor
    workers = ThreadPoolExecutor(max_workers=2)
    scheduler = WorkbenchScheduler(temp_db, workers, lease="new_lease")

    with sqlite3.connect(temp_db) as conn:
        conn.row_factory = sqlite3.Row
        q_q = conn.execute("SELECT * FROM wb_queue WHERE id='q_queued'").fetchone()
        assert q_q["status"] == "interrupted"
        assert "排队" in q_q["error"]

        q_d = conn.execute("SELECT * FROM wb_queue WHERE id='q_running_dead'").fetchone()
        assert q_d["status"] == "interrupted"
        assert "原进程已退出" in q_d["error"]
    workers.shutdown(wait=False)


def test_reconcile_on_startup_alive_process(temp_db, tmp_path):
    # Start a dummy Python process that stays alive briefly
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
    pid = proc.pid

    try:
        with sqlite3.connect(temp_db) as conn:
            conn.execute("INSERT INTO wb_repo VALUES ('repo_2', ?)", (str(tmp_path),))
            conn.execute(
                """
                INSERT INTO wb_queue (id, kind, item_id, repository_id, exclusive_write, status, lease, pid, created)
                VALUES ('q_alive', 'change', 'item_live', 'repo_2', 1, 'running', 'old_lease', ?, '2026-01-01T00:00:00Z')
                """,
                (pid,)
            )
            conn.commit()

        from concurrent.futures import ThreadPoolExecutor
        workers = ThreadPoolExecutor(max_workers=2)
        scheduler = WorkbenchScheduler(temp_db, workers, lease="new_lease")

        with sqlite3.connect(temp_db) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM wb_queue WHERE id='q_alive'").fetchone()
            assert row["status"] == "uncertain"
            assert "仍可能存活" in row["error"]

        # Verify new write task for repo_2 is blocked due to exclusive_write uncertainty
        res = scheduler.enqueue(
            kind="change",
            item_id="item_new",
            repository_id="repo_2",
            runner=lambda: None,
            exclusive_write=True
        )
        # Should remain queued with wait_reason blocking write
        with sqlite3.connect(temp_db) as conn:
            conn.row_factory = sqlite3.Row
            q_new = conn.execute("SELECT * FROM wb_queue WHERE id=?", (res["id"],)).fetchone()
            assert q_new["status"] == "queued"
            assert "无法确认停止" in q_new["wait_reason"]

        workers.shutdown(wait=False)
    finally:
        proc.terminate()
        proc.wait()


def test_resolve_and_handoff_endpoints(temp_db, tmp_path):
    app = create_app(temp_db)
    client = TestClient(app, base_url="http://127.0.0.1")
    token = client.get("/api/workbench/session").json()["token"]
    headers = {"Origin": "http://127.0.0.1", "X-Workbench-Token": token}

    with sqlite3.connect(temp_db) as conn:
        conn.execute("INSERT OR IGNORE INTO wb_repo (id, root) VALUES ('repo_h', ?)", (str(tmp_path),))
        conn.execute(
            """
            INSERT INTO wb_queue (id, kind, item_id, repository_id, status, lease, summary, error, created)
            VALUES ('q_interrupted', 'analyze', 'item_analyze_1', 'repo_h', 'interrupted', 'old_lease', 'Analyze goal with Bearer sk-secret-12345 api_key=abc999 C:\\Users\\Alice\\code', 'Interrupted error', '2026-01-01T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO wb_task (id, repository_id, root, goal, acceptance, files, head, digest, status)
            VALUES ('item_analyze_1', 'repo_h', ?, 'Analyze goal with Bearer sk-secret-12345 api_key=abc999 C:\\Users\\Alice\\code', 'Acceptance test', '[]', 'abc123456789', 'dig1', 'interrupted')
            """,
            (str(tmp_path),)
        )
        conn.commit()

    # 1. Test handoff endpoint & sensitive redaction
    resp = client.get("/api/workbench/items/analyze/item_analyze_1/handoff", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "Bearer [REDACTED]" in data["markdown"]
    assert "api_key=[REDACTED]" in data["markdown"]
    assert "C:\\Users\\[REDACTED]" in data["markdown"]

    # 2. Test resolve action 'restart' -> requires confirmation
    resp_res = client.post(
        "/api/workbench/items/analyze/item_analyze_1/resolve",
        headers=headers,
        json={"action": "restart", "note": "please restart"}
    )
    assert resp_res.status_code == 200, resp_res.text
    res_json = resp_res.json()
    assert res_json["requires_confirmation"] is True
    assert res_json["action"] == "restart"

    # 3. Test resolve action 'keep'
    with sqlite3.connect(temp_db) as conn:
        conn.execute("UPDATE wb_queue SET status='interrupted' WHERE id='q_interrupted'")
        conn.commit()

    resp_keep = client.post(
        "/api/workbench/items/analyze/item_analyze_1/resolve",
        headers=headers,
        json={"action": "keep", "note": "keeping output"}
    )
    assert resp_keep.status_code == 200, resp_keep.text
    with sqlite3.connect(temp_db) as conn:
        row = conn.execute("SELECT status FROM wb_queue WHERE id='q_interrupted'").fetchone()
        assert row[0] == "completed"


def test_create_app_registers_all_s4_routes(tmp_path):
    import main
    db = tmp_path / "wired.sqlite3"
    app = main.create_app(db)
    client = TestClient(app, base_url="http://127.0.0.1")

    # Get session token or check authentication
    sess_resp = client.get("/api/workbench/session")
    token = sess_resp.json().get("token")
    headers = {"Origin": "http://127.0.0.1", "X-Workbench-Token": token}

    # Setup test repo and items in db
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT OR IGNORE INTO wb_repo (id, root) VALUES ('repo_wired', ?)", (str(tmp_path),))
        conn.execute(
            """
            INSERT OR IGNORE INTO wb_queue (id, kind, item_id, repository_id, status, lease, created)
            VALUES ('q_wired', 'analyze', 'item_w1', 'repo_wired', 'interrupted', 'some_lease', '2026-01-01T00:00:00Z')
            """
        )
        conn.commit()

    # 1. GET /api/workbench/overview
    r1 = client.get("/api/workbench/overview", headers=headers)
    assert r1.status_code == 200

    # 2. GET /api/workbench/scheduler/config
    r2 = client.get("/api/workbench/scheduler/config", headers=headers)
    assert r2.status_code == 200
    assert "max_concurrency" in r2.json()

    # 3. PUT /api/workbench/scheduler/config
    r3 = client.put("/api/workbench/scheduler/config", json={"max_concurrency": 3}, headers=headers)
    assert r3.status_code == 200
    assert r3.json()["max_concurrency"] == 3

    # 4. GET /api/workbench/items/analyze/item_w1/handoff
    r4 = client.get("/api/workbench/items/analyze/item_w1/handoff", headers=headers)
    assert r4.status_code == 200

    # 5. POST /api/workbench/items/analyze/item_w1/resolve
    r5 = client.post("/api/workbench/items/analyze/item_w1/resolve", json={"action": "keep", "note": "ok"}, headers=headers)
    assert r5.status_code == 200


def test_cleanup_workers(tmp_path):
    pass
