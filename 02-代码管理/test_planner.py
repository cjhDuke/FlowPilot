import json

import pytest

import planner
from test_milestone import fixture_flow, service, upload


def test_draft_is_editable_and_never_runs_on_generation(service, monkeypatch):
    client, path, _ = service
    asset = upload(client, path, "需求样例.txt")
    flow = fixture_flow()
    flow["nodes"][0]["params"]["file_id"] = asset

    def completion(key, messages, max_tokens, **options):
        assert key == "session-test"
        payload = json.loads(messages[1]["content"])
        assert payload["files"] == [{"id": asset, "name": "需求样例.txt"}]
        assert payload["tools"] == planner.TOOLS and options["response_format"]["type"] == "json_object"
        return {"choices": [{"message": {"content": json.dumps({"status": "draft", "workflow": flow})}}]}

    monkeypatch.setattr(planner, "chat_completion", completion)
    original = client.get(path + "/workflow").json()
    reply = client.post(path + "/plan", headers={"Authorization": "Bearer session-test"}, json={"task": "把需求样例做成报告"})
    assert reply.status_code == 200
    draft = reply.json()["workflow"]
    assert client.get(path + "/workflow").json() == original
    draft["nodes"][1]["params"]["title"] = "修改后的标题"
    assert client.post(path + "/runs", json={"workflow": draft, "confirmed": False}).status_code == 409
    assert client.get(path + "/runs").json() == []
    run = client.post(path + "/runs", json={"workflow": draft, "confirmed": True}).json()
    assert run["status"] == "SUCCESS" and run["steps"][-1]["output"].startswith("# 修改后的标题")


@pytest.mark.parametrize("case", ["clarify", "unsupported", "foreign_file", "unknown_tool", "missing_key"])
def test_no_executable_draft(service, monkeypatch, case):
    client, path, _ = service
    headers = {}
    if case == "missing_key":
        monkeypatch.setenv("DEEPSEEK_API_KEY", "unused-environment-key")
    else:
        headers["Authorization"] = "Bearer session-test"
        flow = fixture_flow()
        if case == "unknown_tool":
            flow["nodes"][1]["tool"] = "send_email"
        data = {"status": case, "message": "请选择文件" if case == "clarify" else "没有邮件工具"} if case in ("clarify","unsupported") else {"status":"draft","workflow":flow}
        monkeypatch.setattr(planner, "chat_completion", lambda *args, **kwargs: {"choices":[{"message":{"content":json.dumps(data)}}]})
    response = client.post(path + "/plan", headers=headers, json={"task":"处理文档"})
    if case in ("clarify", "unsupported"):
        assert response.json() == data
    else:
        assert response.status_code == (401 if case == "missing_key" else 502)
    assert client.get(path + "/runs").json() == []
