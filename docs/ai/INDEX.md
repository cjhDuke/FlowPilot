# FlowPilot 代码记忆索引（Codebase Memory）

> 面向 AI 协作者的代码库导航地图。修改代码前先定位相关模块，修改完成后同步更新关键变更。

## 1. 核心架构与入口

- **后端入口**：[backend/main.py](file:///c:/Users/DukeChen/Desktop/FlowPilot/backend/main.py)（FastAPI `create_app`、SQLite 持久化、文档工作流引擎、静态前端托管、协作看板与 Git 树/PR 路由挂载）
- **代码工作台总路由**：[backend/workbench.py](file:///c:/Users/DukeChen/Desktop/FlowPilot/backend/workbench.py)（挂载 `/api/workbench`，统一本机同源 + `X-Workbench-Token` 鉴权）
- **协作开发与 Git 模块**：`backend/kanban.py`、`backend/git_tree.py`、`backend/git_agent.py`、`backend/github_pr.py`、`backend/git_proxy.py`、`backend/key_store.py`
- **前端代码工作台源码**：`frontend/workbench/`（全新可视化多 Agent 研发流程图画布 `flow-workbench.jsx` + `flow-workbench.css` 直接取代旧工作台入口，底层保留 S1–S8 模块 `workbench-s1.jsx` 等），通过 [scripts/build-workbench.mjs](file:///c:/Users/DukeChen/Desktop/FlowPilot/scripts/build-workbench.mjs) 构建至 `frontend/dist/workbench/`（禁止手改 `frontend/dist/workbench/`）
- **前端外壳与极简万能首页**：`frontend/dist/shell.js`、`frontend/dist/app-settings.js`、`frontend/dist/home-code.js`、`frontend/dist/model-settings.js`、`frontend/dist/collaboration.js`
  - **默认极简模式**（`proMode = false`）：左侧导航仅保留 4 项（首页、流程图、项目、Git 树）+ 底部统一「设置」；首页为万能对话框，支持通用对话/文档附件、供应商与多模型快捷切换、4 档思考强度滑块（`reasoning_effort` 透传至 `backend/providers.py`），以及选择本地 Git 代码项目后直接问代码/改代码/查看 Diff/一键应用；所有高阶配置收入统一设置弹窗（同一供应商支持多选勾选多个模型）。
  - **可视化多 Agent 研发流程图工作台**：开启**专业模式**（`proMode = true`，存储于 `localStorage['flowpilot.uiSettings']` 并通过 `postMessage({ type: 'fp-ui-settings' })` 同步）后，左侧解锁「代码工作台」「对话历史」导航、协作页解锁「需求看板」。「代码工作台」直接渲染 `flow-workbench.jsx`（100% 复用原有「流程图」的三栏玻璃架构与 `@xyflow/react` 引擎）：顶部 `StudioBar` 支持 `流程 / 协作 / 结果` 三视图切换、保存/运行/校验/导入导出 JSON/专注模式及 S3–S8 工具入口；左侧 `.rail` 工具箱支持仓库与计划切换以及 12+ 种 CLI Agent（接入 `backend/cli_agents.py` 与 `wb_cli_custom`）**拖拽到画布落地建点**或单击添加；中间画布完整复用动态 4 向 Handle、贝塞尔箭头连线、`<MiniMap />` 与左下角 `glass.Toolbar`（缩放/重置/适应画布/拓扑自动布局）、以及 AI 一键生成流程图输入栏；节点清晰展示 Worktree 分支、5 步微流程进度与报错步骤标红重试；右侧滑出式 `.inspector` 属性与详情面板支持节点编辑、上下游连线管理、Diff 预览与集成交付。
- **桌面壳**：`desktop/`，通过 `.\scripts\build.ps1` 构建根目录 `FlowPilot.exe`，冒烟脚本 [desktop/smoke.ps1](file:///c:/Users/DukeChen/Desktop/FlowPilot/desktop/smoke.ps1)

## 2. 工作台模块地图（S1–S8）

| 阶段 | 后端模块 | 前端模块 | 数据表 | 核心测试 |
|---|---|---|---|---|
| S1 只读分析 | `repositories.py`, `analysis_input.py`, `codex_adapter.py`, `aliyun_adapter.py`, `codex_bridge.py` | `workbench-s1.jsx`, `app.jsx` | `wb_repo`, `wb_task`, `wb_confirmation`, `wb_attempt`, `wb_event` | `test_aliyun_adapter.py`, `test_codex_agent_e2e.py` |
| S2 隔离修改 | `changes.py`, `change_git.py`, `change_files.py`, `change_agent.py` | `changes.jsx` | `wb_change`, `wb_change_event` | `test_codex_agent_e2e.py` |
| S3 独立验收 | `checks.py`, `check_snapshot.py`, `check_runner.py`, `verification.py` | `checklist.jsx`, `review.jsx` | `wb_checklist`, `wb_check_run`, `wb_check_invalid`, `wb_candidate_history` | `test_checklists.py`, `test_check_snapshot.py`, `frontend/workbench-smoke.cjs` |
| S4 队列与恢复 | `scheduler.py` | `overview.jsx` | `wb_scheduler_config`, `wb_queue` | `test_s4_scheduler.py`, `test_s4_cancel.py`, `test_s4_recovery.py`, `frontend/overview.test.mjs` |
| S5 独立审查 | `review_adapters.py`, `peer_review.py` | `peer-review.jsx` | `wb_peer_review`, `wb_review_finding`, `wb_handoff_event` | `test_s5_peer_review.py`, `frontend/peer-review.test.mjs` |
| S6 并行开发与集成 | `parallel_git.py`, `parallel_planner.py`, `parallel.py`, `cli_agents.py` | `flow-workbench.jsx`, `flow-workbench.css`, `parallel.jsx` | `wb_parallel_plan`, `wb_workstream`, `wb_integration_run`, `wb_parallel_event`, `wb_cli_custom` | `test_cli_agents.py`, `test_s6_core.py`, `test_s6_parallel.py`, `frontend/parallel.test.mjs` |
| S7 工作流模板与策略 | `policy_resolver.py`, `workflow_templates.py` | `templates.jsx`, `dist/shell.js` | `wb_workflow_template`, `wb_workflow_template_ver`, `wb_repo_policy`, `wb_workflow_run`, `wb_workflow_run_event` | `test_s7_templates.py`, `frontend/templates.test.mjs`, `frontend/workbench-smoke.cjs` |
| S8 维护、迁移与诊断 | `maintenance.py`, `scripts/release_check.py` | `maintenance.jsx` | 复用既有 `wb_*` 与备份目录 | `test_s8_stability.py`, `frontend/maintenance.test.mjs`, `frontend/workbench-smoke.cjs` |

## 3. 修改时不可破坏的规则

1. **鉴权与外发**：所有 `/api/workbench/*` 接口必须保持同源 + `X-Workbench-Token` 校验；涉及外部模型/CLI 的预览与执行必须绑定确认摘要与 `allow_external`。
2. **UI 规范**：代码工作台所有下拉选择必须复用 `controls.js` 的 `Choice` 组件（`items` + `onValueChange`），**禁止原生 `<select>`**；样式遵循 [UI-STANDARD.md](file:///c:/Users/DukeChen/Desktop/FlowPilot/docs/UI-STANDARD.md)。
3. **S3/S5 隔离与只读边界**：独立审查默认只读且按需开启（`FLOWPILOT_PEER_REVIEW=0` 可关闭新发起）；审查工具失效绝不伪造通过；转交失败通过 `/redeliver` 仅重试送达而不重跑审查器；代码变更后旧审查自动标记 `stale=True`。
4. **Windows 测试注意事项**：在受限沙箱中 `starlette.testclient.TestClient` 的 `socketpair()` 会被回环限制阻塞，需在允许本地回环环境运行 `pytest`；CLI 探测须采用 `Popen` + 超时进程树终止避免管道挂起。
5. **S6 并行隔离与集成不变量**：并行工作流（`wb_workstream`）在独立 worktree 中并发执行且不写共享 `.git/config`（统一通过 `git -c` 注入作者信息，元数据锁仅保护 worktree 增删）；集成无冲突后通过 `reset --soft` + `change_files.commit_worktree` 收口为单父候选提交并写入 `wb_change`（`status="produced"`）以完整复用 S3/S5/S2；`FLOWPILOT_PARALLEL=0` 仅降级为只读查询与清理。
6. **S7 模板净化、冻结与硬约束不变量**：共享模板保存/导入导出严禁含绝对路径、密钥或私人会话 ID；编辑模板只追加新版本（`wb_workflow_template_ver`），旧运行与 `/retry` 始终沿用冻结版本与冻结权限，绝不静默升级；工具不可用/禁止升级/不可核验模型等硬约束无法满足时必须停在 `paused_policy`；`FLOWPILOT_TEMPLATES=0` 仅降级为只读查询；壳层 `frontend/dist/shell.js` 保持代码工作台 iframe keep-alive 防切换卡顿。
7. **S8 维护安全与脱敏不变量**：`backend/maintenance.py` 所有子进程探测必须设置 `stdin=subprocess.DEVNULL` 与 `CREATE_NO_WINDOW`（防止与 `desktop/host.py` 的 `stdin` 监听死锁）；工作区清理严格白名单（仅允许清理已归档 FlowPilot 自建 worktree，原仓库/活跃/待审返回 409）；诊断包强制脱敏凭据与用户名路径；`FLOWPILOT_MAINTENANCE_WRITE=0` 降级为只读；低磁盘空间时 `/maintenance/backup` 返回 507 拒绝写入。
8. **个人文件保护**：根目录未跟踪的 `agent.md` 保持原样，不提交、不删除；绝不擅自 `git push`。
