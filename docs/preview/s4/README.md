# S4 验收说明（多项目任务队列、取消与中断恢复）

2026-12-15 · Windows · 用户已于 2026-12-15 确认通过（基线 `4206f0d`）

## 1. 在桌面版试用

1. 在仓库根目录双击 `FlowPilot.exe`，从左侧进入 **「主 Agent」**，在会话列表顶部直接调整全局并发上限（1–15，默认 5）。
2. 在 **「代码工作台 → 任务总览」** 查看队列：
   - 可查看全局运行中、排队中、待你处理数量与当前并发上限。
   - 同时发起多个任务时，超出并发上限或同仓库存在活跃写任务时自动进入排队并说明等待原因；不同仓库互不阻塞。
   - 在队列中点击「取消」：排队中任务立即停止派发（`stopped_dispatch`）；运行中任务终止进程树（`cancelling` → `cancelled`）；工具不支持可靠取消时标记 `cancel_uncertain`，提示潜在存活风险且不释放同仓库写锁或清理工作区。
3. 重启恢复与交接摘要：
   - 服务重启时自动核对残留租约与子进程存活，绝不静默重跑写任务；中断或状态未知任务统一出现在「待你处理收件箱」。
   - 用户可显式选择「保留产物」、「重新启动（需重新确认）」或「放弃」，并可一键点击「交接摘要」导出不依赖聊天历史的脱敏 Markdown 摘要。

## 2. 新增接口与数据迁移

- 迁移前自动用 SQLite 备份 API 在原库旁生成 `<库名>.pre-s4-*.sqlite3` 备份，新增 `wb_scheduler_config` 与 `wb_queue` 表。
- 新增路由（均沿用同源 + `X-Workbench-Token` 鉴权）：
  - `GET /api/workbench/overview`
  - `GET / PUT /api/workbench/scheduler/config`
  - `POST /api/workbench/tasks/{task_id}/cancel`
  - `POST /api/workbench/changes/{change_id}/checks/runs/{run_id}/cancel`
  - `POST /api/workbench/queue/{queue_id}/cancel`
  - `POST /api/workbench/items/{kind}/{item_id}/resolve`
  - `GET /api/workbench/items/{kind}/{item_id}/handoff`

## 3. 自动化验证记录

- `.\.venv\Scripts\python.exe -m pytest backend/tests/test_s4_scheduler.py backend/tests/test_s4_cancel.py backend/tests/test_s4_recovery.py backend/tests/test_codex_agent_e2e.py -v`：**14 passed**（覆盖并发上限、同仓库写互斥、幂等去重、真实子进程树终止、不可靠取消写锁保护、重启进程存活对账、恢复决策、脱敏交接摘要与 `create_app` 全路由集成）。
- `npm.cmd test`：**48/48 passed**（含新增 `frontend/overview.test.mjs`，零原生 `<select>`）。
- `npm.cmd run preview:test`：**PASS**（宽屏与 390px 窄屏、S1/S2/S3 完整闭环零回归）。
- `.\scripts\build.ps1` & `.\desktop\smoke.ps1`：**PASS**（原生 WebView2 UI、本地 API、单实例与退出均通过）。

## 4. 回退方法

- 设置环境变量 `FLOWPILOT_QUEUE=0` 重启可关闭队列排队直派；历史记录与安全锁保留。
- 如需回退数据库，先退出所有 `FlowPilot` 实例，另存当前库后用 `.pre-s4-*.sqlite3` 备份恢复。
