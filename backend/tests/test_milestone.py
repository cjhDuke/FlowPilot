import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from main import create_app

SAMPLES = Path(__file__).resolve().parent / "fixtures"


def fixture_flow(name="顺序"):
    return json.loads((SAMPLES / f"{name}.json").read_text(encoding="utf-8"))


@pytest.fixture
def service(tmp_path):
    database = tmp_path / "课程.sqlite3"
    with TestClient(create_app(database)) as client:
        project = client.post("/api/projects", json={"name": "课设"}).json()["id"]
        yield client, f"/api/projects/{project}", database


def upload(client, path, name):
    response = client.post(path + "/files", params={"name": name}, content=(SAMPLES / name).read_bytes())
    assert response.status_code == 201
    return response.json()["id"]


def test_frontend_assets_are_not_served_from_stale_cache(service):
    client, _, _ = service
    index = client.get("/")
    assert index.status_code == 200
    assert index.headers["cache-control"] == "no-store"
    assert "index-BZ97gVYu.js?v=glisse5" in index.text
    assert "collaboration.css?v=classic8" in index.text
    stylesheet = client.get("/collaboration.css?v=classic8")
    assert stylesheet.status_code == 200
    assert stylesheet.headers["cache-control"] == "no-store"
    vendor = client.get("/vendor/glisse.js?v=glisse5")
    assert vendor.status_code == 200
    assert vendor.headers["cache-control"] == "no-store"


def test_large_markdown_report(service):
    client, path, _ = service
    text = "# 第一章\n" + "资料内容\n" * 170_000 + "末尾内容"
    assert len(text.encode()) > 2 * 1024 * 1024
    uploaded = client.post(path + "/files?name=notes.md", content=text.encode())
    assert uploaded.status_code == 201
    flow = fixture_flow()
    flow["nodes"][0]["params"]["file_id"] = uploaded.json()["id"]
    run = execute(client, path, flow)
    assert run["status"] == "SUCCESS"
    assert text in run["steps"][-1]["output"]


def execute(client, path, flow):
    response = client.post(path+"/runs", json={"confirmed": True, "workflow": flow})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.parametrize("filename,expected", [("需求样例.txt", "按器材类别查询库存"), ("课程资料.pdf", "Chapter 2 - Scheduling")])
def test_round_trip(service, filename, expected):
    client, path, database = service
    flow = fixture_flow()
    flow["nodes"][0]["params"]["file_id"] = upload(client, path, filename)
    assert client.put(path+"/workflow", json=flow).json() == flow
    assert client.get(path+"/workflow").json() == flow
    assert client.post("/api/validate", json=flow).json()["order"] == ["read1", "report1"]
    run = execute(client, path, flow)
    assert run["status"] == "SUCCESS" and run["steps"][1]["inputs"] == [run["steps"][0]["output"]]
    url = "/api/runs/"+run["id"]
    assert expected in client.get(url+"/reports/report1").text
    flow["nodes"][1]["params"]["title"] = "重跑"
    client.put(path+"/workflow", json=flow).raise_for_status()
    with TestClient(create_app(database)) as reopened:
        assert reopened.get(path+"/workflow").json() == flow
        assert reopened.get(url).json()["snapshot"] != flow
        new = execute(reopened, path, flow)
        assert new["id"] != run["id"] and len(reopened.get(path+"/runs").json()) == 2
        assert reopened.get(url).json() == run


def test_diamond(service):
    client, path, _ = service
    flow = fixture_flow("分支汇合")
    flow["nodes"][0]["params"]["file_id"] = upload(client, path, "需求样例.txt")
    run = execute(client, path, flow)
    steps = {step["node"]: step for step in run["steps"]}
    assert run["status"] == "SUCCESS"
    assert steps["merge"]["inputs"] == [steps["right"]["output"],steps["left"]["output"]]
    assert steps["report1"]["output"].index("右支证据") < steps["report1"]["output"].index("左支证据")


@pytest.mark.parametrize("case,expected", [("环路","环路"),("自环","环路"),("未知","节点不存在"),("重复","连线重复"),("缺参","参数"),("工具","未注册"),("无依赖","上游"),("类型","类型不匹配")])
def test_invalid(service, case, expected):
    client, _, _ = service
    flow = fixture_flow("环路" if case == "环路" else "顺序")
    if case == "自环":
        flow["edges"].append({"source":"read1","target":"read1"})
    elif case == "未知":
        flow["edges"][0]["target"] = "missing"
    elif case == "重复":
        flow["edges"] *= 2
    elif case == "缺参":
        flow["nodes"][1]["params"] = {}
    elif case == "工具":
        flow["nodes"][1]["tool"] = "unknown"
    elif case == "无依赖":
        flow["edges"] = []
    elif case == "类型":
        flow["nodes"].append({"id":"other","tool":"section","params":{"heading":"标题"}})
        flow["edges"].append({"source":"report1","target":"other"})
    response = client.post("/api/validate", json=flow)
    assert response.status_code == 422 and expected in response.json()["detail"]


