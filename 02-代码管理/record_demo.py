import os
import socket
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import uvicorn
from playwright.sync_api import expect, sync_playwright

from main import create_app

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "04-测试与验收" / "样例"


def record(page, url):
    page.goto(url)
    def caption(text):
        page.evaluate("""text => { let caption=document.querySelector('#demo-caption'); if(!caption){caption=document.createElement('div');caption.id='demo-caption'; Object.assign(caption.style,{position:'fixed',bottom:'18px',left:'5%',maxWidth:'90%',padding:'10px 24px',background:'#123d36',color:'white',font:'20px Microsoft YaHei',zIndex:9999,pointerEvents:'none'});document.body.appendChild(caption)} caption.textContent=text }""",text)
        page.wait_for_timeout(1500)
    caption("FlowPilot 演示：用手工流程解释依赖、错误与修复")
    page.get_by_label("项目名称").fill("课堂演示")
    page.get_by_role("button",name="新建项目").click()
    page.get_by_label("上传 TXT").set_input_files(SAMPLES/"需求样例.txt")
    expect(page.get_by_text("已上传：需求样例.txt")).to_be_visible()
    caption("① 上传公开样例。文件留在当前项目，画布可以引用。")
    page.get_by_label("导入 JSON").set_input_files(SAMPLES/"分支汇合.json")
    expect(page.get_by_text("已导入")).to_be_visible()
    page.locator(".canvas").scroll_into_view_if_needed()
    caption("② 导入五节点流程：读取后分成两支，再合并生成报告。")
    def execute():
        page.get_by_role("button",name="检查并准备执行").click()
        caption("③ 本次节点和参数列出后，仍需点击确认才执行。")
        with page.expect_response(lambda response:response.request.method=="POST" and response.url.endswith("/runs")) as event:
            page.get_by_role("button",name="确认并执行").click()
        return event.value.json()
    failed = execute()
    assert failed["status"]=="FAILED"
    page.get_by_role("heading",name="03　运行详情").scroll_into_view_if_needed()
    caption("④ 第一次故意不绑定文件：读取失败，其余依赖节点跳过。")
    page.locator('.react-flow__node[data-id="read1"]').click()
    page.get_by_label("来源文件").select_option(label="需求样例.txt")
    caption("⑤ 选择刚上传的文件，只修改读取节点，再确认一次。")
    passed = execute()
    assert passed["status"]=="SUCCESS"
    link = page.get_by_role("link",name="下载 Markdown 报告")
    link.scroll_into_view_if_needed()
    with page.expect_download() as download:
        link.click()
    assert "R1" in Path(download.value.path()).read_text(encoding="utf-8")
    caption("⑥ 五个节点成功，Markdown 已实际下载。")
    page.get_by_label("运行历史").select_option(failed["id"])
    caption("⑦ 切回失败运行：旧错误仍在，重跑没有覆盖历史。")


if __name__=="__main__":
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH",str(Path(__file__).resolve().parent/"data"/"playwright-media"))
    with TemporaryDirectory() as temp,socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        server=uvicorn.Server(uvicorn.Config(create_app(Path(temp)/"demo.db"),log_level="error"))
        thread=Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
        thread.start()
        try:
            with sync_playwright() as player,player.chromium.launch(channel="msedge",headless=True) as browser:
                context=browser.new_context(viewport={"width":1440,"height":900},record_video_dir=temp,record_video_size={"width":1280,"height":800})
                page=context.new_page()
                record(page,f"http://127.0.0.1:{sock.getsockname()[1]}")
                context.close()
                page.video.save_as(ROOT/"06-演示与答辩"/"工作流成功与失败定位.webm")
        finally:
            server.should_exit=True
            thread.join(10)
