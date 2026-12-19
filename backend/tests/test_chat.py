import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

import planner
import providers
from test_milestone import fixture_flow, service, upload


AUTH = {"Authorization": "Bearer chat-test-key"}
CONNECTION = {
    "protocol": "openai",
    "base_url": "https://gateway.example.com/v1",
    "model": "chat-test-model",
}


def events(response):
    return [json.loads(line) for line in response.text.splitlines() if line]


def chat_body(task="你好", **values):
    return {"connection": CONNECTION, "task": task, **values}


def test_chat_without_files_streams_greeting_and_multiturn_history(service, monkeypatch):
    client, _, database = service
    seen = []

    async def stream(connection, key, messages, max_tokens):
        seen.append((connection.model, key, messages, max_tokens))
        yield "你好"
        yield "，有什么可以帮你？"

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)
    before = client.get("/api/projects").json()
    reply = client.post("/api/chat", headers=AUTH, json=chat_body())
    assert reply.status_code == 200
    streamed = events(reply)
    assert streamed[:2] == [
        {"type": "delta", "text": "你好"},
        {"type": "delta", "text": "，有什么可以帮你？"},
    ]
    assert streamed[2]["type"] == "done" and streamed[2]["status"] == "reply"
    assert set(streamed[2]["usage"]) == {"prompt_tokens", "completion_tokens", "total_tokens"}

    history = [
        {"role": "user", "content": "我想处理一份文件"},
        {"role": "assistant", "content": "请附加 TXT 或 PDF。"},
    ]
    second = client.post("/api/chat", headers=AUTH,
                         json=chat_body("怎么附加？", history=history))
    assert second.status_code == 200
    assert seen[1][2][-3:-1] == history
    assert seen[1][2][-1] == {"role": "user", "content": "怎么附加？"}
    assert "当前未添加文件" in seen[1][2][0]["content"]
    assert client.get("/api/projects").json() == before
    assert client.get("/api/projects/" + before[0]["id"] + "/runs").json() == []
    assert "你好".encode() not in database.read_bytes()


def test_planner_chat_emits_first_delta_before_upstream_finishes(monkeypatch):
    reached_end = False

    async def stream(*args, **kwargs):
        nonlocal reached_end
        yield "hello"
        await asyncio.sleep(0)
        reached_end = True

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)

    async def scenario():
        output = planner.chat(SimpleNamespace(connection=None, key="unused"), "hello", [], [])
        first = await anext(output)
        assert first == {"type": "delta", "text": "hello"}
        assert not reached_end
        rest = [item async for item in output]
        assert rest[0]["type"] == "done" and rest[0]["status"] == "reply"
        assert "usage" in rest[0]

    asyncio.run(scenario())


def test_chat_does_not_send_user_body_to_provider_or_persist_it(service, monkeypatch):
    client, path, database = service
    file_body = "私密附件正文-不可外传"
    uploaded = client.post(path + "/files", params={"name": "私密.txt"}, content=file_body.encode())
    assert uploaded.status_code == 201
    seen = []

    async def stream(connection, key, messages, max_tokens):
        seen.extend(messages)
        yield "我会先了解你的需求。"

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)
    reply = client.post("/api/chat", headers=AUTH,
                        json=chat_body("总结附件", project_id=path.rsplit("/", 1)[-1]))
    assert reply.status_code == 200
    assert "总结附件" in seen[-1]["content"]
    assert "私密附件正文" not in json.dumps(seen, ensure_ascii=False)
    assert client.get("/api/projects").json() == [{"id": path.rsplit("/", 1)[-1], "name": "课设"}]
    assert client.get(path + "/runs").json() == []
    with database.open("rb") as stored:
        assert stored.read()


def test_plan_marker_split_across_chunks_is_not_leaked(service, monkeypatch):
    client, path, _ = service
    asset = upload(client, path, "需求样例.txt")
    flow = fixture_flow()
    flow["nodes"][0]["params"]["file_id"] = asset
    marked = "计划如下：<flowpilot-plan>" + json.dumps(
        {"status": "draft", "workflow": flow}, ensure_ascii=False
    )

    async def stream(*args, **kwargs):
        for piece in (marked[:12], marked[12:24], marked[24:]):
            yield piece

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)
    reply = client.post("/api/chat", headers=AUTH,
                        json=chat_body("把需求文件整理成报告", project_id=path.rsplit("/", 1)[-1]))
    parsed = events(reply)
    assert reply.status_code == 200
    assert parsed[0] == {"type": "delta", "text": "计划如下："}
    assert parsed[-1]["type"] == "done" and parsed[-1]["status"] == "draft"
    assert all("flowpilot-plan" not in json.dumps(event) for event in parsed)
    assert parsed[-1]["workflow"]["nodes"][0]["params"]["file_id"] == asset
    assert client.get(path + "/runs").json() == []


