import json
import os
import re
import secrets
import sqlite3
import sys
import threading
from collections import deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import asynccontextmanager, closing, contextmanager
from graphlib import TopologicalSorter
from pathlib import Path
from time import perf_counter, time
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4, uuid5

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from engine import Contract, Workflow, collaboration_flow, compile_graph, evaluate, read_document, tool_catalog, uses_model
from deepseek_api import ModelSession
import planner
import providers
import key_store
import conversations
import memory
import workbench
import runtime_isolation
import runtime_instance
import desktop_control
import process_tree
import sqlite_runtime
import git_tree
import git_agent
import github_issues
import github_issue_sync
import github_sync_demo
import github_pr
import kanban
import panorama
import main_agents

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE = ROOT / "examples"


def _kanban_settings_view(settings):
    if settings.get("repo") and settings.get("source") == "github":
        try:
            info = github_issues.repo_info(
                settings["repo"], settings.get("github_remote") or "upstream",
            )
        except (github_pr.GitHubError, git_tree.GitError) as error:
            settings["github_target"] = None
            settings["github_target_error"] = str(error)
        else:
            settings["github_target"] = {
                "full_name": info["full_name"],
                "html_url": info["html_url"],
                "remote": info.get("remote", "origin"),
            }
    return settings


class LocalStaticFiles(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-store"
        return response


SAMPLES = {
    "team": ("需求协作评审", "需求样例.txt", "样例/需求协作回放.json"),
    "branches": ("分支汇合演示", "需求样例.txt", "样例/分支汇合回放.json"),
    "course": ("课程复习提纲", "课程资料.pdf", "demo-52b85900/B.json"),
    "requirements": ("需求开发计划", "需求样例.txt", "demo-52b85900/A.json"),
}
UPLOAD_LIMIT = 20 * 1024 * 1024
MAX_WORKERS = 3
SCHEMA = """
CREATE TABLE IF NOT EXISTS project(id TEXT PRIMARY KEY, name TEXT NOT NULL, flow TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS asset(id TEXT PRIMARY KEY, project TEXT REFERENCES project ON DELETE CASCADE, name TEXT, content BLOB);
CREATE TABLE IF NOT EXISTS run(id TEXT PRIMARY KEY, project TEXT REFERENCES project ON DELETE CASCADE, created TEXT DEFAULT CURRENT_TIMESTAMP, snapshot TEXT, status TEXT, elapsed_ms REAL);
CREATE TABLE IF NOT EXISTS step(run TEXT REFERENCES run ON DELETE CASCADE, node TEXT, status TEXT, inputs TEXT, output TEXT, error TEXT, ms REAL, started_ms INTEGER, PRIMARY KEY(run,node));
CREATE TABLE IF NOT EXISTS model_settings(id INTEGER PRIMARY KEY CHECK(id=1), profiles TEXT NOT NULL);
"""


class Name(Contract):
    name: str = Field(min_length=1, max_length=100)


class Execution(Contract):
    connection: providers.Connection | None = None
    confirmed: bool
    allow_external: bool = False
    workflow: Workflow
    run_id: UUID | None = None
    background: bool = False


class PlanRequest(Contract):
    connection: providers.Connection | None = None
    task: str = Field(min_length=1, max_length=2000, pattern=r"\S")


def summary_draft(task, assets):
    """Only resolve an unambiguous single-document summary, never compound requests."""
    if len(assets) != 1:
        return None
    text = re.sub(r"[\s，,。！？!?]", "", task)
    document = r"(?:这|该)?(?:份|篇|个)?(?:文档|文件|文章|材料|资料)"
    request = (rf"(?:请|麻烦)?(?:帮我)?(?:按章(?:节)?)?"
               rf"(?:(?:总结|概括|梳理|整理总结)(?:一下)?{document}(?:的)?(?:主要内容|内容|要点)?"
               rf"|(?:整理(?:一下)?{document})?(?:告诉我)?{document}(?:主要)?(?:讲|说|写)了?(?:些)?什么(?:内容)?)")
    if not re.fullmatch(request, text):
        return None
    workflow = Workflow(nodes=[
        {"id": "source", "tool": "read", "params": {"file_id": assets[0]["id"]}},
        {"id": "notes", "tool": "summarize"},
        {"id": "result", "tool": "report", "params": {"title": "文档内容摘要"}},
    ], edges=[{"source": "source", "target": "notes"}, {"source": "notes", "target": "result"}])
    return planner.validate_reply(planner.Draft(status="draft", workflow=workflow), assets)


class ChatMessage(Contract):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=6000)


class ChatRequest(PlanRequest):
    connection: providers.Connection
    project_id: str | None = None
    local_only: bool = False
    history: list[ChatMessage] = Field(default_factory=list, max_length=12)
    summary: str | None = Field(default=None, max_length=8000)


class SummaryRequest(Contract):
    connection: providers.Connection
    previous: str = Field(default="", max_length=8000)
    turns: list[ChatMessage] = Field(min_length=1, max_length=24)


class ExtractMemoryRequest(Contract):
    connection: providers.Connection
    project_id: str | None = None
    turns: list[ChatMessage] = Field(min_length=1, max_length=24)


class ProviderRequest(Contract):
    connection: providers.Connection


