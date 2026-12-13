import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from engine import Contract, TOOLS, Workflow, compile_graph, evaluate, read_document
import planner

ROOT = Path(__file__).resolve().parent.parent
UPLOAD_LIMIT = 2 * 1024 * 1024
SCHEMA = """
CREATE TABLE IF NOT EXISTS project(id TEXT PRIMARY KEY, name TEXT NOT NULL, flow TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS asset(id TEXT PRIMARY KEY, project TEXT REFERENCES project ON DELETE CASCADE, name TEXT, content BLOB);
CREATE TABLE IF NOT EXISTS run(id TEXT PRIMARY KEY, project TEXT REFERENCES project ON DELETE CASCADE, created TEXT DEFAULT CURRENT_TIMESTAMP, snapshot TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS step(run TEXT REFERENCES run ON DELETE CASCADE, node TEXT, status TEXT, inputs TEXT, output TEXT, error TEXT, ms REAL, PRIMARY KEY(run,node));
"""


class Name(Contract):
    name: str = Field(min_length=1, max_length=100)


class Execution(Contract):
    confirmed: bool
    allow_external: bool = False
    workflow: Workflow


class PlanRequest(Contract):
    task: str = Field(min_length=1, max_length=2000, pattern=r"\S")


def request_model_key(request: Request):
    scheme, _, key = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not key:
        raise HTTPException(401, "请先在工作台输入本次使用的 DeepSeek API Key。")
    if not key.isascii() or not key.isprintable() or " " in key:
        raise HTTPException(400, "API Key 包含无效字符，请重新输入。")
    return key


def create_app(database):
    database = Path(database)
    database.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect():
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn

    with connect() as conn:
        conn.executescript(SCHEMA)
    app = FastAPI(title="FlowPilot", version="0.3")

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
        return TOOLS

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
    def load(key: str):
        with connect() as conn:
            return json.loads(lookup(conn, "project", key)["flow"])

    @app.put("/api/projects/{key}/workflow")
    def save(key: str, flow: Workflow):
        checked(flow)
        with connect() as conn:
            cursor = conn.execute("UPDATE project SET flow=? WHERE id=?", (flow.model_dump_json(), key))
            if cursor.rowcount == 0:
                raise HTTPException(404, "记录不存在")
        return flow

    @app.post("/api/validate")
    def validate(flow: Workflow):
        order, _ = checked(flow)
        return {"order": [node.id for node in order]}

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

    @app.post("/api/projects/{key}/runs", status_code=201)
    def execute(key: str, body: Execution, request: Request):
        if not body.confirmed:
            raise HTTPException(409, "未确认执行")
        flow = body.workflow
        order, parents = checked(flow)
        api_key = None
        if any(TOOLS[node.tool].get("external") for node in order):
            if not body.allow_external:
                raise HTTPException(409, "需要确认将所列节点的上游正文发送至 DeepSeek")
            api_key = request_model_key(request)
        run_id = uuid4().hex
        with connect() as conn:
            lookup(conn, "project", key)
            conn.execute("INSERT INTO run(id,project,snapshot,status) VALUES(?,?,?,'RUNNING')", (run_id, key, flow.model_dump_json()))
            conn.executemany("INSERT INTO step(run,node,status,inputs) VALUES(?,?,'PENDING','[]')", [(run_id, node.id) for node in order])
            conn.commit()

            def read_file(asset):
                row = conn.execute("SELECT name,content FROM asset WHERE id=? AND project=?", (asset, key)).fetchone()
                if not row:
                    raise ValueError("读取失败：当前项目中不存在此文件")
                return read_document(row["name"], row["content"])

            outputs = {}
            for node in order:
                args = (run_id, node.id)
                if any(parent not in outputs for parent in parents[node.id]):
                    conn.execute("UPDATE step SET status='SKIPPED',error='上游未成功' WHERE run=? AND node=?", args)
                    continue
                inputs = [outputs[parent] for parent in parents[node.id]]
                conn.execute("UPDATE step SET status='RUNNING',inputs=? WHERE run=? AND node=?", (json.dumps(inputs, ensure_ascii=False), *args))
                conn.commit()
                start = perf_counter()
                try:
                    output = evaluate(node, inputs, read_file, api_key)
                except Exception as error:
                    status, output, message = "FAILED", None, f"{type(error).__name__}: {error}"
                else:
                    status, message = "SUCCESS", None
                    outputs[node.id] = output
                conn.execute("UPDATE step SET status=?,output=?,error=?,ms=? WHERE run=? AND node=?", (status, output, message, (perf_counter()-start)*1000, *args))
                conn.commit()
            conn.execute("UPDATE run SET status=? WHERE id=?", ("SUCCESS" if len(outputs)==len(order) else "FAILED", run_id))
        return detail(run_id)

    @app.get("/api/runs/{run_id}/reports/{node_id}")
    def report(run_id: str, node_id: str):
        run = detail(run_id)
        if any(node["id"] == node_id and node["tool"] == "report" for node in run["snapshot"]["nodes"]):
            for step in run["steps"]:
                if step["node"] == node_id and step["status"] == "SUCCESS":
                    return Response(step["output"], media_type="text/markdown; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="report.md"'})
        raise HTTPException(404, "该节点没有可下载的报告")

    dist = ROOT / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    return app


def app_factory():
    return create_app(os.environ.get("FLOWPILOT_DB", ROOT / "data" / "flowpilot.sqlite3"))
