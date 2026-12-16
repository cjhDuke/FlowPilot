import json

import httpx
import pytest

import agents
import document_tools
import engine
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


def test_summarize_long_multichapter_document(monkeypatch):
    ch1_text = "第一章 背景与目标\n\n" + "项目启动时必须完成核心架构设计与安全性校验。" * 150
    ch2_text = "第二章 功能规范\n\n" + "用户登录模块必须支持双因子认证并记录日志。" * 150
    doc_text = f"# 标题\n\n{ch1_text}\n\n{ch2_text}"
    
    calls = []
    def mock_chat_completion(api_key, messages, max_tokens, **options):
        calls.append((messages, max_tokens))
        content = messages[-1]["content"]
        if "第一章" in content and "第二章" in content:
            return {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}
        elif "第一章" in content:
            return {"choices": [{"message": {"content": json.dumps({
                "chapters": [{"heading": "第一章 背景与目标", "points": [{"point": "核心架构设计", "source": "项目启动时必须完成核心架构设计与安全性校验。"}]}]
            })}, "finish_reason": "stop"}]}
        elif "第二章" in content:
            return {"choices": [{"message": {"content": json.dumps({
                "chapters": [{"heading": "第二章 功能规范", "points": [{"point": "双因子认证", "source": "用户登录模块必须支持双因子认证并记录日志。"}]}]
            })}, "finish_reason": "stop"}]}
        else:
            return {"choices": [{"message": {"content": json.dumps({
                "chapters": [{"heading": "全文", "points": [{"point": "要点", "source": "项目启动时必须完成"}]}]
            })}, "finish_reason": "stop"}]}

    monkeypatch.setattr(document_tools, "chat_completion", mock_chat_completion)
    summary = document_tools.summarize(doc_text, "test-key")
    assert "第一章" in summary
    assert "第二章" in summary
    assert max(max_t for _, max_t in calls) == 8192


def test_summarize_truncation_fallback_and_sub_splitting(monkeypatch):
    ch_text = "第一章 长章节\n\n" + "这是第一句非常重要的原文内容，必须严格校验。\n\n" * 50
    calls = []
    def mock_chat(api_key, messages, max_tokens, **options):
        calls.append(1)
        if len(calls) == 1:
            return {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}
        return {"choices": [{"message": {"content": json.dumps({
            "chapters": [{"heading": "第一章 长章节", "points": [{"point": "要点1", "source": "这是第一句非常重要的原文内容，必须严格校验。"}]}]
        })}, "finish_reason": "stop"}]}

    monkeypatch.setattr(document_tools, "chat_completion", mock_chat)
    summary = document_tools.summarize(ch_text, "test-key")
    assert "第一章 长章节" in summary
    assert "这是第一句非常重要的原文内容，必须严格校验。" in summary


def test_extract_truncation_raises_error_without_default_task(monkeypatch):
    short_text = "R1: 无法再分的短文本"
    def mock_chat(api_key, messages, max_tokens, **options):
        return {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}
    monkeypatch.setattr(document_tools, "chat_completion", mock_chat)
    with pytest.raises(document_tools.TruncatedResponseError):
        document_tools.extract(short_text, "test-key")


def test_structured_normalization_and_thought_tags(monkeypatch):
    raw_response = "<think>思考过程...</think>\n```json\n{\"title\": \"第一章\", \"points\": [{\"summary\": \"知识点1\", \"quote\": \"原文内容\"}]}\n```"
    monkeypatch.setattr(document_tools, "chat_completion", lambda *a, **kw: {"choices": [{"message": {"content": raw_response}, "finish_reason": "stop"}]})
    res = document_tools.structured("原文内容", "inst", document_tools.Outline, "key")
    assert res.chapters[0].heading == "第一章"
    assert res.chapters[0].points[0].point == "知识点1"
    assert res.chapters[0].points[0].source == "原文内容"