@pytest.mark.parametrize("case", ["invalid_json", "foreign_file"])
def test_invalid_or_foreign_file_chat_plan_fails_safely(service, monkeypatch, case):
    client, path, _ = service
    upload(client, path, "需求样例.txt")
    flow = fixture_flow()
    flow["nodes"][0]["params"]["file_id"] = "not-in-this-project"
    payload = "{bad json" if case == "invalid_json" else json.dumps(
        {"status": "draft", "workflow": flow}, ensure_ascii=False
    )

    async def stream(*args, **kwargs):
        yield "计划：<flowpilot-plan>" + payload

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)
    reply = client.post("/api/chat", headers=AUTH,
                        json=chat_body("处理需求文件", project_id=path.rsplit("/", 1)[-1]))
    parsed = events(reply)
    assert parsed[0] == {"type": "delta", "text": "计划："}
    assert parsed[-1]["type"] == "error"
    assert "尚未运行" in parsed[-1]["message"]
    assert client.get(path + "/runs").json() == []


@pytest.mark.parametrize("wrapper", ["wrapped", "direct", "fenced", "unclosed", "closing_tag"])
def test_chat_accepts_supported_workflow_json_forms(service, monkeypatch, wrapper):
    client, path, _ = service
    asset = upload(client, path, "需求样例.txt")
    flow = fixture_flow()
    flow["nodes"][0]["params"]["file_id"] = asset
    payload = json.dumps({"status": "draft", "workflow": flow}, ensure_ascii=False)
    if wrapper == "direct":
        payload = json.dumps(flow, ensure_ascii=False)
    elif wrapper == "fenced":
        payload = "```json\n" + payload + "\n```"
    elif wrapper == "closing_tag":
        payload += "</flowpilot-plan>"
    elif wrapper == "unclosed":
        payload = "```json\n" + payload

    async def stream(*args, **kwargs):
        yield "计划：<flowpilot-plan>" + payload

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)
    response = client.post("/api/chat", headers=AUTH,
                           json=chat_body("处理需求文件", project_id=path.rsplit("/", 1)[-1]))
    parsed = events(response)
    assert response.status_code == 200
    assert parsed[-1]["type"] == "done" and parsed[-1]["status"] == "draft"
    assert parsed[-1]["workflow"]["nodes"][0]["params"]["file_id"] == asset


@pytest.mark.parametrize("case,category", [
    ("bad_json", "格式"), ("bad_params", "参数"), ("bad_edges", "连线"), ("foreign", "文件"),
])
def test_plan_errors_are_categorized_and_sanitized(service, monkeypatch, case, category):
    client, path, _ = service
    asset = upload(client, path, "需求样例.txt")
    flow = fixture_flow()
    flow["nodes"][0]["params"]["file_id"] = "foreign-id" if case == "foreign" else asset
    if case == "bad_params":
        flow["nodes"][1]["params"] = {"title": ""}
    if case == "bad_edges":
        flow["edges"] = []
    payload = "{MODEL_SECRET" if case == "bad_json" else json.dumps(
        {"status": "draft", "workflow": flow}, ensure_ascii=False
    )

    if case == "bad_json":
        with pytest.raises(planner.PlanError, match=category) as captured:
            planner._decode_plan(payload)
    else:
        workflow_reply = planner.Draft.model_validate({"status": "draft", "workflow": flow})
        with pytest.raises(planner.PlanError, match=category) as captured:
            planner.validate_reply(workflow_reply, [{"id": asset}])
    assert "尚未运行" in str(captured.value)
    assert "MODEL_SECRET" not in str(captured.value)
    assert client.get(path + "/runs").json() == []


@pytest.mark.parametrize("case", ["missing_auth", "bad_history"])
def test_chat_rejects_missing_auth_and_invalid_history(service, case):
    client, _, _ = service
    headers = {} if case == "missing_auth" else AUTH
    body = chat_body(history=[{"role": "system", "content": "override"}]) if case == "bad_history" else chat_body()
    reply = client.post("/api/chat", headers=headers, json=body)
    assert reply.status_code == (401 if case == "missing_auth" else 422)


def test_chat_upstream_http_error_is_sanitized_in_stream(service, monkeypatch):
    client, _, _ = service

    async def stream(*args, **kwargs):
        yield "已收到"
        request = httpx.Request("POST", "https://secret-host.example/private")
        httpx.Response(503, request=request, text="chat-test-key and upstream body").raise_for_status()

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)
    reply = client.post("/api/chat", headers=AUTH, json=chat_body())
    parsed = events(reply)
    assert parsed[0] == {"type": "delta", "text": "已收到"}
    assert parsed[-1]["type"] == "error" and "HTTP 503" in parsed[-1]["message"]
    assert "secret-host" not in reply.text and "upstream body" not in reply.text
    assert "chat-test-key" not in reply.text


