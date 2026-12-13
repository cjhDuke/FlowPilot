import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing, contextmanager
from graphlib import TopologicalSorter
from pathlib import Path
from time import perf_counter, time
from uuid import UUID, uuid4, uuid5

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from typing import Literal

from collaboration import SESSION_COOKIE, SESSION_MAX_AGE, SharedAccess
from engine import Contract, Workflow, collaboration_flow, compile_graph, evaluate, read_document, tool_catalog, uses_model
import planner

ROOT = Path(__file__).resolve().parent
EVIDENCE = ROOT / "examples" if (ROOT / "examples").is_dir() else ROOT.parent / "04-测试与验收"
SAMPLES = {
    "team": ("需求协作评审", "需求样例.txt", "样例/需求协作回放.json"),
    "branches": ("分支汇合演示", "需求样例.txt", "样例/分支汇合回放.json"),
    "course": ("课程复习提纲", "课程资料.pdf", "demo-52b85900/B.json"),
    "requirements": ("需求开发计划", "需求样例.txt", "demo-52b85900/A.json"),
}
UPLOAD_LIMIT = 2 * 1024 * 1024
MAX_WORKERS = 3
SCHEMA = """
CREATE TABLE IF NOT EXISTS project(id TEXT PRIMARY KEY, name TEXT NOT NULL, flow TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS asset(id TEXT PRIMARY KEY, project TEXT REFERENCES project ON DELETE CASCADE, name TEXT, content BLOB);
CREATE TABLE IF NOT EXISTS run(id TEXT PRIMARY KEY, project TEXT REFERENCES project ON DELETE CASCADE, created TEXT DEFAULT CURRENT_TIMESTAMP, snapshot TEXT, status TEXT, elapsed_ms REAL);
CREATE TABLE IF NOT EXISTS step(run TEXT REFERENCES run ON DELETE CASCADE, node TEXT, status TEXT, inputs TEXT, output TEXT, error TEXT, ms REAL, started_ms INTEGER, PRIMARY KEY(run,node));
CREATE TABLE IF NOT EXISTS member(username TEXT PRIMARY KEY COLLATE NOCASE, salt BLOB NOT NULL, password_hash BLOB NOT NULL, role TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
"""


class Name(Contract):
    name: str = Field(min_length=1, max_length=100)


class SessionRequest(Contract):
    mode: Literal["login", "register"]
    username: str = Field(min_length=2, max_length=32, pattern=r"^[\w.·-]{2,32}$")
    password: str = Field(min_length=12, max_length=128)
    invite_code: str | None = Field(default=None, max_length=256)


class Execution(Contract):
    confirmed: bool
    allow_external: bool = False
    workflow: Workflow
    run_id: UUID | None = None


class PlanRequest(Contract):
    task: str = Field(min_length=1, max_length=2000, pattern=r"\S")


def request_model_key(request: Request):
    scheme, _, key = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not key:
        raise HTTPException(401, "请先在工作台输入本次使用的 DeepSeek API Key。")
    if not key.isascii() or not key.isprintable() or " " in key:
        raise HTTPException(400, "API Key 包含无效字符，请重新输入。")
    return key


@contextmanager
def run_lease(database, run_id):
    path = database.with_name(f"{database.name}.{UUID(run_id).hex}.lock")
    acquired = False
    try:
        with closing(sqlite3.connect(path, timeout=0)) as lease:
            try:
                lease.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError as error:
                if error.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                    raise
                yield False
                return
            acquired = True
            yield True
    finally:
        if acquired:
            path.unlink(missing_ok=True)


def evaluate_step(node, inputs, read_file, api_key):
    start = perf_counter()
    try:
        output = evaluate(node, inputs, read_file, api_key)
    except Exception as error:
        status, output, message = "FAILED", None, f"{type(error).__name__}: {error}"
    else:
        status, message = "SUCCESS", None
    return status, output, message, (perf_counter() - start) * 1000


