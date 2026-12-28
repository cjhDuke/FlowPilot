import json
import pytest
from fastapi.testclient import TestClient

from main import create_app
import panorama_ai
import panorama
import main_agents
import kanban


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "panorama.sqlite")) as service:
        yield service


def tree():
    base = dict(kind="requirement", parentId="m", scope="预约", objective="可借阅",
                acceptance="库存减少 1", status="confirmed")
    return [dict(id="g", kind="goal", title="图书馆"),
            dict(id="m", kind="module", title="借阅", parentId="g"),
            dict(base, id="a", title="查库存"),
            dict(base, id="b", title="借书", dependsOn=["a"])]


def act(client, action, code=200, **kwargs):
    plan = client.get("/api/panorama").json()
    body = dict(repo=plan["repo"], revision=plan["revision"], action=action)
    result = client.post("/api/panorama", json=body | kwargs, headers={"Authorization": "Bearer test"})
    assert result.status_code == code, result.text
    return result.json()


def test_example_isolated(client, tmp_path, monkeypatch):
    assert not client.get("/api/panorama").json()["exampleAvailable"]
    act(client, "example", 422)
    isolation = panorama.runtime_isolation
    context = isolation.WorktreeContext(tmp_path, tmp_path, None, None, True)
    monkeypatch.setattr(isolation, "discover_worktree", lambda *args: context)
    with TestClient(create_app(isolation.worktree_database_path(tmp_path))) as dev:
        assert dev.get("/api/panorama").json()["exampleAvailable"]
        plan = act(dev, "example")
        assert plan["agreement"]["interfaces"][0]["name"] == "GET /stock"
        assert [n["id"] for n in plan["nodes"] if "stock" in n["dependsOn"]] == ["reserve", "notify"]
        assert plan["planning"]["stock"]["wave"] == 1
        act(dev, "example", 422)
        assert not dev.get("/api/kanban").json()
        assert not act(dev, "undo")["nodes"]


def test_confirmation_publish_revise(client):
    plan = act(client, "edit", nodes=tree())
    assert plan["nodes"][2]["status"] == "pending"
    act(client, "sync", 422)
    act(client, "confirm", ids=["b"])
    act(client, "sync", 422)
    assert not client.get("/api/kanban").json()
    act(client, "confirm", ids=["a"])
    synced = act(client, "sync")
    assert not act(client, "sync")["changed"]
    cards = client.get("/api/kanban").json()
    assert len(cards) == 2 and cards[1]["stage"] == 2
    assert cards[1]["depends_on"] == [cards[0]["plan_key"]]
    assert "图书馆 / 借阅" in cards[0]["detail"]
    nodes = synced["nodes"]
    nodes[2]["x"] = 250
    assert act(client, "edit", nodes=nodes)["nodes"][2]["status"] == "confirmed"
    nodes[2]["acceptance"] = "不允许负库存"
    draft = act(client, "edit", nodes=nodes)
    assert draft["impacted"] == ["a", "b"]
    assert all(n["status"] == "pending" for n in draft["nodes"][2:])
    assert client.get("/api/kanban").json() == cards
    assert act(client, "undo")["nodes"][2]["acceptance"] == "库存减少 1"
    act(client, "edit", nodes=nodes)
    act(client, "confirm", ids=["a", "b"])
    assert act(client, "sync")["changed"] == ["a"]
    updated = client.get("/api/kanban").json()
    assert cards[0]["id"] == updated[0]["id"] and "负库存" in updated[0]["detail"]
    act(client, "undo", 422)
    assert client.get("/api/panorama?revision=1").json()["nodes"][2]["acceptance"] == "库存减少 1"


def test_project_agreement_precedes_analysis_and_requires_reconfirmation(client, monkeypatch):
    api = dict(name="GET /stock", inputs="bookId", outputs="available", errors="404 保留原错误码")
    agreement = dict(standards="日期使用 UTC", interfaces=[api])
    first = act(client, "agreement", agreement=agreement)
    assert not first["nodes"] and first["agreement"] == agreement
    assert act(client, "agreement", agreement=agreement)["revision"] == first["revision"]
    act(client, "agreement", 422, agreement=dict(agreement, interfaces=[api, api]))
    act(client, "agreement", 422, agreement=dict(agreement, interfaces=[dict(api, errors=" ")]))
    act(client, "agreement", 409, agreement=agreement, revision=0)

    def complete(session, request, *args, **kwargs):
        assert "GET /stock" in request[-1]["content"] and "日期使用 UTC" in request[-1]["content"]
        raw = json.dumps(dict(reply="已拆分", nodes=tree()))
        return {"choices": [dict(finish_reason="stop", message=dict(content=raw))]}

    monkeypatch.setattr(panorama_ai, "chat_completion", complete)
    act(client, "chat", text="图书馆")
    act(client, "confirm", ids=["a", "b"])
    act(client, "sync")
    cards = client.get("/api/kanban").json()
    assert all("日期使用 UTC" in c["detail"] and "404 保留原错误码" in c["detail"] for c in cards)
    changed = act(client, "agreement", agreement=dict(agreement, standards="日期使用本地时区"))
    assert changed["impacted"] == ["a", "b"]
    assert all(n["status"] == "pending" for n in changed["nodes"][2:])
    act(client, "sync", 422)
    assert client.get("/api/kanban").json() == cards
    restored = act(client, "undo")
    assert restored["agreement"] == agreement and restored["nodes"][2]["status"] == "confirmed"


