import json
import os
import queue
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

import cli_agents
import main_agents
import process_tree
import runtime_instance
import scheduler
from main import ROOT, create_app


BACKEND = ROOT / "backend"


def _reader_thread(proc):
    lines = queue.Queue()

    def pump():
        try:
            for line in proc.stdout:
                lines.put(line)
        finally:
            lines.put(None)

    thread = threading.Thread(target=pump, daemon=True)
    thread.start()
    return lines


def _wait_for_json_line(lines, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            line = lines.get(timeout=max(0.05, deadline - time.monotonic()))
        except queue.Empty:
            break
        if line is None:
            break
        text = line.strip()
        if text.startswith("{"):
            return json.loads(text)
    raise AssertionError("未在限定时间内收到子进程握手信息")


def _wait_for_url(lines, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            line = lines.get(timeout=max(0.05, deadline - time.monotonic()))
        except queue.Empty:
            break
        if line is None:
            break
        text = line.strip()
        if text.startswith("http://"):
            return text
    raise AssertionError("host.py 未在限定时间内输出访问地址")


def _port_closed(port: int) -> bool:
    with socket.socket() as client:
        client.settimeout(0.5)
        return client.connect_ex(("127.0.0.1", int(port))) != 0


def _wait_dead(pid: int, timeout=8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process_tree.is_process_alive(pid) is False:
            return True
        time.sleep(0.05)
    return False


def test_process_job_kills_descendants_but_not_unrelated_process():
    unrelated = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
    )
    launcher = r"""
import json, subprocess, sys
sys.path.insert(0, sys.argv[1])
import process_tree
process_tree.install_process_job()
child = subprocess.Popen(
    [
        sys.executable, "-c",
        "import subprocess,sys,time; "
        "g=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
        "print(g.pid, flush=True); time.sleep(60)",
    ],
    stdout=subprocess.PIPE,
    text=True,
)
grandchild = int(child.stdout.readline().strip())
print(json.dumps({"child": child.pid, "grandchild": grandchild}), flush=True)
sys.stdin.read()
"""
    proc = subprocess.Popen(
        [sys.executable, "-c", launcher, str(BACKEND)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        info = _wait_for_json_line(_reader_thread(proc), timeout=20)
        assert process_tree.is_process_alive(info["child"]) is True
        proc.kill()
        proc.wait(timeout=8)
        assert _wait_dead(info["child"]), "后端退出后直接子进程仍存活"
        assert _wait_dead(info["grandchild"]), "后端退出后孙进程仍存活"
        assert process_tree.is_process_alive(unrelated.pid) is True
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=5)
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


FAKE_BACKEND = r"""
import json, os, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, sys.argv[1])
import process_tree
import runtime_instance

db_path, token, mode = sys.argv[2], sys.argv[3], sys.argv[4]
process_tree.install_process_job()
instance = runtime_instance.acquire_database_instance(db_path, control_token=token, timeout=3.0)
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
port = 0
stop = threading.Event()
server = None

if mode == "graceful":
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            if self.path == "/api/desktop/shutdown" and self.headers.get("X-FlowPilot-Control") == token:
                stop.set()
                body = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(403)
                self.end_headers()
    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = 0.1
    port = server.server_address[1]

instance.update(port=port)
print(json.dumps({"pid": os.getpid(), "child": child.pid, "port": port}), flush=True)
if server is None:
    time.sleep(60)
else:
    try:
        while not stop.is_set():
            server.handle_request()
    finally:
        server.server_close()
runtime_instance.release_database_instance(instance)
"""


def _start_fake_backend(db_path: Path, token: str, mode: str):
    env = os.environ.copy()
    proc = subprocess.Popen(
        [sys.executable, "-c", FAKE_BACKEND, str(BACKEND), str(db_path), token, mode],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    info = _wait_for_json_line(_reader_thread(proc), timeout=20)
    return proc, info


def test_database_instance_takeover_gracefully_stops_old_backend(tmp_path):
    db_path = tmp_path / "instance.sqlite3"
    proc, info = _start_fake_backend(db_path, "takeover-token", "graceful")
    try:
        proc_old = info["pid"]
        child = info["child"]
        assert process_tree.is_process_alive(proc_old) is True
        with pytest.raises(runtime_instance.DatabaseInstanceBusyError):
            runtime_instance.acquire_database_instance(db_path, timeout=0)
        instance = runtime_instance.acquire_database_instance(
            db_path, allow_takeover=True, timeout=4.0,
        )
        try:
            assert _wait_dead(proc_old), "接管后旧后端仍存活"
            assert _wait_dead(child), "接管后旧后端子进程仍存活"
            assert proc.wait(timeout=5) == 0
            meta = runtime_instance.read_instance_metadata(db_path)
            assert meta and int(meta["pid"]) == os.getpid()
        finally:
            runtime_instance.release_database_instance(instance)
        assert runtime_instance.read_instance_metadata(db_path) is None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_database_instance_takeover_force_kills_unresponsive_backend(tmp_path):
    db_path = tmp_path / "stubborn.sqlite3"
    proc, info = _start_fake_backend(db_path, "stubborn-token", "ignore")
    try:
        old_pid = info["pid"]
        child = info["child"]
        assert process_tree.is_process_alive(old_pid) is True
        started = time.monotonic()
        instance = runtime_instance.acquire_database_instance(
            db_path, allow_takeover=True, timeout=4.0,
        )
        try:
            assert time.monotonic() - started < 12.0
            assert _wait_dead(old_pid, timeout=5), "无响应旧后端未被终止"
            assert _wait_dead(child, timeout=5), "无响应旧后端子进程未被终止"
        finally:
            runtime_instance.release_database_instance(instance)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_host_stdin_close_exits_within_limit_and_releases_port_and_lock(tmp_path):
    db_path = tmp_path / "desktop-smoke.sqlite3"
    env = os.environ.copy()
    env["FLOWPILOT_DB"] = str(db_path)
    env["FLOWPILOT_GITHUB_AUTO_SYNC"] = "0"
    env["FLOWPILOT_DESKTOP_CONTROL_TOKEN"] = "host-smoke-token"
    proc = subprocess.Popen(
        [sys.executable, "-X", "utf8", str(ROOT / "desktop" / "host.py")],
        cwd=ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        url = _wait_for_url(_reader_thread(proc), timeout=40)
        parsed = urlparse(url)
        assert parsed.port
        meta = runtime_instance.read_instance_metadata(db_path)
        assert meta and int(meta["port"]) == int(parsed.port)
        proc.stdin.close()
        assert proc.wait(timeout=10) == 0, "host.py 未在限定时间内退出"
        assert _port_closed(parsed.port), "host.py 退出后端口仍被占用"
        assert runtime_instance.read_instance_metadata(db_path) is None
        instance = runtime_instance.acquire_database_instance(db_path, timeout=1.0)
        runtime_instance.release_database_instance(instance)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_desktop_status_requires_token_and_reports_active_tasks(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOWPILOT_DESKTOP_CONTROL_TOKEN", "status-token")
    monkeypatch.setenv("FLOWPILOT_GITHUB_AUTO_SYNC", "0")
    db_path = tmp_path / "desktop-control.sqlite3"
    app = create_app(db_path)
    shutdown = threading.Event()
    app.state.request_desktop_shutdown = lambda: shutdown.set()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        with app.state.connect() as conn:
            conn.execute(
                """
                INSERT INTO wb_queue (
                    id, kind, item_id, repository_id, status, created, summary
                ) VALUES ('q_demo', 'main_agent', 'agent_demo', 'repo', 'running', '2026-01-01T00:00:00Z', '合成恢复样例')
                """
            )
            conn.commit()
        assert client.get("/api/desktop/status").status_code == 403
        headers = {"X-FlowPilot-Control": "status-token"}
        status = client.get("/api/desktop/status", headers=headers)
        assert status.status_code == 200, status.text
        payload = status.json()
        assert payload["active_count"] >= 1
        assert any(item["item_id"] == "agent_demo" for item in payload["active_tasks"])
        assert client.post("/api/desktop/shutdown").status_code == 403
        assert client.post("/api/desktop/shutdown", headers=headers).status_code == 200
        assert shutdown.wait(3)


def test_scheduler_shutdown_terminates_children_and_releases_queue_rows(tmp_path):
    db_path = tmp_path / "shutdown.sqlite3"
    workers = ThreadPoolExecutor(max_workers=2)
    sch = scheduler.WorkbenchScheduler(db_path, workers, lease="shutdown_lease")
    terminal = []
    sch.set_terminal_callback(
        lambda kind, item_id, queue_id, status, error: terminal.append(
            (kind, item_id, queue_id, status, error)
        )
    )
    child_ref = {}
    started = threading.Event()
    release = threading.Event()

    def runner():
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        child_ref["proc"] = child
        with sch._lock:
            queue_id = next(iter(sch._active_workers))
        sch.register_process(queue_id, pid=child.pid, proc=child, reliable=True)
        started.set()
        release.wait(20)

    result = sch.enqueue(
        kind="main_agent",
        item_id="agent_shutdown",
        repository_id="repo_shutdown",
        runner=runner,
        summary="关闭验收",
    )
    queue_id = result["id"]
    try:
        assert started.wait(8)
        assert sch.shutdown(timeout=1.0) is True
        assert _wait_dead(child_ref["proc"].pid, timeout=5)
        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM wb_queue WHERE id=?", (queue_id,)).fetchone()
        assert row is not None
        assert row["status"] in ("interrupted", "cancelled")
        assert row["lease"] == ""
        assert row["pid"] is None
        assert any(item[2] == queue_id and item[3] in ("interrupted", "cancelled") for item in terminal)
        assert sch.is_queue_active(queue_id) is False
        with pytest.raises(RuntimeError, match="正在关闭"):
            sch.enqueue("main_agent", "late", "repo", lambda: None)
        assert sch.dispatch() == {}
    finally:
        release.set()
        workers.shutdown(wait=False, cancel_futures=True)


def test_scheduler_shutdown_keeps_unstarted_queue_rows(tmp_path):
    db_path = tmp_path / "shutdown-queued.sqlite3"
    workers = ThreadPoolExecutor(max_workers=2)
    sch = scheduler.WorkbenchScheduler(db_path, workers, lease="shutdown_queued")
    sch.set_config(1)
    started = threading.Event()
    release = threading.Event()

    def runner():
        started.set()
        release.wait(20)

    first = sch.enqueue(
        kind="main_agent",
        item_id="agent_running",
        repository_id="repo_one",
        runner=runner,
        exclusive_write=True,
    )
    try:
        assert started.wait(8)
        queued = sch.enqueue(
            kind="main_agent_subtask",
            item_id="task_waiting",
            repository_id="repo_two",
            runner=lambda: None,
        )
        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT status FROM wb_queue WHERE id=?", (queued["id"],),
            ).fetchone()
        assert row["status"] == "queued"

        assert sch.shutdown(timeout=1.0) is True
        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row
            running_row = conn.execute(
                "SELECT status FROM wb_queue WHERE id=?", (first["id"],),
            ).fetchone()
            queued_row = conn.execute(
                "SELECT status FROM wb_queue WHERE id=?", (queued["id"],),
            ).fetchone()
        assert running_row["status"] in ("interrupted", "cancelled")
        assert queued_row["status"] == "queued"
    finally:
        release.set()
        workers.shutdown(wait=False, cancel_futures=True)


def test_app_lifespan_shutdown_kills_running_scheduler_child(tmp_path):
    db_path = tmp_path / "lifespan.sqlite3"
    app = create_app(db_path)
    child_ref = {}
    started = threading.Event()
    release = threading.Event()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        sch = app.state.workbench_scheduler

        def runner():
            child = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(60)"],
            )
            child_ref["proc"] = child
            with sch._lock:
                queue_id = next(iter(sch._active_workers))
            sch.register_process(queue_id, pid=child.pid, proc=child, reliable=True)
            started.set()
            release.wait(20)

        row = sch.enqueue(
            kind="main_agent",
            item_id="agent_lifespan",
            repository_id="repo_lifespan",
            runner=runner,
            summary="生命周期关闭",
        )
        queue_id = row["id"]
        assert started.wait(8)
    try:
        assert _wait_dead(child_ref["proc"].pid, timeout=6)
        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row
            final = conn.execute(
                "SELECT * FROM wb_queue WHERE id=?", (queue_id,),
            ).fetchone()
        assert final["status"] in ("interrupted", "cancelled")
        assert final["lease"] == ""
        assert final["pid"] is None
        with pytest.raises(RuntimeError, match="正在关闭"):
            sch.enqueue("main_agent", "late", "repo_lifespan", lambda: None)
    finally:
        release.set()


def test_reconcile_on_startup_rejects_reused_pid_marker(tmp_path):
    db_path = tmp_path / "pid-identity.sqlite3"
    scheduler.init_scheduler_tables(db_path)
    dummy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        with sqlite3.connect(db_path) as conn:
            conn.execute("INSERT INTO wb_repo VALUES ('repo_1', ?)", (str(tmp_path),))
            conn.execute(
                """
                INSERT INTO wb_queue (
                    id, kind, item_id, repository_id, exclusive_write, status,
                    lease, pid, pid_created, created
                ) VALUES ('q_reused', 'change', 'item_reused', 'repo_1', 1, 'running',
                          'old_lease', ?, 123456789, '2026-01-01T00:00:00Z')
                """,
                (dummy.pid,),
            )
            conn.commit()
        workers = ThreadPoolExecutor(max_workers=1)
        try:
            sch = scheduler.WorkbenchScheduler(db_path, workers, lease="new_lease")
            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute("SELECT * FROM wb_queue WHERE id='q_reused'").fetchone()
            assert row["status"] == "interrupted"
            assert row["lease"] == ""
            assert process_tree.is_process_alive(dummy.pid) is True
        finally:
            workers.shutdown(wait=False)
    finally:
        dummy.terminate()
        dummy.wait(timeout=5)


def _setup_main_agent_client(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_agents, "list_agents", lambda *args, **kwargs: [])
    monkeypatch.setattr(main_agents, "_validate_bound_workspace", lambda requirement: None)
    monkeypatch.setattr(
        main_agents,
        "_validate_selection",
        lambda *args, **kwargs: (
            "cli", "test-cli", "", kwargs.get("turn_reasoning_effort") or "low", "code", "",
        ),
    )
    monkeypatch.setattr(main_agents.harness, "cli_supports_mcp", lambda executor: False)
    database = tmp_path / "main-agent-status.sqlite3"
    client = TestClient(create_app(database), base_url="http://127.0.0.1:8131")
    token = client.get(
        "/api/workbench/session",
        headers={"Origin": "http://127.0.0.1:8131"},
    ).json()["token"]
    client.headers.update({
        "Origin": "http://127.0.0.1:8131",
        "X-Workbench-Token": token,
    })
    with client.app.state.connect() as conn:
        conn.execute(
            """
            INSERT INTO wb_main_agent(
                id, requirement_id, requirement_title, repo_root, branch, worktree_path,
                base_commit, executor_kind, executor_id, status, run_status, last_error,
                queue_id, context_json, created, updated
            ) VALUES('agent','req','恢复继续','{}','main',?,'base','cli','test-cli',
                     'error','failed','服务重启导致任务中断','q_old','{}','','')
            """,
            (str(tmp_path),),
        )
        conn.commit()
    return client


def _wait_detail(client, status, timeout=8):
    deadline = time.monotonic() + timeout
    detail = None
    while time.monotonic() < deadline:
        detail = client.get("/api/workbench/main-agents/agent").json()
        if detail["status"] == status:
            return detail
        time.sleep(0.05)
    raise AssertionError(detail)


def test_main_agent_continue_after_dead_uncertain_row_shows_running(tmp_path, monkeypatch):
    client = _setup_main_agent_client(tmp_path, monkeypatch)
    with client.app.state.connect() as conn:
        conn.execute(
            """
            INSERT INTO wb_queue (
                id, kind, item_id, repository_id, status, pid, pid_created,
                error, created, ended
            ) VALUES ('q_old', 'main_agent', 'agent', 'repo_status', 'uncertain', ?,
                      0, '服务重启时检测到原进程仍可能存活或状态未知', '2026-01-01T00:00:00Z', '')
            """,
            (999999,),
        )
        conn.commit()
    started, release = threading.Event(), threading.Event()

    def run_cli_harness(**kwargs):
        started.set()
        assert release.wait(15)
        return main_agents.harness.HarnessResult(ok=True, text="已继续执行")

    monkeypatch.setattr(main_agents.harness, "run_cli_harness", run_cli_harness)
    sent = client.post(
        "/api/workbench/main-agents/agent/messages",
        json={"content": "继续"},
    )
    assert sent.status_code == 202, sent.text
    try:
        assert started.wait(10)
        detail = client.get("/api/workbench/main-agents/agent").json()
        assert detail["status"] == "running"
        assert detail["run_status"] in ("starting", "running")
        assert detail["queue_status"] == "running"
        with client.app.state.connect() as conn:
            old_row = conn.execute("SELECT * FROM wb_queue WHERE id='q_old'").fetchone()
            new_row = conn.execute(
                "SELECT * FROM wb_queue WHERE id=?", (detail["queue_id"],),
            ).fetchone()
        assert old_row["status"] == "interrupted"
        assert new_row["status"] == "running"
    finally:
        release.set()
    _wait_detail(client, "waiting", timeout=10)


def test_main_agent_continue_rejects_alive_uncertain_process(tmp_path, monkeypatch):
    client = _setup_main_agent_client(tmp_path, monkeypatch)
    alive = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
    )
    try:
        with client.app.state.connect() as conn:
            conn.execute(
                """
                INSERT INTO wb_queue (
                    id, kind, item_id, repository_id, status, pid, pid_created,
                    error, created, ended
                ) VALUES ('q_old', 'main_agent', 'agent', 'repo_status', 'uncertain', ?,
                          ?, '服务重启时检测到原进程仍可能存活或状态未知',
                          '2026-01-01T00:00:00Z', '')
                """,
                (alive.pid, process_tree.process_start_marker(alive.pid)),
            )
            conn.commit()
        sent = client.post(
            "/api/workbench/main-agents/agent/messages",
            json={"content": "继续"},
        )
        assert sent.status_code == 409, sent.text
        assert "仍未确认退出" in sent.json()["detail"]
        detail = client.get("/api/workbench/main-agents/agent").json()
        assert detail["status"] == "error"
        with client.app.state.connect() as conn:
            rows = conn.execute(
                "SELECT status FROM wb_queue WHERE kind='main_agent' AND item_id='agent'",
            ).fetchall()
        assert all(row["status"] != "queued" for row in rows)
    finally:
        alive.terminate()
        alive.wait(timeout=5)
