"""Synthetic, offline example for an empty linked development worktree."""


def library():
    api = dict(name="GET /stock", inputs="bookId · 必填字符串", outputs="available · 可借册数",
               errors="404 未收录，库存为零仍返回 200")
    nodes = [
        dict(id="library", kind="goal", title="社区图书馆"),
        dict(id="catalog", kind="module", parentId="library", title="馆藏服务"),
        dict(id="reader", kind="module", parentId="library", title="读者服务"),
        dict(id="stock", kind="requirement", parentId="catalog", title="查询库存",
             scope="按书号查询", objective="统一可借库存口径", acceptance="无库存返回 0",
             technical=dict(foundation=True, interfaces=[
                 dict(name=api["name"], mode="新建", contract="按 bookId 返回 available，未收录返回 404")])),
        dict(id="reserve", kind="requirement", parentId="reader", title="预约借书",
             dependsOn=["stock"], scope="读者预约", objective="避免超借", acceptance="库存为零时禁止预约"),
        dict(id="notify", kind="requirement", parentId="reader", title="到书提醒",
             dependsOn=["stock"], scope="缺书登记", objective="通知等待读者", acceptance="库存恢复时只提醒一次"),
    ]
    return nodes, dict(standards="库存数量以馆藏服务为准。", interfaces=[api])