def test_linked_cards_are_read_in_batches(client):
    nodes = tree()
    nodes.extend(dict(nodes[-1], id=f"x{i}") for i in range(48))
    act(client, "edit", nodes=nodes)
    act(client, "confirm", ids=[n["id"] for n in nodes[2:]])
    state = act(client, "sync")
    statements = []
    with client.app.state.connect() as conn:
        conn.set_trace_callback(statements.append)
        view = panorama.view(conn, state)
    assert len(view["cards"]) == 50
    assert len([s for s in statements if "FROM requirement r" in s or "FROM wb_main_agent_task" in s]) <= 2


def test_invalid_and_stale(client):
    nodes = tree()
    nodes[2]["dependsOn"] = ["b"]
    act(client, "edit", 422, nodes=nodes)
    nodes[2]["dependsOn"] = ["missing"]
    act(client, "edit", 422, nodes=nodes)
    nodes[2]["dependsOn"] = []
    nodes[2]["scope"] = " "
    act(client, "edit", nodes=nodes)
    act(client, "confirm", 422, ids=["b", "a"])
    act(client, "edit", 409, revision=0, nodes=[])
    act(client, "edit", 409, repo="other", nodes=[])
    assert act(client, "undo")["nodes"] == []


def test_model_cannot_confirm(client, monkeypatch):
    monkeypatch.setattr(panorama_ai, "analyze", lambda *args: dict(nodes=tree(), reply="如何验收？"))
    draft = act(client, "chat", text="图书馆")
    assert draft["messages"][-1]["content"] == "如何验收？"
    act(client, "sync", 422)
    act(client, "confirm", ids=["a", "b"])
    act(client, "sync")
    act(client, "edit", 422, nodes=tree()[:2])


def test_linked_execution_and_board_conflict(client, monkeypatch):
    monkeypatch.setattr(kanban.github_issues, "review_permission", lambda *a, **kw: {"allowed": True})
    act(client, "edit", nodes=tree())
    act(client, "confirm", ids=["a", "b"])
    published = act(client, "sync")
    card_id = published["links"]["b"]["id"]
    with client.app.state.connect() as conn:
        conn.execute("""INSERT INTO wb_main_agent
            (id,requirement_id,requirement_title,repo_root,branch,worktree_path,base_commit,context_json,created,updated)
            VALUES ('agent',?,'借书','repo','feat','repo-copy','base','{}','','')""", (card_id,))
        conn.execute("""INSERT INTO wb_main_agent_task
            (id,agent_id,title,task_type,instruction,executor_kind,executor_id,executor_name,created,updated)
            VALUES ('task','agent','库存检查','code','check','cli','cli','cli','','')""")
    nodes = published["nodes"]
    nodes[2]["acceptance"] = "库存必须为正"
    changed = act(client, "edit", nodes=nodes)
    assert changed["cards"]["b"]["tasks"][0]["title"] == "库存检查"
    assert changed["cards"]["b"]["worktree"] == "repo-copy"
    assert changed["links"]["a"]["acceptance"] == "库存减少 1"
    act(client, "confirm", ids=["a", "b"])
    assert client.patch("/api/kanban/" + card_id, json={"title": "看板独立编辑"}).is_success
    act(client, "sync", 422)
    cards = client.get("/api/kanban").json()
    assert "库存必须为正" not in cards[0]["detail"]
    assert cards[1]["title"] == "看板独立编辑"