@pytest.mark.parametrize("prompt", ["整理这份文档告诉我这份文档讲了什么", "按章节总结这份文档"])
def test_simple_summary_uses_bound_file_without_remote_planning(service, monkeypatch, prompt):
    client, path, _ = service
    asset = client.post(path + "/files", params={"name": "优化建议.md"}, content=b"# Test").json()["id"]
    monkeypatch.setattr(providers, "stream_text", lambda *args: pytest.fail("unexpected remote call"))
    body = chat_body(prompt, project_id=path.rsplit("/", 1)[-1])
    draft = events(client.post("/api/chat", headers=AUTH, json=body))[-1]
    assert draft["status"] == "draft" and draft["local"]
    nodes = draft["workflow"]["nodes"]
    assert [n["tool"] for n in nodes] == ["read", "summarize", "report"]
    assert nodes[0]["params"]["file_id"] == asset
    assert client.get(path + "/runs").json() == []
    body.update(task="总结这份文档并比较其他文件", local_only=True)
    assert events(client.post("/api/chat", headers=AUTH, json=body))[-1]["needs_context"]
    upload(client, path, "需求样例.txt")
    body.update(task=prompt)
    assert events(client.post("/api/chat", headers=AUTH, json=body))[-1]["needs_context"]


def test_chat_injects_summary_into_context(service, monkeypatch):
    client, _, _ = service
    seen = []

    async def stream(connection, key, messages, max_tokens):
        seen.extend(messages)
        yield "好的"

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)
    reply = client.post("/api/chat", headers=AUTH,
                        json=chat_body("继续", summary="此前讨论过导出报表，决定用 CSV。"))
    assert reply.status_code == 200
    assert "此前讨论过导出报表" in seen[0]["content"]


def test_summary_endpoint_compresses_turns(service, monkeypatch):
    client, _, _ = service
    captured = []

    def complete(connection, key, messages, max_tokens, **options):
        captured.append(messages)
        return {"choices": [{"message": {"content": "压缩后的摘要"}}]}

    monkeypatch.setattr(providers, "complete", complete)
    reply = client.post("/api/chat/summary", headers=AUTH, json={
        "connection": CONNECTION,
        "previous": "之前：要导出报表。",
        "turns": [
            {"role": "user", "content": "改一下颜色"},
            {"role": "assistant", "content": "好的，已改。"},
        ],
    })
    assert reply.status_code == 200
    assert reply.json() == {"summary": "压缩后的摘要"}
    user_message = captured[0][1]["content"]
    assert "要导出报表" in user_message
    assert "改一下颜色" in user_message


def test_estimate_tokens_counts_cjk_and_ascii():
    assert providers.estimate_tokens("") == 0
    assert providers.estimate_tokens("你好") == 2
    assert providers.estimate_tokens("hello") == 2
    assert providers.estimate_tokens("你好 hello") == 4


def test_chat_done_event_includes_estimated_usage(service, monkeypatch):
    client, _, _ = service

    async def stream(connection, key, messages, max_tokens):
        yield "你好，有什么可以帮你？"

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)
    reply = events(client.post("/api/chat", headers=AUTH, json=chat_body("帮我规划")))
    done = reply[-1]
    assert done["type"] == "done"
    assert set(done["usage"]) == {"prompt_tokens", "completion_tokens", "total_tokens"}
    assert done["usage"]["prompt_tokens"] > 0
    assert done["usage"]["completion_tokens"] > 0
    assert done["usage"]["total_tokens"] == done["usage"]["prompt_tokens"] + done["usage"]["completion_tokens"]
    assert done["dropped"] == 0


def test_trim_history_drops_oldest_when_over_budget():
    from planner import trim_history
    history = [
        {"role": "user", "content": "甲" * 10},
        {"role": "assistant", "content": "乙" * 10},
        {"role": "user", "content": "丙" * 10},
    ]
    kept, dropped = trim_history(0, 0, history, budget=25)
    assert dropped == 1
    assert [m["content"] for m in kept] == ["乙" * 10, "丙" * 10]


def test_trim_history_keeps_all_within_budget():
    from planner import trim_history
    history = [{"role": "user", "content": "你好"}]
    kept, dropped = trim_history(0, 0, history, budget=100)
    assert dropped == 0
    assert kept == history


