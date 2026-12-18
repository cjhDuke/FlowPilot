import tempfile, os, sqlite3, subprocess, sys, time, json, httpx, uvicorn
from multiprocessing import Process
from fastapi import FastAPI

print("=== 1. MCP Stdio JSON-RPC 2.0 联调测试 ===")
with tempfile.TemporaryDirectory() as tmpdir:
    db_path = os.path.join(tmpdir, "workbench.db")
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE sessions (agent_id TEXT PRIMARY KEY, context_notes TEXT, git_root TEXT, status TEXT)")
    conn.execute("INSERT INTO sessions VALUES ('wb_main_agent', 'Initial note', 'C:/Users/DukeChen/Desktop/FlowPilot', 'active')")
    conn.commit()
    conn.close()

    cmd = [sys.executable, "backend/harness/mcp_bridge.py", "--db", db_path, "--agent-id", "wb_main_agent", "--turn-id", "turn-1"]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")

    def send_req(req_dict):
        line = json.dumps(req_dict) + "\n"
        proc.stdin.write(line)
        proc.stdin.flush()
        out_line = proc.stdout.readline()
        return json.loads(out_line)

    # 1. initialize
    init_req = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test-client", "version": "1.0"}}}
    init_res = send_req(init_req)
    print("Initialize Response:", init_res)
    assert "protocolVersion" in init_res["result"]
    assert "capabilities" in init_res["result"]

    # notified initialized
    proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
    proc.stdin.flush()

    # 2. tools/list
    list_req = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
    list_res = send_req(list_req)
    tools = list_res["result"]["tools"]
    tool_names = [t["name"] for t in tools]
    print(f"Tools count: {len(tools)}, names: {tool_names}")
    assert len(tools) == 4
    assert {"delegate_task", "wait_tasks", "list_tasks", "update_context_notes"}.issubset(set(tool_names))

    # 3. tools/call update_context_notes
    call_note = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "update_context_notes", "arguments": {"notes": "Updated via real MCP Stdio JSON-RPC"}}}
    note_res = send_req(call_note)
    print("Update Context Notes Response:", note_res)
    assert note_res["result"]["content"][0]["text"]

    # Verify SQLite update
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("SELECT context_notes FROM sessions WHERE agent_id = 'wb_main_agent'")
    row = cur.fetchone()
    conn.close()
    print("SQLite db context_notes after update:", row[0])
    assert "Updated via real" in row[0]

    # 4. tools/call list_tasks
    call_list = {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "list_tasks", "arguments": {}}}
    list_tasks_res = send_req(call_list)
    print("List Tasks Response:", list_tasks_res)
    assert "tasks" in list_tasks_res["result"]["content"][0]["text"] or "ok" in list_tasks_res["result"]["content"][0]["text"]

    proc.terminate()
    proc.wait(timeout=5)
    stderr_output = proc.stderr.read()
    print("MCP Stderr output length:", len(stderr_output))
    print("MCP Stderr:", stderr_output)
    assert "Traceback" not in stderr_output

print("\n=== 2. FastAPI 真实服务与静态资源烟雾测试 ===")
import socket
def get_free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port

port = get_free_port()
print("Selected free port:", port)

from backend.main import create_app
app = create_app()

server_process = Process(target=uvicorn.run, kwargs={"app": app, "host": "127.0.0.1", "port": port, "log_level": "error"})
server_process.start()

try:
    time.sleep(2) # wait for server startup
    base_url = f"http://127.0.0.1:{port}"
    with httpx.Client(base_url=base_url, timeout=10.0) as client:
        # 1. GET /api/workbench/session
        r1 = client.get("/api/workbench/session")
        print("GET /api/workbench/session ->", r1.status_code, r1.json())
        assert r1.status_code == 200
        token = r1.json().get("token")
        assert token

        headers = {"X-Workbench-Token": token}

        # 2. GET /api/workbench/main-agent-rules
        r2 = client.get("/api/workbench/main-agent-rules", headers=headers)
        print("GET /api/workbench/main-agent-rules ->", r2.status_code, r2.json())
        assert r2.status_code == 200
        data2 = r2.json()
        assert data2["tools"][0]["status"] == "ready"

        # 3. GET /api/workbench/main-agents
        r3 = client.get("/api/workbench/main-agents", headers=headers)
        print("GET /api/workbench/main-agents ->", r3.status_code, r3.json())
        assert r3.status_code == 200

        # 4. GET /main-agents.js and GET /main-agents.css
        r4 = client.get("/main-agents.js")
        print("GET /main-agents.js ->", r4.status_code, "len:", len(r4.text))
        assert r4.status_code == 200
        assert "ma-event-board" in r4.text or len(r4.text) > 0

        r5 = client.get("/main-agents.css")
        print("GET /main-agents.css ->", r5.status_code, "len:", len(r5.text))
        assert r5.status_code == 200

print("ALL SMOKE TESTS PASSED SUCCESSFULLY!")
finally:
    server_process.terminate()
    server_process.join(timeout=3)
    if server_process.is_alive():
        server_process.kill()
