"""Run the two public demos or the frozen twenty-task evaluation, saving only that run's evidence."""
import argparse
import json
import os
import re
from copy import deepcopy
from getpass import getpass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi.testclient import TestClient
from engine import TOOLS
from main import create_app

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "04-测试与验收"
SAMPLES = EVIDENCE / "样例"
DEMOS = {
    "A": "读取需求样例.txt，提取功能需求并拆分开发任务，按规则计算优先级并汇总全部任务，输出开发计划报告。",
    "B": "读取课程资料.pdf，提炼每章的核心知识点并引用原文，按原章节顺序生成 Markdown 复习提纲。",
}


def save(path, value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf-8")


def call(client,path,task,edit=None,expected_external=None,expected_file=None):
    headers = {"Authorization": "Bearer " + os.environ["DEEPSEEK_API_KEY"]}
    record = {"task":task,"manual_edits":0}
    response = client.post(path+"/plan",headers=headers,json={"task":task})
    record.update(plan_http=response.status_code,first=response.json())
    if response.status_code!=200 or record["first"]["status"]!="draft":
        return record
    flow = deepcopy(record["first"]["workflow"])
    if edit:
        for node in flow["nodes"]:
            if node["tool"]=="report":
                node["params"]["title"] = edit
                record["manual_edits"] += 1
    external = [node["tool"] for node in flow["nodes"] if TOOLS[node["tool"]].get("external")]
    if expected_external is not None:
        sources = {node["params"]["file_id"] for node in flow["nodes"] if node["tool"]=="read"}
        if external != [expected_external] or sources != {expected_file}:
            record["execution_skipped"] = "草稿的模型节点或读取文件与本场景不符"
            return record
    saved = client.put(path+"/workflow",json=flow)
    if not saved.is_success:
        record.update(save_http=saved.status_code, save_error=saved.json())
        return record
    record["submitted_flow"] = flow
    response = client.post(path+"/runs",headers=headers if external else {},json={"confirmed":True,"allow_external":expected_external is not None,"workflow":flow})
    record["run_http"] = response.status_code
    record["run"] = response.json()
    if response.status_code==201:
        report_ids = {node["id"] for node in flow["nodes"] if node["tool"]=="report"}
        record["reports"] = {}
        for step in record["run"]["steps"]:
            if step["status"]=="SUCCESS" and step["node"] in report_ids:
                download = client.get("/api/runs/"+record["run"]["id"]+"/reports/"+step["node"])
                if download.is_success:
                    record["reports"][step["node"]] = download.text
                else:
                    record.setdefault("download_errors", {})[step["node"]] = download.status_code
    return record


def main(mode):
    directory = EVIDENCE / (mode+"-"+uuid4().hex[:8])
    directory.mkdir()
    with TemporaryDirectory() as temp, TestClient(create_app(Path(temp)/"db.sqlite3")) as client:
        def project(name):
            return "/api/projects/"+client.post("/api/projects",json={"name":name}).json()["id"]
        path = project("课程公开样例")
        empty = project("空项目")
        files = {}
        for name in ("需求样例.txt","课程资料.pdf"):
            res = client.post(path+"/files",params={"name":name},content=(SAMPLES/name).read_bytes())
            res.raise_for_status()
            files[name] = res.json()["id"]
        save(directory/"files.json", files)
        if mode=="demo":
            for case,task in DEMOS.items():
                if case == "A":
                    title, tool, file = "校园器材借用开发计划", "extract", "需求样例.txt"
                else:
                    title, tool, file = "DAG 课程复习提纲", "summarize", "课程资料.pdf"
                result = call(client,path,task,title,tool,files[file])
                save(directory/(case+".json"),result)
                reports = result.get("reports",{})
                if len(reports)==1:
                    (directory/(case+".md")).write_text(next(iter(reports.values())),encoding="utf-8")
                print(case,result.get("run",{}).get("status",result.get("execution_skipped","未执行")),flush=True)
        else:
            rows = [line.split("|")[1:-1] for line in (EVIDENCE/"第四周规划验收.md").read_text(encoding="utf-8").splitlines() if re.match(r"^\| \d{2} \|",line)]
            assert len(rows)==20
            for number,category,task,reference in rows:
                number = number.strip()
                result = call(client,empty if number=="18" else path,task.strip())
                result.update(category=category.strip(),frozen_reference=reference.strip())
                save(directory/(number+".json"),result)
                print(number,result["first"].get("status","ERROR"),result.get("run",{}).get("status","—"),flush=True)
                if result["plan_http"]!=200 and "HTTP 401" in str(result["first"]):
                    raise RuntimeError("认证失败，停止批次")
    print(directory)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode",choices=("demo","evaluation"))
    args = parser.parse_args()
    if not os.environ.get("DEEPSEEK_API_KEY"):
        os.environ["DEEPSEEK_API_KEY"] = getpass("本次公开样例测试的密钥（不回显或保存）：")
    main(args.mode)
