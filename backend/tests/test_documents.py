import json

import httpx
import pytest

import document_tools
from test_milestone import fixture_flow, service, upload


def test_business_run(service, monkeypatch):
    client, path, _ = service
    key = upload(client,path,"需求样例.txt")
    flow = fixture_flow()
    flow["nodes"][0]["params"]["file_id"] = key
    middle = [{"id":tool,"tool":tool,"params":{"level":"全部"} if tool=="aggregate" else {}} for tool in ("extract","prioritize","aggregate")]
    flow["nodes"][1:1] = middle
    flow["edges"] = [{"source":source["id"],"target":target["id"]} for source,target in zip(flow["nodes"],flow["nodes"][1:])]
    calls = []
    def model(key,messages,max_tokens,**options):
        assert key == "session-test"
        calls.append(messages[-1]["content"])
        items = [{"source":line,"task":"实现"+line.split(" ",1)[1]} for line in calls[-1].splitlines() if line.startswith("R")]
        return {"choices":[{"message":{"content":json.dumps({"items":items})}}]}
    monkeypatch.setattr(document_tools,"chat_completion",model)
    body = {"workflow":flow,"confirmed":True}
    assert client.post(path+"/runs",json=body).status_code == 409
    assert not calls and not client.get(path+"/runs").json()
    approved = dict(body,allow_external=True)
    assert client.post(path+"/runs",json=approved).status_code == 401
    assert not calls and not client.get(path+"/runs").json()
    run = client.post(path+"/runs",headers={"Authorization":"Bearer session-test"},json=approved).json()
    assert "session-test" not in json.dumps(run)
    assert len(calls)==1 and run["status"]=="SUCCESS"
    report = client.get("/api/runs/"+run["id"]+"/reports/report1").text
    assert report.index("需求原文：R2") < report.index("需求原文：R1") < report.index("需求原文：R3")
    assert all(f"{rank} 1" in report for rank in ("高","中","低"))
    assert "需求原文：R1" not in document_tools.aggregate(run["steps"][2]["output"],"高")


@pytest.mark.parametrize("failure,count", [("timeout",2),("auth",1),("bad_quote",1)])
def test_retry_and_evidence_boundary(monkeypatch, failure, count):
    calls = []
    def model(*args,**kwargs):
        calls.append(1)
        if failure=="timeout":
            raise httpx.ReadTimeout("test timeout")
        if failure=="auth":
            request = httpx.Request("POST","https://invalid.test")
            raise httpx.HTTPStatusError("401",request=request,response=httpx.Response(401))
        return {"choices":[{"message":{"content":json.dumps({"chapters":[{"heading":"全文","points":[{"source":"虚构","point":"知识点"}]}]})}}]}
    monkeypatch.setattr(document_tools,"chat_completion",model)
    with pytest.raises((ValueError,httpx.HTTPError)):
        document_tools.summarize("章节：实际文字", "test-only")
    assert len(calls)==count


def test_summary_keeps_source_in_its_chapter(monkeypatch):
    parts = ["第一章","边连接节点。","第二章","汇合等待所有前置完成。"]
    def chapter(title,source):
        return {"heading":title,"points":[{"point":source,"source":source}]}
    data = {"chapters":[chapter(parts[0],parts[1]),chapter(parts[2],parts[3])]}
    monkeypatch.setattr(document_tools,"chat_completion",lambda *args,**kwargs: {"choices":[{"message":{"content":json.dumps(data)}}]})
    text = "\n".join(parts)
    output = document_tools.summarize(text, "test-only")
    assert output.index("第一章") < output.index("边连接节点") < output.index("第二章") < output.index("汇合等待")
    data["chapters"][0]["points"][0]["source"] = parts[3]
    with pytest.raises(ValueError,match="无法在原文定位"):
        document_tools.summarize(text, "test-only")


@pytest.mark.parametrize(("content", "finish_reason", "message"), [
    ("", "stop", "空内容"),
    ('{"chapters":[', "length", "截断"),
    ("", "content_filter", "内容过滤"),
    ("not json", "stop", "JSON 格式无效"),
    ('{"unexpected":true}', "stop", "缺少必需字段"),
])
def test_structured_format_errors_are_sanitized_and_not_retried(
    monkeypatch, content, finish_reason, message
):
    calls = []

    def model(*args, **kwargs):
        calls.append(1)
        return {"choices": [{"message": {"content": content}, "finish_reason": finish_reason}]}

    monkeypatch.setattr(document_tools, "chat_completion", model)
    with pytest.raises(ValueError) as error:
        document_tools.structured("text", "instruction", document_tools.Outline, "secret-key")
    assert message in str(error.value)
    assert "secret-key" not in str(error.value)
    assert "ValidationError" not in str(error.value)
    assert "请重试或更换模型" in str(error.value)
    assert len(calls) == 1


def test_structured_accepts_single_json_code_fence(monkeypatch):
    payload = {"chapters": [{"heading": "全文", "points": [{"point": "要点", "source": "原文"}]}]}
    content = "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"
    monkeypatch.setattr(
        document_tools,
        "chat_completion",
        lambda *args, **kwargs: {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]},
    )
    result = document_tools.structured("原文", "instruction", document_tools.Outline, "test-only")
    assert result.chapters[0].points[0].source == "原文"
