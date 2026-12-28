"""Seed a fresh dev database through the same local planning API as the UI."""
from pathlib import Path
import re
import subprocess
import sys

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from main import create_app


def seed(database):
    database = database.resolve()
    if database.parent != ROOT / "data" / "worktrees" or not re.fullmatch(
        r"sample-[0-9a-f]{32}\.sqlite3", database.name
    ):
        raise ValueError("仅允许使用开发样例专用路径")
    database.touch(exist_ok=False)
    repo = database.with_suffix("")
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, shell=False)
    with TestClient(create_app(database, start_auto_sync=False)) as client:
        client.put("/api/kanban/settings", json=dict(repo=str(repo), source="local")).raise_for_status()

        def act(action, **fields):
            plan = client.get("/api/panorama").raise_for_status().json()
            return client.post("/api/panorama", json=dict(
                repo=plan["repo"], revision=plan["revision"], action=action, **fields,
            )).raise_for_status().json()

        act("edit", nodes=[
            dict(kind="goal", id="campus", title="校园器材借用"),
            dict(kind="requirement", id="equipment", parentId="campus", title="按类别查询器材库存",
                 scope="学生和器材管理员共用查询入口", objective="快速判断可借数量",
                 acceptance="无库存时返回 0，并说明下一可借时间"),
        ])
        act("archive")

        act("agreement", agreement=dict(
            standards="库存不得为负。读者端和管理端统一使用 bookId，时间使用 UTC。",
            interfaces=[dict(name="GET /books/{bookId}/stock", inputs="bookId（字符串）",
                             outputs="available（非负整数）", errors="书目不存在返回 404，保留原字段名")],
        ))
        act("edit", nodes=[
            dict(kind="goal", id="library", title="社区图书馆预约借书"),
            dict(kind="requirement", id="stock", parentId="library", title="查询可借库存",
                 scope="读者和管理员共用库存接口", objective="返回当前可借数量",
                 acceptance="库存为 0 时返回 available=0，未知书目返回 404"),
            dict(kind="requirement", id="reserve", parentId="library", title="预约最后一本书",
                 scope="读者端预约", objective="防止超额预约", dependsOn=["stock"],
                 acceptance="两人同时预约最后一本书时仅一人成功，库存变为 0"),
        ])
        act("confirm", ids=["stock", "reserve"])
        act("sync")
        client.post("/api/kanban", json=dict(
            title="验收：编辑后后台保存需求",
            detail=(
                "修改标题或说明后保存，立即切到其他页面；"
                "右下角会显示进度，点开可查看当前阶段，完成后看板同步更新。"
            ),
            status="backlog",
            priority="medium",
            tags=["验收样例"],
            project_repo=str(repo),
        )).raise_for_status()


if __name__ == "__main__":
    seed(Path(sys.argv[1]))