class AgentResolveRequest(Contract):
    repo: str = Field(default="", max_length=4096)
    session: str = Field(min_length=8, max_length=200)
    executor: Literal["model", "cli"] = "model"
    connection: providers.Connection | None = None
    note: str = Field(default="", max_length=2000)
    max_rounds: int = Field(default=6, ge=1, le=12)


class SavedProfile(providers.Connection):
    # Strict allowlist. Never accept credentials or arbitrary request headers.
    id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=100)
    models: list[str] = Field(max_length=5000)
    availableModels: list[str] = Field(default_factory=list, max_length=5000)
    custom: bool


class DeepSeekSetup(Contract):
    effort: Literal["low", "high", "max"] = "high"
    default_mode: Literal["readonly", "code"] = "readonly"
    as_main: bool = True
    as_child: bool = True
    auto_route: bool = True


def install_deepseek(conn, profile_id, setup):
    stamp = main_agents.now()
    conn.execute("""INSERT INTO wb_main_agent_rule
        (kind,executor_id,display_name,model,enabled,source,main_mode,updated,intelligence,
         reasoning_effort,api_mode,api_profile_id)
        VALUES ('cli','flowpilot-deepseek','DeepSeek CLI · 百炼','deepseek-v4.1-flash',
                1,'DeepSeek','code',?,9,?,'provider',?)
        ON CONFLICT(kind,executor_id) DO UPDATE SET enabled=1,model=excluded.model,
        reasoning_effort=excluded.reasoning_effort,api_mode='provider',
        api_profile_id=excluded.api_profile_id,updated=excluded.updated""",
        (stamp, setup.effort, profile_id))
    conn.execute("INSERT OR REPLACE INTO wb_deepseek_setup VALUES(1,?,?,?,?)",
                 (setup.default_mode, setup.as_main, setup.as_child, setup.auto_route))
    if setup.auto_route:
        conn.execute("""UPDATE wb_main_agent_route SET preferred_kind='cli',
                       preferred_id='flowpilot-deepseek',updated=?
                       WHERE preferred_id='' AND fallbacks='[]'""", (stamp,))


class ModelSettings(Contract):
    profiles: list[SavedProfile] = Field(min_length=1, max_length=100)
    activeId: str = Field(min_length=1, max_length=100)


def request_model_key(request: Request, connection=None):
    scheme, _, key = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not key:
        raise HTTPException(401, "请在“模型与密钥”中填写当前供应商的 API Key。")
    if not key.isascii() or not key.isprintable() or " " in key:
        raise HTTPException(400, "API Key 包含无效字符，请重新输入。")
    if key.startswith("fpkey_"):
        if connection is None:
            raise HTTPException(400, "请指定密钥对应的模型服务。")
        with request.app.state.connect() as conn:
            try:
                return key_store.resolve(conn, key, connection)
            except key_store.KeyStoreError:
                raise HTTPException(401, "本机密钥不可用，请重新设置。") from None
    return key


def model_session(request, connection):
    key = request_model_key(request, connection)
    if connection is None:
        return key  # Legacy clients use the original DeepSeek defaults.
    if not connection.model.strip():
        raise HTTPException(422, "请先选择或填写模型。")
    return ModelSession(connection, key)


def provider_error(error):
    if isinstance(error, httpx.HTTPStatusError):
        code = error.response.status_code
        explanation = {
            401: "密钥无效或已过期。", 403: "没有使用此接口或模型的权限。",
            404: "未找到接口或模型，请检查基础地址和模型 ID。",
            429: "请求过于频繁或额度不足，请稍后再试。",
        }.get(code, "请核对接口格式、模型和供应商状态。")
        return f"供应商返回 HTTP {code}。{explanation}"
    if isinstance(error, httpx.TimeoutException):
        return "供应商响应超时，请稍后再试。"
    if isinstance(error, providers.ProviderError):
        return str(error)
    return "无法连接供应商，请检查网络和接口地址。"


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


def evaluate_step(node, inputs, read_file, api_key, memory=None):
    start = perf_counter()
    try:
        output, degraded = evaluate(node, inputs, read_file, api_key, memory)
    except (httpx.HTTPError, providers.ProviderError) as error:
        status, output, message = "FAILED", None, provider_error(error)
    except Exception as error:
        status, output, message = "FAILED", None, f"{type(error).__name__}: {error}"
    else:
        status = "SUCCESS"
        message = "本地降级：模型调用失败，已回退本地规则。" if degraded else None
    return status, output, message, (perf_counter() - start) * 1000


def execute_steps(conn, run_id, order, parents, read_file, api_key, memory=None):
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
                future = workers.submit(evaluate_step, nodes[key], inputs, read_file, api_key, memory)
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