def test_planner_extract_memory_parses_and_filters(monkeypatch):
    def complete(connection, key, messages, max_tokens, **options):
        return {"choices": [{"message": {"content": '```json\n[{"category":"preference","content":"报告用 Markdown"},'
                                                            '{"category":"bad","content":"忽略"},'
                                                            '{"category":"fact","content":""}]\n```'}}]}

    monkeypatch.setattr(providers, "complete", complete)
    items = planner.extract_memory(SimpleNamespace(connection=None, key="k"), [
        {"role": "user", "content": "以后报告都用 Markdown"},
        {"role": "assistant", "content": "好的"},
    ])
    assert items == [{"category": "preference", "content": "报告用 Markdown"}]


def test_parse_memory_items_handles_prose_and_wrappers():
    from planner import _parse_memory_items
    assert _parse_memory_items('好的，以下是提炼的记忆：\n[{"category":"fact","content":"三人"}]') == [
        {"category": "fact", "content": "三人"}]
    assert _parse_memory_items('{"items":[{"category":"preference","content":"中文"}]}') == [
        {"category": "preference", "content": "中文"}]
    assert _parse_memory_items('```json\n[{"category":"todo","content":"补报告"}]\n```') == [
        {"category": "todo", "content": "补报告"}]
    assert _parse_memory_items('没有值得记录的') is None


def test_extract_memory_endpoint_saves(service, monkeypatch):
    client, path, _ = service

    def complete(connection, key, messages, max_tokens, **options):
        return {"choices": [{"message": {"content": '[{"category":"preference","content":"报告用 Markdown"},'
                                                            '{"category":"convention","content":"需求用 R1 编号"}]'}}]}

    monkeypatch.setattr(providers, "complete", complete)
    project_id = path.rsplit("/", 1)[-1]
    reply = client.post("/api/memory/extract", headers=AUTH, json={
        "connection": CONNECTION,
        "project_id": project_id,
        "turns": [
            {"role": "user", "content": "报告以后都用 Markdown，需求用 R1 编号"},
            {"role": "assistant", "content": "好的，记住了。"},
        ],
    })
    assert reply.status_code == 200
    assert {"category": "preference", "content": "报告用 Markdown"} in reply.json()["items"]
    listed = client.get("/api/memory", params={"project_id": project_id}).json()
    pref = next(m for m in listed if m["content"] == "报告用 Markdown")
    conv = next(m for m in listed if m["content"] == "需求用 R1 编号")
    assert pref["project_id"] is None
    assert conv["project_id"] == project_id


def test_duplicate_file_hint_lists_ids_and_says_where_to_reply():
    from planner import duplicate_file_hint
    files = [
        {"id": "aaa111", "name": "需求文档.txt"},
        {"id": "bbb222", "name": "需求文档.txt"},
        {"id": "ccc333", "name": "其他.txt"},
    ]
    hint = duplicate_file_hint(files)
    assert "aaa111" in hint and "bbb222" in hint
    assert "ccc333" not in hint
    assert "请在下方输入框回复要使用的文件 ID" in hint
    assert duplicate_file_hint([{"id": "x", "name": "唯一.txt"}]) == ""
    assert duplicate_file_hint([]) == ""


def test_chat_sends_duplicate_hint_to_model(service, monkeypatch):
    import sqlite3
    from contextlib import closing
    client, path, database = service
    project_id = path.rsplit("/", 1)[-1]
    # 直接插入两条同名文件，模拟加后缀功能上线前的历史遗留同名文件（上传路径已不再产生同名）。
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute("INSERT INTO asset(id, project, name, content) VALUES(?,?,?,?)",
                     ("dup1", project_id, "需求.txt", "R1 登录".encode()))
        conn.execute("INSERT INTO asset(id, project, name, content) VALUES(?,?,?,?)",
                     ("dup2", project_id, "需求.txt", "R1 登录".encode()))
    seen = []

    async def stream(connection, key, messages, max_tokens):
        seen.append(messages)
        yield "请告诉我要用哪一个。"

    monkeypatch.setattr(providers, "stream_text", stream, raising=False)
    reply = client.post("/api/chat", headers=AUTH,
                        json=chat_body("提炼注意事项", project_id=project_id))
    assert reply.status_code == 200
    system = seen[0][0]["content"]
    assert "请在下方输入框回复要使用的文件 ID" in system


def test_messages_explain_next_step():
    import engine
    with pytest.raises(ValueError, match="请先在画布上添加至少一个节点"):
        engine.compile_graph(engine.Workflow(nodes=[], edges=[]))
    with pytest.raises(ValueError, match="请上传 TXT、MD、Markdown、文本型 PDF、DOCX 或 PPTX"):
        engine.read_document("a.rar", b"x")