def execute_steps(conn, run_id, order, parents, read_file, api_key):
    # Only the scheduler writes to SQLite. Workers never wait on other workers.
    nodes = {node.id: node for node in order}
    graph = TopologicalSorter(parents)
    graph.prepare()
    ready = deque()
    running = {}
    outputs = {}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as workers:
        while graph.is_active():
            ready.extend(graph.get_ready())
            batch = []
            while ready and len(running) + len(batch) < MAX_WORKERS:
                key = ready.popleft()
                if any(parent not in outputs for parent in parents[key]):
                    conn.execute("UPDATE step SET status='SKIPPED',error='上游未成功' WHERE run=? AND node=?", (run_id, key))
                    graph.done(key)
                    ready.extend(graph.get_ready())
                    continue
                # Preserve the edge order chosen by the user, even if the right branch finishes first.
                inputs = [outputs[parent] for parent in parents[key]]
                conn.execute("UPDATE step SET status='RUNNING',inputs=?,started_ms=? WHERE run=? AND node=?",
                             (json.dumps(inputs, ensure_ascii=False), int(time() * 1000), run_id, key))
                batch.append((key, inputs))
            # Commit completed steps and newly ready siblings together before any I/O.
            conn.commit()
            for key, inputs in batch:
                future = workers.submit(evaluate_step, nodes[key], inputs, read_file, api_key)
                running[future] = key
            if running:
                completed, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in completed:
                    key = running.pop(future)
                    status, output, message, elapsed = future.result()
                    if status == "SUCCESS":
                        outputs[key] = output
                    conn.execute("UPDATE step SET status=?,output=?,error=?,ms=? WHERE run=? AND node=?",
                                 (status, output, message, elapsed, run_id, key))
                    graph.done(key)
    return "SUCCESS" if len(outputs) == len(order) else "FAILED"


def workflow_etag(serialized: str) -> str:
    return '"' + hashlib.sha256(serialized.encode("utf-8")).hexdigest() + '"'