def create_app(database, *, start_auto_sync=False):
    database = runtime_isolation.validate_database_path(database)
    database.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect(operation="访问 FlowPilot 数据库"):
        with closing(
            sqlite_runtime.connect(database, operation=operation, row_factory=True)
        ) as conn, conn:
            yield conn

    claim_locks = {}
    claim_locks_guard = threading.Lock()

    def claim_lock(item_id: str):
        with claim_locks_guard:
            return claim_locks.setdefault(item_id, threading.Lock())

    claim_progress = {}
    claim_progress_guard = threading.Lock()

    def set_claim_progress(item_id: str, message: str):
        with claim_progress_guard:
            claim_progress[item_id] = message

    def clear_claim_progress(item_id: str):
        with claim_progress_guard:
            claim_progress.pop(item_id, None)

    def get_claim_progress(item_id: str):
        with claim_progress_guard:
            return claim_progress.get(item_id, "")

    with connect("初始化 FlowPilot 数据库") as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        key_store.init(conn)
        conversations.init(conn)
        memory.init(conn)
        kanban.init(conn)
        panorama.init(conn)
        main_agents.init_tables(conn)
        git_tree.init(conn)
        github_pr.init(conn)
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
    auto_sync = None
    demo_mode = github_sync_demo.configured_mode()
    if start_auto_sync and not demo_mode:
        auto_sync = github_issue_sync.GithubIssueAutoSync(
            connect,
            interval=github_issue_sync.interval_seconds(
                os.environ.get(
                    "FLOWPILOT_GITHUB_SYNC_INTERVAL",
                    github_issue_sync.DEFAULT_INTERVAL_SECONDS,
                )
            ),
        )

    @asynccontextmanager
    async def lifespan(_app):
        if auto_sync is not None:
            auto_sync.start()
        try:
            yield
        finally:
            if auto_sync is not None:
                auto_sync.stop()
            shutdown_runtime(_app)

    def shutdown_runtime(target_app):
        target_app.state.shutting_down = True
        wb_scheduler = getattr(target_app.state, "workbench_scheduler", None)
        if wb_scheduler is not None:
            try:
                wb_scheduler.shutdown(timeout=2.5)
            except Exception:
                import logging
                logging.getLogger(__name__).exception(
                    "Failed to shut down workbench scheduler"
                )
        for attr in ("scheduler_workers", "run_workers"):
            executor = getattr(target_app.state, attr, None)
            if executor is not None:
                try:
                    executor.shutdown(wait=False, cancel_futures=True)
                except Exception:
                    pass
        try:
            process_tree.terminate_all_children(timeout=1.5)
        except Exception:
            pass
        runtime_instance.release_database_instance(
            getattr(target_app.state, "database_instance", None)
        )

    app = FastAPI(title="FlowPilot", version="0.4", lifespan=lifespan)
    app.state.connect = connect
    app.state.database = database
    app.state.run_workers = ThreadPoolExecutor(max_workers=MAX_WORKERS)
    app.state.github_auto_sync = auto_sync
    app.state.database_instance = None
    app.state.request_desktop_shutdown = None
    app.state.shutting_down = False
    control_token = os.environ.get("FLOWPILOT_DESKTOP_CONTROL_TOKEN", "").strip()
    if control_token:
        desktop_control.register(app, connect, database, control_token)
    conversations.register(app, connect)
    memory.register(app, connect)
    kanban.register(app, connect)
    github_sync_demo.install(connect, ROOT)
    panorama.register(app, connect, model_session, provider_error)

    @app.get("/api/kanban/github/auto-sync")
    def github_auto_sync_status(request: Request):
        sync = getattr(request.app.state, "github_auto_sync", None)
        if sync is None:
            return {
                "enabled": False, "interval_seconds": None,
                "last_attempt": "", "last_success": "", "last_error": "", "last_result": None,
            }
        return sync.snapshot()

    git_tree.register(app, connect)
    github_pr.register(app, connect)
    if os.environ.get("FLOWPILOT_WORKBENCH", "1") != "0":
        workbench.register(app, connect, database, run_lease)
        if os.environ.get("FLOWPILOT_PREVIEW") == "1":
            import preview_samples
            preview_samples.seed(connect, database)
    catalog = tool_catalog()

    @app.post("/api/git/agent/resolve")
    def resolve_git_conflict(body: AgentResolveRequest, request: Request):
        if body.executor == "cli":
            raise HTTPException(
                501, "CLI Agent 执行器接口已预留，尚未接入具体命令。")
        session = model_session(request, body.connection)
        try:
            with connect() as conn:
                item = git_tree.get_agent_session(
                    conn, repo=body.repo, session=body.session)
                base = git_tree._repo(item["repo"])
                with git_tree._repo_lock(git_tree._repo_key(base)):
                    return git_agent.resolve_conflict(
                        conn, repo=str(base), session=body.session,
                        executor=body.executor, connection=session.connection,
                        key=session.key, note=body.note,
                        max_rounds=body.max_rounds,
                    )
        except git_agent.AgentExecutionError as error:
            raise HTTPException(422, str(error)) from None
        except git_tree.GitError as error:
            raise HTTPException(422, str(error)) from None
        except (httpx.HTTPError, providers.ProviderError) as error:
            raise HTTPException(502, provider_error(error)) from None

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

    @app.get("/api/settings/models")
    def load_models():
        with connect() as conn:
            row = conn.execute("SELECT profiles FROM model_settings WHERE id=1").fetchone()
            return ModelSettings.model_validate_json(row[0]) if row else None

    @app.get("/api/settings/keys")
    def saved_keys():
        with connect() as conn:
            return Response(json.dumps(key_store.list_keys(conn)), media_type="application/json",
                            headers={"Cache-Control": "no-store"})

    @app.put("/api/settings/models", status_code=204)
    def save_models(settings: ModelSettings, request: Request, clear_key: bool = False):
        return persist_models(settings, request, clear_key)

    @app.get("/api/settings/deepseek")
    def deepseek_settings():
        with connect() as conn:
            rule = conn.execute("""SELECT api_profile_id,reasoning_effort FROM wb_main_agent_rule
                WHERE kind='cli' AND executor_id='flowpilot-deepseek'""").fetchone()
            row = conn.execute("SELECT * FROM wb_deepseek_setup WHERE id=1").fetchone()
            options = DeepSeekSetup()
            if row:
                options = DeepSeekSetup(default_mode=row["default_mode"], as_main=bool(row["as_main"]),
                                        as_child=bool(row["as_child"]), auto_route=bool(row["auto_route"]))
            if rule and rule["reasoning_effort"] in ("low", "high", "max"):
                options.effort = rule["reasoning_effort"]
            return {"profile_id": rule["api_profile_id"] if rule else "", "setup": options}

    @app.put("/api/settings/deepseek", status_code=204)
    def save_deepseek(settings: ModelSettings, setup: DeepSeekSetup, request: Request):
        if not (setup.as_main or setup.as_child) or (setup.auto_route and not setup.as_child):
            raise HTTPException(422, "请选择执行器用途，自动路由需要启用子 Agent。")
        return persist_models(settings, request, False, setup)

    def persist_models(settings, request, clear_key, setup=None):
        if settings.activeId not in {p.id for p in settings.profiles}:
            raise HTTPException(422, "当前供应商不存在。")
        if len({p.id for p in settings.profiles}) != len(settings.profiles):
            raise HTTPException(422, "供应商编号重复。")
        active = next(p for p in settings.profiles if p.id == settings.activeId)
        if setup:
            url = urlsplit(active.base_url)
            if (active.protocol != "openai" or active.model != "deepseek-v4.1-flash"
                    or url.scheme != "https" or not (url.hostname or "").endswith(".maas.aliyuncs.com")
                    or url.path.rstrip("/") != "/compatible-mode/v1"):
                raise HTTPException(422, "请使用百炼工作空间的兼容地址和 DeepSeek V4.1 Flash。")
            test_connection(ProviderRequest(connection=active), request)
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            key_store.prune(conn, settings.profiles)
            if clear_key:
                key_store.delete(conn, active.id)
            elif request.headers.get("Authorization") and not (
                setup and request.headers["Authorization"].split()[-1].startswith("fpkey_")
            ):
                try:
                    key_store.save(conn, active.id, active, request_model_key(request))
                except key_store.KeyStoreError:
                    raise HTTPException(500, "Windows 无法加密保存密钥，请重试。") from None
            conn.execute("INSERT OR REPLACE INTO model_settings VALUES(1,?)", (settings.model_dump_json(),))
            if setup:
                install_deepseek(conn, active.id, setup)
        return Response(status_code=204)

    @app.post("/api/providers/models")
    def models(body: ProviderRequest, request: Request):
        key = request_model_key(request, body.connection)
        try:
            return {"models": providers.list_models(body.connection, key)}
        except (httpx.HTTPError, providers.ProviderError) as error:
            raise HTTPException(502, provider_error(error)) from None

    @app.post("/api/providers/test")
    def test_connection(body: ProviderRequest, request: Request):
        session = model_session(request, body.connection)
        try:
            reply = providers.complete(session.connection, session.key,
                                       [{"role": "user", "content": "Reply with OK."}], 32)
            if not reply["choices"][0]["message"]["content"].strip():
                raise HTTPException(502, "接口已响应，但模型没有返回文本。请检查模型是否支持对话。")
            return {"ok": True, "model": session.connection.model}
        except (httpx.HTTPError, providers.ProviderError) as error:
            raise HTTPException(502, provider_error(error)) from None
        except (KeyError, IndexError, TypeError, AttributeError):
            raise HTTPException(502, "响应格式与所选接口不符。") from None

    @app.post("/api/kanban/decompose", status_code=201)
    def decompose_requirement(body: kanban.DecomposeRequest, request: Request):
        session = model_session(request, body.connection)
        with connect() as conn:
            existing_keys = kanban.plan_keys_for_board(conn, body)
        try:
            requirements = kanban.generate_decomposition(
                session, body, existing_keys=existing_keys,
            )
        except kanban.DecompositionError as error:
            raise HTTPException(422, str(error)) from None
        except (httpx.HTTPError, providers.ProviderError) as error:
            raise HTTPException(502, provider_error(error)) from None
        return {"items": kanban.save_decomposition(connect, body, requirements)}

    @app.get("/api/kanban/settings")
    def kanban_settings():
        with connect() as conn:
            return _kanban_settings_view(kanban.get_board_settings(conn))

    @app.post("/api/kanban/projects/pick-folder")
    def pick_kanban_project_folder(body: kanban.PickFolderRequest | None = None):
        try:
            picked = git_tree.pick_folder_dialog(
                title=(body.title if body and body.title else "选择或新建项目文件夹"),
                initial_dir=body.initial_path if body else "",
            )
            if not picked:
                return {"cancelled": True, "path": "", "selected_path": "",
                        "is_git_repo": False, "is_empty": False}
            return {"cancelled": False, **git_tree.inspect_project_folder(picked)}
        except git_tree.GitError as error:
            raise HTTPException(422, str(error)) from None

    @app.post("/api/kanban/projects/inspect")
    def inspect_kanban_project_folder(body: kanban.InspectFolderRequest):
        try:
            return git_tree.inspect_project_folder(body.path)
        except git_tree.GitError as error:
            raise HTTPException(422, str(error)) from None

    @app.get("/api/kanban/projects")
    def kanban_projects():
        with connect() as conn:
            return {"items": kanban.list_projects(conn)}

    @app.put("/api/kanban/settings")
    def save_kanban_settings(body: kanban.BoardSettings):
        repo = body.repo.strip()
        if repo:
            try:
                repo = (git_tree.init_repository(repo)["path"] if body.init_git
                        else git_tree.overview(repo)["path"])
            except git_tree.GitError as error:
                raise HTTPException(422, str(error)) from None
        with connect() as conn:
            saved = kanban.save_board_settings(
                conn, repo, body.source, body.github_remote,
            )
            if saved["repo"] and saved["source"] == "github":
                try:
                    target = github_issues.repo_info(
                        saved["repo"], saved["github_remote"],
                    )["full_name"]
                except (github_pr.GitHubError, git_tree.GitError):
                    target = ""
                kanban.set_github_repo(conn, saved["repo"], target)
                saved["github_repo"] = target
            return _kanban_settings_view(saved)

    @app.post("/api/kanban/{item_id}/suggest-names")
    def suggest_requirement_names(item_id: str, body: kanban.SuggestNamesRequest, request: Request):
        with connect() as conn:
            card = kanban.require_claimable(conn, item_id)
        session = model_session(request, body.connection)
        try:
            return kanban.generate_names(
                session, card, fallback_branch=kanban.claim_branch(item_id),
                fallback_worktree=f"worktree-{item_id[:8]}",
            )
        except kanban.NamingError as error:
            raise HTTPException(422, str(error)) from None
        except (httpx.HTTPError, providers.ProviderError) as error:
            raise HTTPException(502, provider_error(error)) from None

    @app.get("/api/kanban/{item_id}/claim-progress")
    def claim_progress_status(item_id: str):
        message = get_claim_progress(item_id)
        return {"active": bool(message), "message": message}

    @app.post("/api/kanban/{item_id}/claim")
    def claim_requirement(item_id: str, body: kanban.ClaimRequest):
        with claim_lock(item_id):
            return _claim_requirement(item_id, body)

    def _claim_requirement(item_id: str, body: kanban.ClaimRequest):
        set_claim_progress(item_id, "正在准备领取…")
        try:
            return _claim_requirement_in_progress(item_id, body)
        finally:
            clear_claim_progress(item_id)

    def _claim_requirement_in_progress(item_id: str, body: kanban.ClaimRequest):
        with connect() as conn:
            card = kanban.require_claim_candidate(conn, item_id)
            pending = kanban.pending_dependencies(conn, card)
            if pending:
                raise HTTPException(
                    409, f"需要先完成 {'、'.join(pending)} 才能领取这条需求。",
                )
            board = kanban.get_board_settings(conn)
            repo_target = card.get("project_repo") or board["repo"]
            remote = kanban.board_github_remote(conn, repo_target)
        repo = card.get("project_repo") or board["repo"]
        if not repo:
            raise HTTPException(409, "这条需求还没有绑定项目仓库。")
        resuming = card["status"] == "doing"
        requested_branch = body.branch.strip() or kanban.claim_branch(item_id)
        if resuming and card.get("branch"):
            requested_branch = card["branch"]
        login = ""
        linked = github_issues.has_valid_issue_link(card)
        if linked:
            set_claim_progress(item_id, "正在同步 GitHub Issue…")
            try:
                with connect() as conn:
                    login = github_issues.current_login(conn)
                    latest = github_issues.pull_issue(conn, repo, card, remote=remote)
                    kanban.save_github_cards(conn, repo, [latest])
            except github_pr.GitHubError as error:
                if github_pr.is_issue_deleted_error(error):
                    with connect() as conn:
                        kanban.mark_github_issue_deleted(conn, item_id)
                    linked = False
                else:
                    raise HTTPException(error.status_code, str(error)) from None
            except git_tree.GitError as error:
                raise HTTPException(422, str(error)) from None
            if linked:
                local_owner = str(card.get("assignee") or "").strip()
                if resuming and local_owner and local_owner != login:
                    raise HTTPException(409, f"这条需求已由 @{local_owner} 领取。")
                owner = str(latest.get("assignee") or "").strip()
                remote_doing_mine = latest.get("status") == "doing" and owner == login
                remote_unclaimed = latest.get("status") == "backlog" and not owner
                if not remote_unclaimed and not remote_doing_mine:
                    message = f"这条 GitHub 需求已被 @{owner} 领取。" if owner else "这条 GitHub 需求已被处理。"
                    raise HTTPException(409, message)
                if remote_unclaimed:
                    set_claim_progress(item_id, "正在认领 GitHub Issue…")
                    try:
                        with connect() as conn:
                            claimed = github_issues.update_issue(
                                conn, repo,
                                {**card, **latest, "status": "doing", "assignee": login},
                                remote=remote,
                                detail_changed=False,
                            )
                    except github_pr.GitHubError as error:
                        if github_pr.is_issue_deleted_error(error):
                            with connect() as conn:
                                kanban.mark_github_issue_deleted(conn, item_id)
                            linked = False
                        else:
                            raise HTTPException(error.status_code, str(error)) from None
                    except git_tree.GitError as error:
                        raise HTTPException(422, str(error)) from None
                    else:
                        if claimed.get("assignee") != login or claimed.get("status") != "doing":
                            raise HTTPException(409, "这条 GitHub 需求已被其他成员领取。")

        def rollback_github_issue():
            if not linked:
                return
            try:
                with connect() as conn:
                    github_issues.update_issue(
                        conn,
                        repo,
                        card,
                        remote=remote,
                        detail_changed=False,
                    )
            except (github_pr.GitHubError, git_tree.GitError):
                pass

        claim_path = body.path
        if resuming and card.get("worktree"):
            claim_path = str(Path(card["worktree"]).parent)
        set_claim_progress(item_id, "正在检查 main 与远端状态…")
        try:
            created = git_tree.claim_worktree(
                repo=repo, branch=requested_branch,
                path=claim_path, sync_main=body.sync_main,
                progress=lambda message: set_claim_progress(item_id, message),
            )
        except git_tree.GitError as error:
            rollback_github_issue()
            raise HTTPException(422, str(error)) from None
        with connect() as conn:
            occupied = conn.execute(
                """SELECT 1 FROM requirement
                   WHERE id<>? AND deleted_at='' AND worktree=?
                     AND status IN ('doing','ready','done')
                   UNION ALL
                   SELECT 1 FROM wb_main_agent
                   WHERE requirement_id<>? AND worktree_path=?
                   LIMIT 1""",
                (item_id, created["path"], item_id, created["path"]),
            ).fetchone()
        if occupied:
            rollback_github_issue()
            raise HTTPException(409, "这个 Worktree 已绑定另一条需求。")
        card = kanban.complete_claim(
            connect, item_id, repo=created["repo"],
            branch=created["branch"], worktree=created["path"], assignee=login or None,
            allow_resume=True,
        )
        set_claim_progress(item_id, "正在初始化主 Agent…")
        main_agent = main_agents.ensure_for_requirement(
            connect, item_id, allow_dismissed=True,
        )
        card["main_agent_id"] = main_agent["id"]
        card["main_agent_status"] = main_agent["status"]
        return card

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

    @app.put("/api/projects/guided/{operation}")
    def create_guided(operation: UUID, name: Name):
        # A lost response must not create another project on the next attempt.
        key = uuid5(operation, "guided-task").hex
        with connect() as conn:
            conn.execute("INSERT OR IGNORE INTO project VALUES(?,?,?)",
                         (key, name.name, Workflow(nodes=[], edges=[]).model_dump_json()))
            return {"id": key, "name": lookup(conn, "project", key)["name"]}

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
        if Path(name).suffix.lower() not in {".pdf", ".txt", ".md", ".markdown", ".docx", ".pptx"}:
            if Path(name).suffix.lower() in {".doc", ".ppt"}:
                raise HTTPException(415, "不支持旧版 DOC/PPT 格式，请先转换为 DOCX/PPTX")
            raise HTTPException(415, "仅支持 TXT、PDF、MD、Markdown、DOCX 或 PPTX")
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > UPLOAD_LIMIT:
                raise HTTPException(413, "文件不能超过 20 MiB")
            content.extend(chunk)
        asset = uuid4().hex
        relocated = []
        with connect() as conn:
            row = lookup(conn, "project", key)
            # 同名自动加后缀 (1)(2)…，避免同名文档在后续流程里产生歧义。
            base = Path(name).name
            if "." in base:
                stem, _, ext = base.rpartition(".")
            else:
                stem, ext = base, None
            taken = {r[0] for r in conn.execute("SELECT name FROM asset WHERE project=?", (key,))}
            final = base
            counter = 1
            while final in taken:
                final = f"{stem}({counter}).{ext}" if ext is not None else f"{stem}({counter})"
                counter += 1
            conn.execute("INSERT INTO asset VALUES(?,?,?,?)", (asset, key, final, content))
            # 交接：上传后，把工作流里指向已不存在文件的 read 节点，自动改绑到本次上传的文件。
            try:
                flow = json.loads(row["flow"]) if row["flow"] else {}
            except (json.JSONDecodeError, TypeError):
                flow = {}
            existing = {r[0] for r in conn.execute("SELECT id FROM asset WHERE project=?", (key,))}
            changed = False
            for node in flow.get("nodes", []):
                params = node.get("params") or {}
                fid = params.get("file_id")
                if node.get("tool") == "read" and fid and fid not in existing:
                    params["file_id"] = asset
                    relocated.append(node["id"])
                    changed = True
            if changed:
                conn.execute("UPDATE project SET flow=? WHERE id=?", (json.dumps(flow, ensure_ascii=False), key))
        return {"id": asset, "name": final, "relocated_nodes": relocated}

    @app.get("/api/projects/{key}/files")
    def files(key: str):
        with connect() as conn:
            lookup(conn, "project", key)
            return list(map(dict, conn.execute("SELECT id,name FROM asset WHERE project=? ORDER BY rowid", (key,))))

    @app.delete("/api/projects/{key}/files/{file_id}")
    def delete_file(key: str, file_id: str):
        with connect() as conn:
            row = lookup(conn, "project", key)
            cursor = conn.execute("DELETE FROM asset WHERE id=? AND project=?", (file_id, key))
            if cursor.rowcount == 0:
                raise HTTPException(404, "文件不存在，请刷新页面后再试。")
            try:
                flow = json.loads(row["flow"]) if row["flow"] else {}
            except (json.JSONDecodeError, TypeError):
                flow = {}
            referenced = [node["id"] for node in flow.get("nodes", [])
                          if node.get("tool") == "read" and ((node.get("params") or {}).get("file_id")) == file_id]
        return {"deleted": True, "referenced_nodes": referenced}

    @app.post("/api/chat")
    def chat(body: ChatRequest, request: Request):
        session = model_session(request, body.connection)
        assets = files(body.project_id) if body.project_id is not None else []
        history = [item.model_dump() for item in body.history]
        with connect() as conn:
            memory_texts = memory.retrieve(conn, body.project_id, body.task)

        async def events():
            try:
                draft = summary_draft(body.task, assets)
                if draft:
                    yield json.dumps({"type": "delta", "text": "我会读取这份文档，按章节提炼要点，再生成摘要报告。"}, ensure_ascii=False) + "\n"
                    yield json.dumps({"type": "done", **draft.model_dump(), "local": True}, ensure_ascii=False) + "\n"
                    return
                if body.local_only:
                    yield json.dumps({"type": "done", "status": "reply", "needs_context": True}) + "\n"
                    return
                async for event in planner.chat(session, body.task, history, assets, body.summary, memory_texts):
                    yield json.dumps(event, ensure_ascii=False) + "\n"
                return
            except (httpx.HTTPError, providers.ProviderError) as error:
                message = provider_error(error)
            except planner.PlanError as error:
                message = str(error)
            except ValueError:
                message = "计划结构不完整，尚未运行。发送“继续”可重新规划。"
            yield json.dumps({"type": "error", "message": message}, ensure_ascii=False) + "\n"

        return StreamingResponse(events(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})

    @app.post("/api/chat/summary")
    def summarize(body: SummaryRequest, request: Request):
        session = model_session(request, body.connection)
        history = [item.model_dump() for item in body.turns]
        try:
            summary = planner.summarize_history(session, body.previous, history)
        except (httpx.HTTPError, providers.ProviderError) as error:
            raise HTTPException(502, provider_error(error)) from None
        return {"summary": summary}

    @app.post("/api/memory/extract")
    def extract_memory(body: ExtractMemoryRequest, request: Request):
        session = model_session(request, body.connection)
        turns = [item.model_dump() for item in body.turns]
        try:
            items = planner.extract_memory(session, turns)
        except (httpx.HTTPError, providers.ProviderError) as error:
            raise HTTPException(502, provider_error(error)) from None
        with connect() as conn:
            for item in items:
                memory.upsert(conn, memory.MemoryItem(
                    project_id=None if item["category"] == "preference" else body.project_id,
                    category=item["category"],
                    content=item["content"],
                    source="auto",
                ))
        return {"items": items}

    @app.post("/api/projects/{key}/plan", response_model=planner.Draft | planner.Feedback)
    def plan(key: str, body: PlanRequest, request: Request):
        assets = files(key)
        api_key = model_session(request, body.connection)
        with connect() as conn:
            memory_texts = memory.retrieve(conn, key, body.task)
        try:
            return planner.generate(api_key, body.task, assets, memory_texts)
        except (httpx.HTTPError, providers.ProviderError) as error:
            raise HTTPException(502, provider_error(error)) from None
        except ValueError as error:
            raise HTTPException(502, f"模型草稿未通过校验：{error}") from error

    @app.get("/api/projects/{key}/workflow")
    def load(key: str):
        with connect() as conn:
            return json.loads(lookup(conn, "project", key)["flow"])

    @app.get("/api/projects/{key}/collaboration")
    def collaboration(key: str, file_id: str, online: bool = False):
        if not any(asset["id"] == file_id for asset in files(key)):
            raise HTTPException(404, "请先选择当前项目中的需求文件。")
        return collaboration_flow(file_id, online)

    @app.put("/api/projects/{key}/workflow")
    def save(key: str, flow: Workflow):
        if flow.nodes or flow.edges:
            checked(flow)
        with connect() as conn:
            cursor = conn.execute("UPDATE project SET flow=? WHERE id=?", (flow.model_dump_json(), key))
            if cursor.rowcount == 0:
                raise HTTPException(404, "记录不存在")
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

    def present_step(row):
        step = dict(row)
        if "inputs" in step:
            step["inputs"] = json.loads(step["inputs"])
        # Older runs persisted raw Pydantic errors, sometimes including model output.
        error = step.get("error") or ""
        if error.startswith("ValueError: 模型返回") or error.startswith("ValueError: 模型回复"):
            step["error"] = error.removeprefix("ValueError: ")
        if error.startswith("ValidationError:") and "json_invalid" in error:
            step["error"] = ("模型返回空内容，无法生成结构化结果，请重试或更换模型。"
                             if "input_value=''" in error else "模型返回的 JSON 格式无效，请重试或更换模型。")
        return step

    @app.get("/api/runs/{run_id}")
    def detail(run_id: str):
        with connect() as conn:
            run = dict(lookup(conn, "run", run_id))
            run["snapshot"] = json.loads(run["snapshot"])
            run["steps"] = [present_step(row) for row in conn.execute("SELECT * FROM step WHERE run=? ORDER BY rowid", (run_id,))]
            return run

    @app.get("/api/runs/{run_id}/progress")
    def progress(run_id: str):
        with connect() as conn:
            conn.execute("BEGIN")
            row = conn.execute("SELECT status FROM run WHERE id=?", (run_id,)).fetchone()
            if not row:
                return Response(status_code=204)
            steps = conn.execute("SELECT node,status,ms,error,started_ms FROM step WHERE run=? ORDER BY rowid", (run_id,))
            return {"status": row["status"], "steps": list(map(present_step, steps))}

    @app.get("/api/runs/{run_id}/step")
    def step_detail(run_id: str, node: str):
        with connect() as conn:
            row = conn.execute("SELECT * FROM step WHERE run=? AND node=?", (run_id, node)).fetchone()
            if not row:
                raise HTTPException(404, "节点记录不存在")
            return present_step(row)

    @app.post("/api/projects/{key}/runs", status_code=201)
    def execute(key: str, body: Execution, request: Request):
        if not body.confirmed:
            raise HTTPException(409, "未确认执行")
        flow = body.workflow
        order, parents = checked(flow)
        api_key = None
        if any(uses_model(node) for node in order):
            if not body.allow_external:
                raise HTTPException(409, "需要确认将所列节点的上游正文发送至所选供应商")
            api_key = model_session(request, body.connection)
        run_id = (body.run_id or uuid4()).hex
        def run_worker(started=None):
            persisted = False
            try:
                with run_lease(database, run_id) as acquired, connect() as conn:
                    if not acquired or conn.execute("SELECT 1 FROM run WHERE id=?", (run_id,)).fetchone():
                        raise HTTPException(409, "该运行已提交，请查看运行历史")
                    lookup(conn, "project", key)
                    memory_texts = memory.retrieve(conn, key, "")
                    conn.execute("INSERT INTO run(id,project,snapshot,status) VALUES(?,?,?,'RUNNING')", (run_id, key, flow.model_dump_json()))
                    conn.executemany("INSERT INTO step(run,node,status,inputs) VALUES(?,?,'PENDING','[]')", [(run_id, node.id) for node in order])
                    conn.commit()
                    persisted = True
                    if started is not None:
                        started.set_result(True)

                    def read_file(asset):
                        with connect() as reader:
                            row = reader.execute("SELECT name,content FROM asset WHERE id=? AND project=?", (asset, key)).fetchone()
                        if not row:
                            raise ValueError("读取失败：当前项目中不存在此文件")
                        return read_document(row["name"], row["content"])

                    start = perf_counter()
                    try:
                        status = execute_steps(conn, run_id, order, parents, read_file, api_key, memory_texts)
                    except Exception:
                        conn.execute("UPDATE step SET status='FAILED',error='运行失败' WHERE run=? AND status='RUNNING'", (run_id,))
                        conn.execute("UPDATE step SET status='SKIPPED',error='运行失败' WHERE run=? AND status='PENDING'", (run_id,))
                        conn.execute("UPDATE run SET status='FAILED',elapsed_ms=? WHERE id=?", ((perf_counter() - start) * 1000, run_id))
                        conn.commit()
                        raise
                    elapsed = (perf_counter() - start) * 1000
                    conn.execute("UPDATE run SET status=?,elapsed_ms=? WHERE id=?", (status, elapsed, run_id))
            except BaseException as error:
                if started is not None and not persisted and not started.done():
                    started.set_exception(error)
                raise

        if body.background:
            started = Future()
            task = app.state.run_workers.submit(run_worker, started)
            try:
                started.result()
            except BaseException:
                task.result()  # Propagate the original startup error to FastAPI.
            return Response(json.dumps({"id": run_id, "status": "RUNNING"}), status_code=202,
                            media_type="application/json")
        run_worker()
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
        app.mount("/", LocalStaticFiles(directory=dist, html=True), name="web")
    return app


def app_factory():
    enabled = os.environ.get("FLOWPILOT_GITHUB_AUTO_SYNC", "1").strip().lower() not in {
        "0", "false", "off", "no",
    }
    database = runtime_isolation.resolve_app_database()
    if os.environ.get("FLOWPILOT_RUNTIME_JOB") == "1":
        process_tree.install_process_job()
    control_token = os.environ.get("FLOWPILOT_DESKTOP_CONTROL_TOKEN", "").strip()
    if not control_token:
        control_token = secrets.token_urlsafe(24)
    instance = runtime_instance.acquire_database_instance(
        database,
        control_token=control_token,
    )
    try:
        app = create_app(database, start_auto_sync=enabled)
    except BaseException:
        runtime_instance.release_database_instance(instance)
        raise
    app.state.database_instance = instance
    print(f"[FlowPilot] 启动数据库 (Database): {database}", file=sys.stderr, flush=True)
    return app