def test_cycle_preserves_workflow_and_run_history(service):
    client, path, _ = service
    original = fixture_flow()
    client.put(path + "/workflow", json=original).raise_for_status()
    cycle = fixture_flow("环路")
    saved = client.put(path + "/workflow", json=cycle)
    assert saved.status_code == 422 and "环路" in saved.json()["detail"]
    assert client.get(path + "/workflow").json() == original
    run = client.post(path + "/runs", json={"confirmed": True, "workflow": cycle})
    assert run.status_code == 422 and "环路" in run.json()["detail"]
    assert client.get(path + "/runs").json() == []


def test_failure_and_independent_branch(service):
    client, path, _ = service
    flow = fixture_flow()
    flow["nodes"].append({"id":"independent","tool":"read","params":{"file_id":upload(client,path,"课程资料.pdf")}})
    run = execute(client,path,flow)
    steps = {step["node"]:step for step in run["steps"]}
    assert run["status"] == "FAILED"
    assert "不存在" in steps["read1"]["error"] and steps["read1"]["status"] == "FAILED"
    assert steps["report1"]["status"] == "SKIPPED" and steps["independent"]["status"] == "SUCCESS"
    assert client.get("/api/runs/"+run["id"]+"/reports/report1").status_code == 404


def test_project_boundaries(service):
    client, path, _ = service
    assert set(client.get("/api/tools").json()) == {"read","section","join","report","summarize","extract","prioritize","aggregate","identify","risk","acceptance","review"}
    assert client.patch(path,json={"name":"新名称"}).json()["name"] == "新名称"
    assert client.patch(path, json={"name": "新名称"}).status_code == 200
    assert client.post(path+"/files?name=a.csv",content=b"a").status_code == 415
    assert client.post(path+"/files?name=a.txt",content=b"a"*(20*1024*1024)).status_code == 201
    assert client.post(path+"/files?name=too-large.txt",content=b"a"*(20*1024*1024+1)).status_code == 413
    asset = upload(client,path,"需求样例.txt")
    other = client.post("/api/projects",json={"name":"另一个项目"}).json()["id"]
    flow = fixture_flow()
    flow["nodes"][0]["params"]["file_id"] = asset
    assert execute(client,"/api/projects/"+other,flow)["status"] == "FAILED"
    assert client.delete(path).status_code == 204 and client.get(path+"/files").status_code == 404
    assert client.patch(path, json={"name": "新名称"}).status_code == 404
    assert client.put(path + "/workflow", json=flow).status_code == 404
    assert client.delete(path).status_code == 404


def test_delete_file(service):
    client, path, _ = service
    first = upload(client, path, "需求样例.txt")
    second = upload(client, path, "课程资料.pdf")
    assert len(client.get(path + "/files").json()) == 2
    result = client.delete(path + "/files/" + first)
    assert result.status_code == 200
    assert result.json()["deleted"] is True
    assert result.json()["referenced_nodes"] == []
    remaining = client.get(path + "/files").json()
    assert [item["id"] for item in remaining] == [second]
    # 删除不存在的或不属于本项目的文件文件返回 404
    assert client.delete(path + "/files/" + first).status_code == 404
    other = client.post("/api/projects", json={"name": "另一个"}).json()["id"]
    third = upload(client, f"/api/projects/{other}", "需求样例.txt")
    assert client.delete(path + "/files/" + third).status_code == 404


def test_delete_referenced_file_reports_and_reupload_relocates(service):
    client, path, _ = service
    asset = upload(client, path, "需求样例.txt")
    # 保存一个 read 节点指向该文件的工作流
    flow = fixture_flow()
    flow["nodes"][0]["params"]["file_id"] = asset
    assert client.put(path + "/workflow", json=flow).status_code == 200
    # 删除被读取节点引用的文件，应报告被引用的节点
    result = client.delete(path + "/files/" + asset)
    assert result.status_code == 200
    assert result.json()["referenced_nodes"] == ["read1"]
    # 重新上传同名文件，应自动把悬空的 read 节点改绑到新文件
    reuploaded = client.post(path + "/files", params={"name": "需求样例.txt"},
                             content=(SAMPLES / "需求样例.txt").read_bytes())
    assert reuploaded.status_code == 201
    assert reuploaded.json()["relocated_nodes"] == ["read1"]
    updated = client.get(path + "/workflow").json()
    assert updated["nodes"][0]["params"]["file_id"] == reuploaded.json()["id"]


def test_upload_same_name_gets_suffix(service):
    client, path, _ = service
    a = client.post(path + "/files", params={"name": "需求样例.txt"}, content=b"first")
    assert a.json()["name"] == "需求样例.txt"
    b = client.post(path + "/files", params={"name": "需求样例.txt"}, content=b"second")
    assert b.json()["name"] == "需求样例(1).txt"
    c = client.post(path + "/files", params={"name": "需求样例.txt"}, content=b"third")
    assert c.json()["name"] == "需求样例(2).txt"
    names = [item["name"] for item in client.get(path + "/files").json()]
    assert names == ["需求样例.txt", "需求样例(1).txt", "需求样例(2).txt"]