def test_verify_quote_flexibility_and_boundaries(monkeypatch):
    text = "第一章\n\n主菜单配置：`upgrade_menu.gd` → 必须支持更新检查（版本号：v1.0）。"
    
    # Model returns slightly modified quote: -> instead of →, half-width punctuation, stripped backticks
    data = {
        "chapters": [
            {
                "heading": "第一章",
                "points": [
                    {
                        "point": "升级菜单",
                        "source": "主菜单配置: upgrade_menu.gd -> 必须支持更新检查(版本号:v1.0)."
                    }
                ]
            }
        ]
    }
    monkeypatch.setattr(document_tools, "chat_completion", lambda *a, **kw: {"choices": [{"message": {"content": json.dumps(data)}, "finish_reason": "stop"}]})
    summary = document_tools.summarize(text, "test-key")
    # Verify exact slice is autofilled in report
    assert "主菜单配置：`upgrade_menu.gd` → 必须支持更新检查（版本号：v1.0）。" in summary

    # PDF private use area and control char test
    pdf_text = "第二章\n\nr(t)=o+td,0\uf8fft<1 且 p:(p\x00p0)·N=0 计算"
    pdf_data = {
        "chapters": [
            {
                "heading": "第二章",
                "points": [
                    {
                        "point": "公式1",
                        "source": "r(t)=o+td,0t<1"
                    },
                    {
                        "point": "公式2",
                        "source": "p:(p-p0)·N=0"
                    }
                ]
            }
        ]
    }
    monkeypatch.setattr(document_tools, "chat_completion", lambda *a, **kw: {"choices": [{"message": {"content": json.dumps(pdf_data)}, "finish_reason": "stop"}]})
    summary_pdf = document_tools.summarize(pdf_text, "test-key")
    assert "r(t)=o+td,0\uf8fft<1" in summary_pdf or "r(t)=o+td,0t<1" in summary_pdf

    # Local tolerance test (chapter has 2 points: 1 valid, 1 broken)
    partial_text = "第三章\n\n正常原文内容要点一和要点二完全可以定位。而严重乱码不可定位公式123456789。"
    partial_data = {
        "chapters": [
            {
                "heading": "第三章",
                "points": [
                    {
                        "point": "要点1",
                        "source": "正常原文内容要点一和要点二完全可以定位。"
                    },
                    {
                        "point": "要点2",
                        "source": "严重乱码不可定位公式123456789不可识别"
                    }
                ]
            }
        ]
    }
    monkeypatch.setattr(document_tools, "chat_completion", lambda *a, **kw: {"choices": [{"message": {"content": json.dumps(partial_data)}, "finish_reason": "stop"}]})
    summary_partial = document_tools.summarize(partial_text, "test-key")
    assert "正常原文内容要点一和要点二完全可以定位。" in summary_partial
    assert "严重乱码" not in summary_partial

    # All points in chapter broken -> must raise ValueError
    all_broken_data = {
        "chapters": [
            {
                "heading": "第三章",
                "points": [
                    {
                        "point": "要点1",
                        "source": "完全虚构引用一"
                    },
                    {
                        "point": "要点2",
                        "source": "完全虚构引用二"
                    }
                ]
            }
        ]
    }
    monkeypatch.setattr(document_tools, "chat_completion", lambda *a, **kw: {"choices": [{"message": {"content": json.dumps(all_broken_data)}, "finish_reason": "stop"}]})
    with pytest.raises(ValueError, match="模型引用无法在原文定位"):
        document_tools.summarize(partial_text, "test-key")

    # Fictional quote test
    data_fictional = {
        "chapters": [
            {
                "heading": "第一章",
                "points": [
                    {
                        "point": "虚构",
                        "source": "虚构内容"
                    }
                ]
            }
        ]
    }
    monkeypatch.setattr(document_tools, "chat_completion", lambda *a, **kw: {"choices": [{"message": {"content": json.dumps(data_fictional)}, "finish_reason": "stop"}]})
    with pytest.raises(ValueError, match="模型引用无法在原文定位"):
        document_tools.summarize(text, "test-key")

    # Cross-chapter quote test (chapter 1 quoting chapter 2)
    text_multi = "第1章 第一章\n\n第2章 第二章"
    data_cross = {
        "chapters": [
            {
                "heading": "第1章 第一章",
                "points": [
                    {
                        "point": "跨章节",
                        "source": "第二章"
                    }
                ]
            },
            {
                "heading": "第2章 第二章",
                "points": [
                    {
                        "point": "正常",
                        "source": "第二章"
                    }
                ]
            }
        ]
    }
    monkeypatch.setattr(document_tools, "chat_completion", lambda *a, **kw: {"choices": [{"message": {"content": json.dumps(data_cross)}, "finish_reason": "stop"}]})
    with pytest.raises(ValueError, match="模型引用无法在原文定位"):
        document_tools.summarize(text_multi, "test-key")


def test_external_failure_falls_back_to_local(monkeypatch):
    text = "R1 学生可以按器材类别查询库存。\n"

    def boom(*args, **kwargs):
        raise httpx.ConnectError("网络不可用")

    monkeypatch.setattr(engine, "extract", boom)
    node = engine.Node(id="t", tool="extract", params={})
    result, degraded = engine.evaluate(node, [text], lambda fid: text, "key")
    assert degraded is True
    tasks = json.loads(result)
    assert tasks["items"][0]["task"] == "学生可以按器材类别查询库存。"


def test_summarize_has_no_local_fallback(monkeypatch):
    def boom(*args, **kwargs):
        raise httpx.ConnectError("网络不可用")

    monkeypatch.setattr(engine, "summarize", boom)
    node = engine.Node(id="t", tool="summarize", params={})
    with pytest.raises(httpx.ConnectError):
        engine.evaluate(node, ["任意文本"], lambda fid: "任意文本", "key")


def test_review_rejects_misaligned_finding_ids():
    task = agents.Task(source="R1 查询库存", task="查询库存")

    def handoff(role, ids):
        return agents.Handoff(
            role=role, tasks=[task],
            findings=[agents.Finding(id=i, source="R1 查询库存", observation="o", action="a") for i in ids],
        ).model_dump_json()

    with pytest.raises(ValueError, match="编号"):
        agents.review([handoff("risk", [1]), handoff("tester", [2])])


def test_assess_online_rejects_unlocatable_source(monkeypatch):
    raw = agents.TaskList(items=[agents.Task(source="R1 查询库存", task="查询库存")]).model_dump_json()

    def fake_structured(text, instruction, schema, api_key):
        return agents.Findings(items=[agents.Finding(id=1, source="虚构引用", observation="o", action="a")])

    monkeypatch.setattr(agents, "structured", fake_structured)
    with pytest.raises(ValueError, match="定位"):
        agents.assess("risk", raw, "DeepSeek", "key", "risk")


def test_review_emits_traceability_matrix():
    task = agents.Task(source="R1 查询库存", task="查询库存")
    risk = agents.Handoff(role="risk", tasks=[task],
                          findings=[agents.Finding(id=1, source="R1 查询库存", observation="风险点", action="建议")]).model_dump_json()
    tester = agents.Handoff(role="tester", tasks=[task],
                            findings=[agents.Finding(id=1, source="R1 查询库存", observation="操作", action="预期")]).model_dump_json()
    out = agents.review([risk, tester])
    assert "需求追踪矩阵" in out
    assert "| 查询库存 | 风险点 | 操作 | 预期 |" in out