def test_source_plan_reaches_agent_and_preserves_conflict_order(client, monkeypatch):
    nodes = tree()
    api = dict(name="stock", source="stock.py", mode="扩展", contract="bookId → Stock，缺失返回404")
    nodes[2]["technical"] = dict(foundation=True, files=["stock.py"], interfaces=[api], shared=["Stock.count"])
    nodes[3]["technical"] = dict(files=["reader.py"])
    nodes.extend([dict(nodes[3], id="c", title="还书", technical=dict(files=["return.py"])),
                  dict(nodes[3], id="d", title="借阅记录", technical=dict(files=["Reader.py"]))])
    source = dict(baseline="abcdef123456", files={"stock.py": ["stock"]})
    monkeypatch.setattr(panorama_ai, "inventory", lambda *args: source)

    def complete(session, request, *args, **kwargs):
        assert "stock.py" in request[-1]["content"]
        raw = json.dumps(dict(reply="已拆分", nodes=nodes))
        return {"choices": [dict(finish_reason="stop", message=dict(content=raw))]}

    monkeypatch.setattr(panorama_ai, "chat_completion", complete)
    draft = act(client, "chat", text="设计借阅")
    assert draft["planning"]["b"] == dict(wave=2, parallel=["c"], conflicts={"d": ["reader.py"]})
    assert draft["planning"]["d"]["wave"] == 3
    act(client, "confirm", ids=["a","b","c","d"])
    plan = act(client, "sync")
    assert not act(client, "sync")["changed"]
    card = next(c for c in client.get("/api/kanban").json() if c["id"] == plan["links"]["b"]["id"])
    packet = {"requirement": main_agents._requirement_context(card)}
    with client.app.state.connect() as conn:
        prompt = main_agents._context_text({"context_packet":packet}, conn, delegation_enabled=False)
    assert "沿用前置契约 stock" in prompt and "bookId → Stock" in prompt
    assert "可并行候选：还书" in prompt and "协调 借阅记录" in prompt
    api["contract"] = "bookId → StockV2"
    revised = act(client, "chat", text="改契约")
    assert set(revised["impacted"]) == {"a","b","c","d"}


def test_undo_preserved_after_redundant_sync(client):
    act(client, "edit", nodes=tree())
    act(client, "confirm", ids=["a", "b"])
    nodes = act(client, "sync")["nodes"]
    nodes[3]["priority"] = "high"
    act(client, "edit", nodes=nodes)
    assert not act(client, "sync")["changed"]
    assert act(client, "undo")["nodes"][3]["priority"] == "medium"


def test_archive_starts_fresh_analysis_and_preserves_recall(client):
    act(client, "archive", 422)
    agreement = dict(
        standards="库存不得为负",
        interfaces=[dict(name="GET /stock", inputs="bookId", outputs="available",
                         errors="404 保留原错误码")],
    )
    act(client, "agreement", agreement=agreement)
    act(client, "edit", nodes=tree())
    act(client, "confirm", ids=["a", "b"])
    published = act(client, "sync")

    archived = act(client, "archive")
    assert archived["nodes"] == [] and archived["messages"] == []
    assert archived["links"] == {}
    assert archived["agreement"] == agreement
    assert archived["group"] != published["group"]
    assert archived["history"][0]["action"] == "archive"
    assert len(archived["archives"]) == 1
    item = archived["archives"][0]
    assert item["title"] == "图书馆"
    assert item["node_count"] == 4 and item["requirement_count"] == 2
    assert item["message_count"] == 0
    act(client, "archive", 422)

    act(client, "edit", nodes=[dict(id="new-goal", kind="goal", title="全新设计")])
    restored = act(client, "restore", archive_id=item["id"])
    assert restored["swapped"] is True
    assert restored["nodes"] == published["nodes"]
    assert restored["links"] == published["links"]
    assert restored["agreement"] == agreement
    assert not act(client, "sync")["changed"]
    assert [archive["title"] for archive in restored["archives"]] == ["全新设计"]

    recalled = act(client, "restore", archive_id=restored["archives"][0]["id"])
    assert len(recalled["nodes"]) == 1
    assert {k: recalled["nodes"][0][k] for k in ("id", "kind", "title", "status")} == {
        "id": "new-goal", "kind": "goal", "title": "全新设计", "status": "pending",
    }
    assert [archive["title"] for archive in recalled["archives"]] == ["图书馆"]


def test_restore_rejects_unknown_archive_without_losing_current_design(client):
    act(client, "edit", nodes=[dict(id="g", kind="goal", title="当前设计")])
    before = client.get("/api/panorama").json()
    act(client, "restore", 404, archive_id="missing")
    after = client.get("/api/panorama").json()
    assert after["revision"] == before["revision"]
    assert after["nodes"] == before["nodes"]
    act(client, "restore", 422, archive_id=" ")
