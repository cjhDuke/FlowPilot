import json
import re
import socket
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from uuid import uuid4

import uvicorn
from playwright.sync_api import expect, sync_playwright

from main import create_app

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "04-测试与验收" / "样例"


def verify(page, address, evidence):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def reject_dialog(dialog):
        message = f"意外对话框 [{dialog.type}] {dialog.message}"
        errors.append(message)
        print(message, flush=True)
        dialog.dismiss()

    page.on("dialog", reject_dialog)
    page.goto(address)
    page.get_by_label("项目名称").fill("手工流程验收")
    page.get_by_role("button", name="新建项目").click()
    page.get_by_label("上传 TXT").set_input_files(SAMPLES / "需求样例.txt")
    expect(page.get_by_text("已上传：需求样例.txt")).to_be_visible()
    page.get_by_role("button", name="读取文档", exact=True).click()
    page.get_by_role("button", name="生成报告", exact=True).click()
    page.get_by_label("报告标题").fill("手工编排验收")
    def wire(source, target):
        page.get_by_label("起点").select_option(source)
        page.get_by_label("终点").select_option(target)
        page.get_by_role("button", name="添加连线").click()
    wire("read1","report1")
    page.get_by_role("button", name="保存工作流").click()
    expect(page.get_by_text("已保存工作流")).to_be_visible()
    page.reload()
    expect(page.locator(".react-flow__node")).to_have_count(2)
    page.locator('.react-flow__node[data-id="report1"]').click()
    expect(page.get_by_label("报告标题")).to_have_value("手工编排验收")
    with page.expect_download() as exported:
        page.get_by_role("button",name="导出 JSON").click()
    exported.value.save_as(evidence / "手工流程.json")
    wire("report1","read1")
    page.get_by_role("button", name=re.compile("校\\s*验")).click()
    expect(page.get_by_role("alert")).to_contain_text("环路")
    cycle = page.get_by_role("alert").inner_text()
    page.get_by_role("button",name="report1 → read1 ×").click()
    def execute(filename):
        page.get_by_role("button", name="检查并准备执行").click()
        with page.expect_response(lambda resp: resp.url.endswith("/runs") and resp.request.method=="POST") as response:
            page.get_by_role("button", name="确认并执行").click()
        data = response.value.json()
        (evidence / filename).write_text(json.dumps(data,ensure_ascii=False,indent=2), encoding="utf-8")
        return data
    run = execute("成功运行.json")
    assert run["status"] == "SUCCESS"
    expect(page.get_by_text("运行结束：SUCCESS")).to_be_visible()
    with page.expect_download() as downloaded:
        page.get_by_role("link", name="下载 Markdown 报告").click()
    downloaded.value.save_as(evidence / "下载报告.md")
    assert "按器材类别查询库存" in (evidence / "下载报告.md").read_text(encoding="utf-8")
    page.screenshot(path=evidence / "工作台.png",full_page=True)
    page.get_by_label("导入 JSON").set_input_files(SAMPLES / "分支汇合.json")
    expect(page.get_by_text("已导入")).to_be_visible()
    failed = execute("失败运行.json")
    assert failed["status"] == "FAILED" and failed["steps"][0]["status"] == "FAILED"
    expect(page.get_by_text(re.compile("ValueError: 读取失败"))).to_be_visible()
    page.locator('.react-flow__node[data-id="read1"]').click()
    page.get_by_label("来源文件").select_option(label="需求样例.txt")
    diamond = execute("分支汇合运行.json")
    assert diamond["status"] == "SUCCESS" and len(diamond["steps"]) == 5
    assert "右支证据" in diamond["steps"][-1]["output"]
    page.get_by_label("运行历史").select_option(failed["id"])
    expect(page.get_by_text(re.compile("ValueError: 读取失败"))).to_be_visible()
    assert not errors, errors
    (evidence / "浏览器结果.json").write_text(json.dumps({"browser":page.context.browser.version,"cycle":cycle,"passed":True,"page_errors":errors},ensure_ascii=False,indent=2),encoding="utf-8")


if __name__ == "__main__":
    evidence = ROOT / "04-测试与验收" / ("浏览器验收-"+uuid4().hex[:8])
    evidence.mkdir()
    with TemporaryDirectory() as temp, socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        server = uvicorn.Server(uvicorn.Config(create_app(Path(temp)/"test.sqlite3"), log_level="error"))
        thread = Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
        thread.start()
        try:
            with sync_playwright() as player:
                with player.chromium.launch(channel="msedge",headless=True) as browser:
                    verify(browser.new_page(viewport={"width":1440,"height":950}),f"http://127.0.0.1:{sock.getsockname()[1]}",evidence)
        finally:
            server.should_exit = True
            thread.join(10)
    print("浏览器验收通过：",evidence)