def create_app(database, *, invite_code: str | None = None, session_secret: str | None = None):
    database = Path(database)
    database.parent.mkdir(parents=True, exist_ok=True)
    shared_access = SharedAccess(invite_code, session_secret)

    @contextmanager
    def connect():
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn

    with connect() as conn:
        conn.executescript(SCHEMA)
        # Serialize recovery with state changes. A live executor holds its own
        # SQLite sidecar lock, including while it waits for an external tool.
        conn.execute("BEGIN IMMEDIATE")
        if "elapsed_ms" not in {row["name"] for row in conn.execute("PRAGMA table_info(run)")}:
            conn.execute("ALTER TABLE run ADD COLUMN elapsed_ms REAL")
        if "started_ms" not in {row["name"] for row in conn.execute("PRAGMA table_info(step)")}:
            conn.execute("ALTER TABLE step ADD COLUMN started_ms INTEGER")
        for row in conn.execute("SELECT id FROM run WHERE status='RUNNING'").fetchall():
            run_id = row["id"]
            with run_lease(database, run_id) as acquired:
                if acquired:
                    conn.execute("UPDATE step SET status='INTERRUPTED',error='执行进程已退出' WHERE run=? AND status='RUNNING'", (run_id,))
                    conn.execute("UPDATE step SET status='SKIPPED',error='运行已中断' WHERE run=? AND status='PENDING'", (run_id,))
                    conn.execute("UPDATE run SET status='INTERRUPTED' WHERE id=?", (run_id,))
    app = FastAPI(title="FlowPilot", version="1.1.0")

    @app.middleware("http")
    async def require_collaborator(request: Request, call_next):
        if shared_access.enabled and request.url.path.startswith("/api/") and request.url.path != "/api/session":
            username = shared_access.username(request.cookies.get(SESSION_COOKIE))
            if not username:
                return JSONResponse({"detail": "请登录后进入班级协作空间。"}, status_code=401,
                                    headers={"Cache-Control": "no-store"})
            request.state.collaborator = username
        response = await call_next(request)
        if request.url.path == "/api/session":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/session")
    def session_status(request: Request):
        username = shared_access.username(request.cookies.get(SESSION_COOKIE))
        return {"required": shared_access.enabled, "authenticated": bool(username),
                "username": username, "registration_open": shared_access.enabled}

    @app.post("/api/session")
    def create_session(body: SessionRequest, request: Request):
        if not shared_access.enabled:
            raise HTTPException(404, "当前服务未启用班级协作登录。")
        if body.mode == "register":
            if not shared_access.valid_invite(body.invite_code):
                raise HTTPException(403, "邀请码无效，请向协作空间管理员获取。")
            salt = secrets.token_bytes(16)
            password_hash = shared_access.password_hash(body.password, salt)
            with connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                if conn.execute("SELECT 1 FROM member WHERE username=? COLLATE NOCASE", (body.username,)).fetchone():
                    raise HTTPException(409, "这个用户名已被使用，请换一个名称。")
                role = "admin" if not conn.execute("SELECT 1 FROM member LIMIT 1").fetchone() else "member"
                conn.execute("INSERT INTO member(username,salt,password_hash,role) VALUES(?,?,?,?)",
                             (body.username, salt, password_hash, role))
        else:
            with connect() as conn:
                member = conn.execute("SELECT username,salt,password_hash FROM member WHERE username=? COLLATE NOCASE",
                                      (body.username,)).fetchone()
            salt = bytes(member["salt"]) if member else bytes(16)
            expected_hash = bytes(member["password_hash"]) if member else bytes(32)
            actual_hash = shared_access.password_hash(body.password, salt)
            if not member or not hmac.compare_digest(actual_hash, expected_hash):
                raise HTTPException(401, "用户名或密码不正确。")
            body.username = member["username"]

        forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower()
        secure_cookie = request.url.scheme == "https" or forwarded_proto == "https"
        response = JSONResponse({"required": True, "authenticated": True, "username": body.username,
                                 "registration_open": True})
        response.set_cookie(SESSION_COOKIE, shared_access.issue(body.username), max_age=SESSION_MAX_AGE,
                            httponly=True, secure=secure_cookie, samesite="strict", path="/")
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.delete("/api/session", status_code=204)
    def delete_session():
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="strict", path="/")
        return response

    catalog = tool_catalog()

    def lookup(conn, table, key):
        row = conn.execute(f"SELECT * FROM {table} WHERE id=?", (key,)).fetchone()
        if not row:
            raise HTTPException(404, "记录不存在")
        return row

    def checked(flow):
        try:
            return compile_graph(flow)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get("/api/tools")
    def tools():
        return catalog

    @app.get("/api/agents/active")
    def active_agents():
        # Only describe assigned work. Documents are read on demand for the selected step.
        with connect() as conn:
            rows = conn.execute(
                "SELECT r.id,r.snapshot,p.name,p.id AS project,s.node,s.started_ms "
                "FROM run r JOIN project p ON p.id=r.project JOIN step s ON s.run=r.id "
                "WHERE r.status='RUNNING' AND s.status='RUNNING' ORDER BY s.started_ms,s.rowid"
            )
            active = []
            assignments = {}
            for row in rows:
                if row["id"] not in assignments:
                    graph = Workflow.model_validate_json(row["snapshot"])
                    assignments[row["id"]] = ({node.id:node for node in graph.nodes}, graph.edges)
                nodes, edges = assignments[row["id"]]
                node = nodes[row["node"]]
                active.append({"run":row["id"], "project":row["project"], "name":row["name"],
                               "node":node.id, "tool":node.tool, "started_ms":row["started_ms"],
                               "incoming":[nodes[e.source].tool for e in edges if e.target == node.id],
                               "outgoing":[nodes[e.target].tool for e in edges if e.source == node.id],
                               "agent":catalog[node.tool]["agent"]["id"], "external":uses_model(node)})
            return active

    @app.get("/api/projects")
    def projects():
        with connect() as conn:
            return list(map(dict, conn.execute("SELECT id,name FROM project ORDER BY rowid")))

    @app.post("/api/projects", status_code=201)
    def create(name: Name):
        key = uuid4().hex
        with connect() as conn:
            conn.execute("INSERT INTO project VALUES(?,?,?)", (key, name.name, Workflow(nodes=[], edges=[]).model_dump_json()))
        return {"id": key, "name": name.name}

    @app.put("/api/samples/{sample}/copies/{operation}")
    def copy_sample(sample: str, operation: UUID):
        if sample not in SAMPLES:
            raise HTTPException(404, "示例不存在")
        name, filename, record = SAMPLES[sample]
        key = uuid5(operation, sample).hex
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM project WHERE id=?", (key,)).fetchone():
                example = json.loads((EVIDENCE / record).read_text(encoding="utf-8"))
                flow = Workflow.model_validate(example["run"]["snapshot"])
                asset = uuid4().hex
                for node in flow.nodes:
                    if node.tool == "read":
                        node.params["file_id"] = asset
                checked(flow)
                content = (EVIDENCE / "样例" / filename).read_bytes()
                conn.execute("INSERT INTO project VALUES(?,?,?)", (key, name, flow.model_dump_json()))
                conn.execute("INSERT INTO asset VALUES(?,?,?,?)", (asset, key, filename, content))
        return {"id": key, "name": name}

    @app.get("/api/samples/team")
    def team_sample():
        return json.loads((EVIDENCE / SAMPLES["team"][2]).read_text(encoding="utf-8"))["run"]

    @app.patch("/api/projects/{key}")
    def rename(key: str, name: Name):
        with connect() as conn:
            cursor = conn.execute("UPDATE project SET name=? WHERE id=?", (name.name, key))
            if cursor.rowcount == 0:
                raise HTTPException(404, "记录不存在")
        return {"id": key, "name": name.name}

    @app.delete("/api/projects/{key}", status_code=204)
    def delete(key: str):
        with connect() as conn:
            cursor = conn.execute("DELETE FROM project WHERE id=?", (key,))
            if cursor.rowcount == 0:
                raise HTTPException(404, "记录不存在")
        return Response(status_code=204)

    @app.post("/api/projects/{key}/files", status_code=201)
    async def upload(key: str, name: str, request: Request):
        if Path(name).suffix.lower() not in {".pdf", ".txt"}:
            raise HTTPException(415, "仅支持 TXT 或 PDF")
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > UPLOAD_LIMIT:
                raise HTTPException(413, "文件不能超过 2 MiB")
            content.extend(chunk)
        asset = uuid4().hex
        with connect() as conn:
            lookup(conn, "project", key)
            conn.execute("INSERT INTO asset VALUES(?,?,?,?)", (asset, key, Path(name).name, content))
        return {"id": asset, "name": Path(name).name}

    @app.get("/api/projects/{key}/files")
    def files(key: str):
        with connect() as conn:
            lookup(conn, "project", key)
            return list(map(dict, conn.execute("SELECT id,name FROM asset WHERE project=? ORDER BY rowid", (key,))))

    @app.post("/api/projects/{key}/plan", response_model=planner.Draft | planner.Feedback)
    def plan(key: str, body: PlanRequest, request: Request):
        assets = files(key)
        api_key = request_model_key(request)
        try:
            return planner.generate(api_key, body.task, assets)
        except httpx.HTTPStatusError as error:
            raise HTTPException(502, f"DeepSeek 返回 HTTP {error.response.status_code}，未生成草稿。") from error
        except httpx.RequestError as error:
            raise HTTPException(502, "无法连接 DeepSeek，请检查网络后再试。") from error
        except ValueError as error:
            raise HTTPException(502, f"模型草稿未通过校验：{error}") from error

    @app.get("/api/projects/{key}/workflow")
    def load(key: str, response: Response):
        with connect() as conn:
            serialized = lookup(conn, "project", key)["flow"]
            response.headers["ETag"] = workflow_etag(serialized)
            response.headers["Cache-Control"] = "no-store"
            return json.loads(serialized)

    @app.get("/api/projects/{key}/collaboration")
    def collaboration(key: str, file_id: str, online: bool = False):
        if not any(asset["id"] == file_id for asset in files(key)):
            raise HTTPException(404, "请先选择当前项目中的需求文件。")
        return collaboration_flow(file_id, online)

    @app.put("/api/projects/{key}/workflow")
    def save(key: str, flow: Workflow, request: Request, response: Response):
        if flow.nodes or flow.edges:
            checked(flow)
        expected = request.headers.get("if-match")
        if shared_access.enabled and not expected:
            raise HTTPException(428, "共享工作流需要版本校验，请刷新页面后重试。")
        serialized = flow.model_dump_json()
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = lookup(conn, "project", key)["flow"]
            if expected and expected != workflow_etag(current):
                raise HTTPException(412, "这条流程刚被同学修改。请先导出你的更改，再重新加载最新流程。")
            cursor = conn.execute("UPDATE project SET flow=? WHERE id=? AND flow=?", (serialized, key, current))
            if cursor.rowcount == 0:
                raise HTTPException(412, "这条流程刚被同学修改。请先导出你的更改，再重新加载最新流程。")
        response.headers["ETag"] = workflow_etag(serialized)
        response.headers["Cache-Control"] = "no-store"
        return flow

    @app.post("/api/validate")
    def validate(flow: Workflow, normalized: bool = False):
        order, _ = checked(flow)
        return flow if normalized else {"order": [node.id for node in order]}

    @app.get("/api/projects/{key}/runs")
    def history(key: str):
        with connect() as conn:
            lookup(conn, "project", key)
            return list(map(dict, conn.execute("SELECT id,created,status FROM run WHERE project=? ORDER BY rowid DESC", (key,))))

    @app.get("/api/runs/{run_id}")
    def detail(run_id: str):
        with connect() as conn:
            run = dict(lookup(conn, "run", run_id))
            run["snapshot"] = json.loads(run["snapshot"])
            run["steps"] = [dict(row) for row in conn.execute("SELECT * FROM step WHERE run=? ORDER BY rowid", (run_id,))]
            for step in run["steps"]:
                step["inputs"] = json.loads(step["inputs"])
            return run

    @app.get("/api/runs/{run_id}/progress")
    def progress(run_id: str):
        with connect() as conn:
            conn.execute("BEGIN")
            row = conn.execute("SELECT status FROM run WHERE id=?", (run_id,)).fetchone()
            if not row:
                return Response(status_code=204)
            steps = conn.execute("SELECT node,status,ms,error,started_ms FROM step WHERE run=? ORDER BY rowid", (run_id,))
            return {"status": row["status"], "steps": list(map(dict, steps))}

    @app.get("/api/runs/{run_id}/step")
    def step_detail(run_id: str, node: str):
        with connect() as conn:
            row = conn.execute("SELECT * FROM step WHERE run=? AND node=?", (run_id, node)).fetchone()
            if not row:
                raise HTTPException(404, "节点记录不存在")
            return {**dict(row), "inputs":json.loads(row["inputs"])}

    @app.post("/api/projects/{key}/runs", status_code=201)
    def execute(key: str, body: Execution, request: Request):
        if not body.confirmed:
            raise HTTPException(409, "未确认执行")
        flow = body.workflow
        order, parents = checked(flow)
        api_key = None
        if any(uses_model(node) for node in order):
            if not body.allow_external:
                raise HTTPException(409, "需要确认将所列节点的上游正文发送至 DeepSeek")
            api_key = request_model_key(request)
        run_id = (body.run_id or uuid4()).hex
        with run_lease(database, run_id) as acquired, connect() as conn:
            if not acquired or conn.execute("SELECT 1 FROM run WHERE id=?", (run_id,)).fetchone():
                raise HTTPException(409, "该运行已提交，请查看运行历史")
            lookup(conn, "project", key)
            conn.execute("INSERT INTO run(id,project,snapshot,status) VALUES(?,?,?,'RUNNING')", (run_id, key, flow.model_dump_json()))
            conn.executemany("INSERT INTO step(run,node,status,inputs) VALUES(?,?,'PENDING','[]')", [(run_id, node.id) for node in order])
            conn.commit()

            def read_file(asset):
                with connect() as reader:
                    row = reader.execute("SELECT name,content FROM asset WHERE id=? AND project=?", (asset, key)).fetchone()
                if not row:
                    raise ValueError("读取失败：当前项目中不存在此文件")
                return read_document(row["name"], row["content"])

            start = perf_counter()
            status = execute_steps(conn, run_id, order, parents, read_file, api_key)
            elapsed = (perf_counter() - start) * 1000
            conn.execute("UPDATE run SET status=?,elapsed_ms=? WHERE id=?", (status, elapsed, run_id))
        return detail(run_id)

    @app.get("/api/runs/{run_id}/reports/{node_id}")
    def report(run_id: str, node_id: str):
        with connect() as conn:
            row = conn.execute(
                "SELECT run.snapshot, step.output FROM run JOIN step ON run.id=step.run "
                "WHERE run.id=? AND step.node=? AND step.status='SUCCESS'", (run_id, node_id),
            ).fetchone()
        if row and any(n["id"] == node_id and n["tool"] == "report" for n in json.loads(row["snapshot"])["nodes"]):
            return Response(row["output"], media_type="text/markdown; charset=utf-8",
                            headers={"Content-Disposition": "attachment"})
        raise HTTPException(404, "该节点没有可下载的报告")

    dist = ROOT / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    return app


def app_factory():
    return create_app(os.environ.get("FLOWPILOT_DB", ROOT / "data" / "flowpilot.sqlite3"),
                      invite_code=os.environ.get("FLOWPILOT_INVITE_CODE"),
                      session_secret=os.environ.get("FLOWPILOT_SESSION_SECRET"))

