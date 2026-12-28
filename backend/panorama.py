"""Project-scoped planning snapshots. Only explicit publication writes to Kanban."""
import copy
import json
from pathlib import Path
from graphlib import CycleError, TopologicalSorter
from typing import Literal
from uuid import uuid4

import httpx
from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

import kanban
import providers
import runtime_isolation
from panorama_planning import Technical, coordinate, handoff


class Node(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, allow_inf_nan=False)
    id: str = Field(pattern=r"^[\w.-]{1,64}$")
    title: str = Field(min_length=1, max_length=200)
    kind: Literal["goal", "module", "requirement"]
    parentId: str = ""
    dependsOn: list[str] = Field(default_factory=list, max_length=200)
    priority: Literal["high", "medium", "low"] = "medium"
    status: Literal["pending", "deferred", "excluded", "confirmed"] = "pending"
    scope: str = Field(default="", max_length=1500)
    objective: str = Field(default="", max_length=1500)
    acceptance: str = Field(default="", max_length=1500)
    technical: Technical | None = None
    x: float | None = None
    y: float | None = None


class SharedInterface(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    inputs: str = Field(min_length=1, max_length=180)
    outputs: str = Field(min_length=1, max_length=180)
    errors: str = Field(min_length=1, max_length=180)


class Agreement(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    standards: str = Field(max_length=1000)
    interfaces: list[SharedInterface] = Field(max_length=6)


class Action(BaseModel):
    repo: str
    revision: int
    action: Literal[
        "edit", "chat", "confirm", "sync", "undo", "agreement", "archive", "restore", "example"
    ]
    archive_id: str = Field(default="", max_length=64)
    agreement: Agreement | None = None
    nodes: list[Node] = Field(default_factory=list, max_length=200)
    ids: list[str] = Field(default_factory=list, max_length=200)
    text: str = Field(default="", max_length=12000)
    focus: str = ""
    connection: providers.Connection | None = None
    document: dict[str, str] | None = None


def init(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS panorama (
        repo TEXT, revision INTEGER, action TEXT, created TEXT, snapshot TEXT,
        PRIMARY KEY(repo,revision))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS panorama_archive (
        id TEXT PRIMARY KEY, repo TEXT NOT NULL, title TEXT NOT NULL,
        archived_at TEXT NOT NULL, node_count INTEGER NOT NULL,
        requirement_count INTEGER NOT NULL, message_count INTEGER NOT NULL,
        snapshot TEXT NOT NULL)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS panorama_archive_repo
        ON panorama_archive(repo, archived_at DESC)""")


def check(ok, reason):
    if not ok:
        raise HTTPException(422, reason)


def index(nodes):
    return {n["id"]: n for n in nodes}


def schedule(nodes):
    items = index(nodes)
    check(len(nodes) == len(items) <= 200, "节点编号重复或超过 200 项")
    check(not nodes or sum(n["kind"] == "goal" for n in nodes) == 1, "请保留一个项目目标")
    graph = {}
    for key, node in items.items():
        parent = node["parentId"]
        if node["kind"] == "goal":
            check(not parent, "项目目标不能有上级")
        else:
            check(parent in items and items[parent]["kind"] != "requirement", "请指定有效的上级目标或模块")
        deps = node["dependsOn"]
        check(not deps or (node["kind"] == "requirement" and len(set(deps)) == len(deps)
                           and all(d in items and items[d]["kind"] == "requirement" for d in deps)),
              "依赖必须指向不同的具体需求")
        graph[key] = deps + ([parent] if parent else [])
    try:
        for key in TopologicalSorter(graph).static_order():
            node = items[key]
            node["stage"] = 1 + max((items[d]["stage"] for d in node["dependsOn"]), default=0)
    except CycleError:
        raise HTTPException(422, "层级或依赖存在循环，请调整连线") from None


def affected(before, after):
    old, new = index(before), index(after)
    keys = set(old) | set(new)
    def content(n):
        return {k: v for k, v in n.items() if k not in ("x", "y", "stage")}
    changed = {k for k in keys if content(old.get(k, {})) != content(new.get(k, {}))}
    impacted = set(changed)
    while True:
        more = {n["id"] for n in before + after if n["parentId"] in impacted
                or impacted.intersection(n["dependsOn"])} - impacted
        if not more:
            return sorted(changed), sorted(impacted)
        impacted.update(more)


def revise(state, nodes, ai=False):
    before = state["nodes"]
    old = index(before)
    schedule(nodes)
    for node in nodes:
        prev = old.get(node["id"], {})
        if not ai:
            # Manual layout and form edits cannot forge model source evidence.
            node["technical"] = prev.get("technical")
        if not node.get("technical") or node["kind"] != "requirement":
            node.pop("technical", None)
        if ai:
            for field in ("x", "y"):
                node[field] = prev.get(field)
        if node["status"] == "confirmed" or (ai and prev.get("status") == "confirmed"
                                              and node["status"] == "pending"):
            node["status"] = prev.get("status", "pending")
    changed, impacted = affected(before, nodes)
    for node in nodes:
        if node["id"] in impacted and node["status"] == "confirmed":
            node["status"] = "pending"
    new = index(nodes)
    for key in state["links"]:
        check(new.get(key, {}).get("kind") == "requirement",
              "已同步需求需保留关联，请改为暂缓或已排除。已有卡片不会自动撤回。")
    # Retain outstanding impact across follow-up questions and layout-only edits.
    outstanding = {k for k in state["impacted"] if k in new}
    outstanding.update(k for k in impacted if k in new and
                       (k in state["links"] or old.get(k, {}).get("status") == "confirmed"))
    state.update(nodes=nodes, changed=changed, impacted=sorted(outstanding),
                 removed=[old[k]["title"] for k in changed if k not in new])


def confirm(state, ids):
    items = index(state["nodes"])
    check(ids, "请选择需要确认的需求")
    for key in ids:
        n = items.get(key)
        check(n and n["kind"] == "requirement" and n["status"] == "pending", "仅可确认待澄清的具体需求")
        check(all(n[f] for f in ("scope", "objective", "acceptance")), f"{n['title']} 缺少范围、目标或验收标准")
        n["status"] = "confirmed"
    state["changed"] = ids


def agreement_text(agreement):
    sections = []
    if agreement["standards"]:
        sections.append("项目规范\n" + agreement["standards"])
    for api in agreement["interfaces"]:
        sections.append(f"通用接口 · {api['name']}\n输入 · {api['inputs']}\n输出 · {api['outputs']}\n错误与兼容 · {api['errors']}")
    return "".join("\n\n" + part for part in sections)


def update_agreement(state, value):
    check(value is not None, "请提交项目规范和通用接口")
    names = [api.name for api in value.interfaces]
    check(len(set(names)) == len(names), "通用接口名称重复，请合并为一份契约")
    agreement = value.model_dump()
    check(len(agreement_text(agreement)) <= 3000, "项目规范和通用接口合计过长，请精简至 3000 字以内（含标题）")
    if state["agreement"] == agreement:
        return False
    impacted = set(state["impacted"])
    changed = []
    for node in state["nodes"]:
        if node["kind"] != "requirement":
            continue
        if node["status"] == "confirmed" or node["id"] in state["links"]:
            impacted.add(node["id"])
        if node["status"] == "confirmed":
            node["status"] = "pending"
            changed.append(node["id"])
    state.update(agreement=agreement, impacted=sorted(impacted), changed=changed, removed=[])
    return True


def describe(items, node):
    path = []
    parent = node["parentId"]
    while parent:
        path.append(items[parent]["title"])
        parent = items[parent]["parentId"]
    return "\n\n".join([" / ".join(reversed(path)), "功能范围\n" + node["scope"],
                        "实现目标\n" + node["objective"], "验收标准\n" + node["acceptance"]])


def publish(conn, state):
    repo = state["repo"]
    check(kanban.board_source(conn, repo) == "local", "当前是 GitHub 看板。请在本地看板规划并同步，未创建远程 Issue。")
    items = index(state["nodes"])
    ready = [n for n in items.values() if n["status"] == "confirmed" and n["kind"] == "requirement"]
    check(ready, "尚无已确认的需求")
    links = state["links"]
    for n in ready:
        check(all(items[d]["status"] == "confirmed" for d in n["dependsOn"]),
              f"{n['title']} 的前置需求尚未确认")
        links.setdefault(n["id"], {"id": uuid4().hex, "key": f"R{len(links)+1}"})
    now = kanban._now()
    changed = []
    advice = coordinate(ready)
    ordered = sorted(ready, key=lambda n: advice[n["id"]]["wave"])
    for n in ordered:
        link = links[n["id"]]
        detail = describe(items, n) + agreement_text(state["agreement"]) + handoff(items, n, advice[n["id"]])
        check(len(detail) <= 5000, f"{n['title']} 的说明与技术规划超过 5000 字，请精简后同步")
        fields = dict(title=n["title"], detail=detail, priority=n["priority"], stage=n["stage"],
                      depends_on=json.dumps([links[d]["key"] for d in n["dependsOn"]]))
        if "published" in link:
            row = conn.execute("SELECT * FROM requirement WHERE id=? AND deleted_at=''", (link["id"],)).fetchone()
            check(row and all(row[k] == v for k, v in link["published"].items()),
                  "看板卡片已被修改或移除，未覆盖看板内容")
            if fields == link["published"]:
                continue
            conn.execute("""UPDATE requirement SET title=?,detail=?,priority=?,stage=?,depends_on=?,updated=?
                            WHERE id=?""", (*fields.values(), now, link["id"]))
            conn.execute("UPDATE wb_main_agent SET requirement_title=? WHERE requirement_id=?",
                         (n["title"], link["id"]))
        else:
            conn.execute("""INSERT INTO requirement
                (title,detail,priority,stage,depends_on,id,status,plan_group,plan_key,project_repo,position,created,updated)
                VALUES (?,?,?,?,?,?,'backlog',?,?,?,?,?,?)""",
                         (*fields.values(), link["id"], state["group"], link["key"], repo,
                          kanban._next_position(conn, "backlog"), now, now))
        changed.append(n["id"])
        link["published"] = fields
        link["acceptance"] = n["acceptance"]
    if changed:
        # Reuse only this plan's backlog slots. Preserve other projects and active tasks.
        slots = {r["id"]: r["position"] for r in conn.execute(
            "SELECT id,position FROM requirement WHERE plan_group=? AND status='backlog' AND deleted_at=''",
            (state["group"],))}
        ids = [links[n["id"]]["id"] for n in ordered if links[n["id"]]["id"] in slots]
        conn.executemany("UPDATE requirement SET position=? WHERE id=?",
                         zip(sorted(slots[key] for key in ids), ids))
    state.update(changed=changed, impacted=[key for key in state["impacted"]
                                          if key in items and items[key]["kind"] == "requirement"
                                          and items[key]["status"] != "confirmed"],
                 removed=[], undo=None)


def read(conn, repo, revision=None):
    row = conn.execute("SELECT snapshot FROM panorama WHERE repo=? AND revision<=? ORDER BY revision DESC LIMIT 1",
                       (repo, revision if revision is not None else 2**62)).fetchone()
    state = json.loads(row[0]) if row else dict(
        repo=repo, revision=0, nodes=[], links={}, messages=[], changed=[], impacted=[],
        removed=[], group=uuid4().hex[:12], undo=None)
    state.setdefault("agreement", {"standards": "", "interfaces": []})
    return state


def blank_state(repo, agreement=None):
    return dict(
        repo=repo, revision=0, nodes=[], links={}, messages=[], changed=[],
        impacted=[], removed=[], group=uuid4().hex[:12], undo=None,
        agreement=copy.deepcopy(agreement) if agreement is not None
        else {"standards": "", "interfaces": []},
    )


def analysis_has_content(state):
    return bool(state.get("nodes") or state.get("messages"))


def archive_title(state):
    goal = next((n for n in state.get("nodes", [])
                 if n.get("kind") == "goal" and str(n.get("title") or "").strip()), None)
    if goal:
        return " ".join(str(goal["title"]).split())[:120]
    message = next((m.get("content") for m in reversed(state.get("messages", []))
                    if m.get("role") == "user" and str(m.get("content") or "").strip()), "")
    if message:
        return " ".join(str(message).split())[:120]
    return "未命名分析"


def archived_state(state):
    snapshot = copy.deepcopy(state)
    snapshot.update(changed=[], impacted=[], removed=[], undo=None)
    return snapshot


def save_archive(conn, repo, state):
    archive_id = uuid4().hex
    nodes = state.get("nodes", [])
    requirements = sum(n.get("kind") == "requirement" for n in nodes)
    conn.execute("""INSERT INTO panorama_archive
        (id,repo,title,archived_at,node_count,requirement_count,message_count,snapshot)
        VALUES (?,?,?,?,?,?,?,?)""",
                 (archive_id, repo, archive_title(state), kanban._now(), len(nodes),
                  requirements, len(state.get("messages", [])),
                  json.dumps(archived_state(state), ensure_ascii=False)))
    return archive_id


def list_archives(conn, repo):
    return [dict(row) for row in conn.execute("""SELECT id,title,archived_at,node_count,
        requirement_count,message_count FROM panorama_archive
        WHERE repo=? ORDER BY archived_at DESC,rowid DESC""", (repo,))]


def archive_analysis(conn, state):
    check(analysis_has_content(state), "当前分析还没有可归档的内容")
    save_archive(conn, state["repo"], state)
    return blank_state(state["repo"], state.get("agreement"))


def restore_analysis(conn, state, archive_id):
    archive_id = str(archive_id or "").strip()
    check(bool(archive_id), "请选择要调出的归档分析")
    row = conn.execute(
        "SELECT snapshot FROM panorama_archive WHERE id=? AND repo=?",
        (archive_id, state["repo"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "找不到这份归档分析，可能已被调出")
    swapped = analysis_has_content(state)
    if swapped:
        save_archive(conn, state["repo"], state)
    try:
        restored = json.loads(row["snapshot"])
    except (TypeError, ValueError):
        raise HTTPException(422, "这份归档分析已损坏，无法调出") from None
    if not isinstance(restored, dict):
        raise HTTPException(422, "这份归档分析已损坏，无法调出")
    restored.update(
        repo=state["repo"],
        group=restored.get("group") or uuid4().hex[:12],
        agreement=copy.deepcopy(state.get("agreement", {"standards": "", "interfaces": []})),
        changed=[], impacted=[], removed=[], undo=None,
    )
    conn.execute("DELETE FROM panorama_archive WHERE id=? AND repo=?", (archive_id, state["repo"]))
    return restored, swapped


def example_available(conn, state):
    if state["revision"] or state["repo"] or state["nodes"] or state["messages"]:
        return False
    context = runtime_isolation.discover_worktree()
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    return bool(context.is_linked and path and
                Path(path).resolve().parent == context.root / runtime_isolation.WORKTREE_DATABASE_RELATIVE)


def view(conn, state):
    cards = {}
    links = {link["id"]: key for key, link in state["links"].items()}
    if links:
        # A snapshot has at most 200 nodes. Fetch linked cards and tasks in two bounded reads.
        params = ",".join("?" for _ in links)
        by_agent = {}
        for row in conn.execute(f"""SELECT r.id,r.status,COALESCE(NULLIF(a.worktree_path,''),r.worktree) AS worktree,
                                    r.deleted_at,a.id AS agent
                                    FROM requirement r LEFT JOIN wb_main_agent a ON r.id=a.requirement_id
                                    WHERE r.id IN ({params})""", tuple(links)):
            card = cards.setdefault(links[row["id"]], dict(row, tasks=[]))
            if card["agent"]:
                by_agent[card["agent"]] = card
        if by_agent:
            params = ",".join("?" for _ in by_agent)
            for task in conn.execute(f"SELECT agent_id,title,status FROM wb_main_agent_task WHERE agent_id IN ({params})",
                                     tuple(by_agent)):
                by_agent[task["agent_id"]]["tasks"].append(dict(title=task["title"], status=task["status"]))
    history = [dict(r) for r in conn.execute(
        "SELECT revision,action,created FROM panorama WHERE repo=? ORDER BY revision DESC", (state["repo"],))]
    return dict(state, cards=cards, history=history, planning=coordinate(state["nodes"]),
                source=kanban.board_source(conn, state["repo"]),
                archives=list_archives(conn, state["repo"]), exampleAvailable=example_available(conn, state))


def current(conn, body=None):
    repo = kanban.get_board_settings(conn)["repo"]
    state = read(conn, repo)
    if body and (repo != body.repo or state["revision"] != body.revision):
        raise HTTPException(409, "看板项目或版本已变化，请刷新后重试")
    return state


def register(app, connect, model_session, provider_error):
    @app.get("/api/panorama")
    def get_plan(revision: int | None = None):
        with connect() as conn:
            state = current(conn)
            return view(conn, state if revision is None else read(conn, state["repo"], revision))

    @app.post("/api/panorama")
    def update_plan(body: Action, request: Request):
        if body.action == "chat":
            with connect() as conn:
                snapshot = current(conn, body)
            from panorama_ai import analyze
            check(body.text.strip() or body.document, "请输入需求或选择文档")
            session = model_session(request, body.connection)
            try:
                answer = analyze(session, snapshot["nodes"], snapshot["messages"], body.text,
                                 body.focus, body.document, snapshot["repo"], snapshot["agreement"])
                proposal = TypeAdapter(list[Node]).validate_python(answer["nodes"])
            except ValidationError:
                raise HTTPException(422, "模型返回的需求节点格式有误，请重试") from None
            except (httpx.HTTPError, providers.ProviderError) as error:
                raise HTTPException(502, provider_error(error)) from None
            except ValueError as error:
                raise HTTPException(422, str(error)) from None
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            state = current(conn, body)
            swapped = False
            if body.action == "undo":
                check(state["undo"] is not None, "没有可撤销的更改")
                previous = read(conn, body.repo, state["undo"])
                previous["changed"], previous["impacted"] = affected(state["nodes"], previous["nodes"])
                state = previous
            elif body.action == "archive":
                state = archive_analysis(conn, state)
            elif body.action == "restore":
                state, swapped = restore_analysis(conn, state, body.archive_id)
            else:
                state["undo"] = body.revision
                if body.action == "example":
                    check(example_available(conn, state), "示例仅限空白的开发工作树默认看板")
                    from panorama_example import library
                    nodes, agreement = library()
                    update_agreement(state, Agreement.model_validate(agreement))
                    revise(state, [Node.model_validate(n).model_dump() for n in nodes], ai=True)
                elif body.action == "agreement":
                    if not update_agreement(state, body.agreement):
                        return view(conn, current(conn, body)) | {"changed": []}
                elif body.action == "confirm":
                    confirm(state, body.ids)
                elif body.action == "sync":
                    publish(conn, state)
                    if not state["changed"]:
                        return view(conn, current(conn, body)) | {"changed": []}
                elif body.action == "edit":
                    revise(state, [n.model_dump() for n in body.nodes])
                else:
                    revise(state, [n.model_dump() for n in proposal], True)
                    label = (body.document or {}).get("name", "")
                    state["messages"] = (state["messages"] + [
                        dict(role="user", content=(label + "\n" + body.text).strip()),
                        dict(role="assistant", content=answer["reply"])])[-30:]
            state["revision"] = body.revision + 1
            conn.execute("INSERT INTO panorama VALUES (?,?,?,?,?)",
                         (body.repo, state["revision"], body.action, kanban._now(),
                          json.dumps(state, ensure_ascii=False)))
            result = view(conn, state)
            if body.action == "restore":
                result["swapped"] = swapped
            return result
