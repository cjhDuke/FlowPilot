# FlowPilot 代码记忆索引（Codebase Memory）

> 面向 AI 协作者的代码库导航地图。修改代码前先定位相关模块，修改完成后同步更新关键变更。

## 1. 核心架构与入口

- **调研汇总**：`backend/main_agents.py` 中的 `RESEARCH_SUMMARY` 引导主 Agent 按主题列出证据、影响和建议，默认目标为 600 字以内。多项调研在派发前提示，`wait_tasks` 返回调研结果且本轮任务均已读取后再提醒。用户指定的交付要求优先，保留原始结果与错误。

- **多项代码调研**：支持派发的 API 与 Codex 主会话通过 `_research_dispatch` 判断当前消息是否需要优先拆分只读调研。Codex 仅在本轮首次调用传入调度提示。`_execute_tool` 对本轮范围和指令相同的代码调研复用原任务 ID。

- **主 Agent 每轮提示词**：`backend/main_agents.py` 的 `_context_text` 根据 `_tool_calling_enabled` 注入调度职责。API、通用 CLI 和 Codex 续聊共享该逻辑。支持派发时先检查已有任务，再主动委派可独立验收的工作；未接入工具时由主 Agent 在权限内处理。子任务使用独立的 `_subtask_prompt`。

- **后端入口**：[backend/main.py](file:///c:/Users/DukeChen/Desktop/FlowPilot/backend/main.py)（FastAPI `create_app`、SQLite 持久化、文档工作流引擎、静态前端托管、协作看板与 Git 树/PR 路由挂载）
- **代码工作台总路由**：[backend/workbench.py](file:///c:/Users/DukeChen/Desktop/FlowPilot/backend/workbench.py)（挂载 `/api/workbench`，统一本机同源 + `X-Workbench-Token` 鉴权）
- **协作开发与 Git 模块**：`backend/kanban.py`、`backend/git_tree.py`、`backend/git_agent.py`、`backend/github_pr.py`、`backend/git_proxy.py`、`backend/key_store.py`
- **需求主 Agent、能力层与任务路由**：`backend/main_agents.py` 把已领取需求、分支、Worktree 和验收说明打包成 `wb_main_agent` 会话；领取成功后自动进入“待选择执行器”，不会自动调用模型。`wb_main_agent_rule` 是执行器能力层：只有 CLI 可手动加入并进入主 Agent 选择与子任务路由，记录来源、计费、评分、权限、模型（`model`）、思考强度（`reasoning_effort`）和调用参数，并支持基于同一底层 CLI 创建多个独立预设（`POST /main-agent-rules/cli-presets`，`base_executor_id` 指向底层 CLI，各预设拥有独立模型/思考强度/来源/评分并可直接作为独立子 Agent 参与路由，支持 `POST /main-agent-rules/cli/{executor_id}/test` 按预设试跑）；被主 Agent 或任务路由引用的执行器不能直接移除。模型 API 仅用于需求拆解、命名等不读取项目文件的文本任务，不能作为主 Agent 或子任务执行器。CLI 适配层（`backend/cli_agents.py` 的 `build_cli_args`、`backend/codex_main_agent.py`、`backend/harness/cli_runner.py`）支持按 CLI 映射模型与思考强度参数，留空时不传参以沿用本机 CLI 配置；`POST /main-agent-rules/cli/refresh-models` 会触发实时刷新，Codex 通过 `codex debug models` 读取当前目录，失败才回退 `~/.codex/models_cache.json` 等本地配置，并且不会把历史执行器规则中的模型拼回候选列表。执行器目录、路由详情与会话响应返回 `effective_model`，显式模型优先，否则显示 CLI 当前默认模型。任务路由可为同一 CLI 配置不同模型和思考强度，子任务按各自路由值写入任务记录并用于执行。第三方 API 渠道可设置供应商/自定义 Base URL，密钥加密保存且只返回脱敏提示，执行时按 CLI 环境变量映射注入，可单独保留或清除密钥。`wb_main_agent_route` 是任务路由层，预置需求规划与拆解、代码调研、后端/通用实现、前端/视觉实现、独立审查、测试与验收六类任务，配置权限、首选、有序备选、项目文件夹/来源/审美硬条件和预期产物。通用 CLI 通过 `backend/harness/` 受控执行（支持只读/可写模式、会话写锁与事件日志持久化 `wb_main_agent_event`），并支持 Worktree 换绑（`GET /worktrees`、`PUT /workspace`）与会话删除（`DELETE /main-agents/{id}`）；测试覆盖见 `backend/tests/test_harness.py`。Codex CLI 主 Agent 使用 `backend/codex_main_agent.py` 的独立 Codex App Server 运行路径，在持久化外部线程中暴露 `delegate_task`、`wait_tasks`、`list_tasks`、`update_context_notes` 动态工具，服务端绑定 `agent_id`、Worktree 与只读/可写沙箱并将结构化事件、子任务状态与外部 `session_id` 写回会话数据库；其他 CLI 走受控 CLI Harness / MCP 桥接。
- **需求 PR 与主 Agent 验收闭环**：`backend/main_agents.py` 提供验收预览与通过；通过时优先匹配已有 PR，否则自动 push 并创建 PR。`backend/github_pr.py` 支持没有 upstream 时回退到单仓 `origin`。通过后 `backend/kanban.py` 将需求转为待合并（`ready`）并同步 GitHub，避免较早发起的同步把状态回退到 `doing`。需求 PR 字段由 `requirement` 表保存；相关 UI 位于 `frontend/dist/main-agents.js`、`main-agents.css`、`kanban.js` 与 `shell.js`。CLI Harness 的事件附带 `raw_line`（`backend/harness/cli_runner.py`）；MCP 桥接修复 `Path` 到 `str` 的序列化，并以 `python -m harness.mcp_bridge` 启动，避免 `types.py` 遮蔽标准库（`backend/harness/mcp_bridge.py`）。
- **批量试合并**：主会话的「交付与集成」通过 `backend/agent_delivery.py` 创建 PR 并回写待合并需求。集成人按勾选顺序在与最新 main 一致的独立工作树中应用指定版本，冲突时暂停，预览后再派发集成任务。报告记录未合并文件、差异和最近一次可识别的测试结果。试合并不推送。
- **冲突合并 Agent**：`backend/conflict_agent.py` 与 `frontend/dist/conflict-agent.js` 管理冲突合并会话和实时事件；数据表为 `wb_conflict_agent_config`、`wb_conflict_session`、`wb_conflict_message`、`wb_conflict_event`。看板待合并卡片的 PR 按钮会把 PR 上下文注入冲突合并 Agent 子标签，支持流式执行、停止与恢复，并可自动或手动将 PR 合并到主分支；合并后将需求置为 `done`，默认保留工作树。手动清理与可选的自动清理共用分支、运行状态、锁定、改动及忽略文件检查。测试入口：`backend/tests/test_conflict_resolution.py`、`backend/tests/test_github_pr.py`。
- **前端代码工作台源码**：`frontend/workbench/`（极简「协作工作台」：`flow-workbench.jsx` + `flow-workbench.css` + `flow-nodes.jsx` + `focus-workspace.jsx` + `collab-drawer.jsx` + `team-drawer.jsx` + `requirement-drawer.jsx`，底层保留 S1–S8 模块 `workbench-s1.jsx` 等），通过 [scripts/build-workbench.mjs](file:///c:/Users/DukeChen/Desktop/FlowPilot/scripts/build-workbench.mjs) 构建至 `frontend/dist/workbench/`（禁止手改 `frontend/dist/workbench/`）
- **交互式 PTY 与协作闭环模块（P0–P1）**：
  - 后端：`backend/pty_manager.py`（基于 Windows 原生 ConPTY `pywinpty` + `subprocess.Popen` 降级兜底，提供 `/api/workbench/pty/*` REST 与 `/api/workbench/ws/pty/{ws_id}` 同源+Token WebSocket 实时终端流及 `running`/`waiting_input`/`idle`/`error` 状态检测）、`backend/collab_hub.py`（SQLite 表 `wb_diff_comment`、`wb_decision_gate`、`wb_agent_message`，提供实时 Worktree Diff 解析、行内批注一键派发至活跃 PTY、人工决策门禁、Agent 间消息板与未读上下文注入），单测见 `backend/test_pty_and_collab.py`。
  - 前端：保留 L1 ReactFlow 流程图画布特色，`executeNode` 卡片展示实时 PTY 状态徽标与「终端 / Diff」入口；点击后通过 `createPortal` 切入 L2 节点聚焦分屏工作区 `focus-workspace.jsx`（左栏 `@xterm/xterm` 实时终端 + 右栏白底实时 Worktree Diff Reviewer 行内批注与一键派发）；画布上方挂载 `DecisionGateBar` 悬浮决策门禁条，顶栏集成 `CollabMessageDrawer` 协作消息板。
- **前端外壳与极简万能首页**：`frontend/dist/shell.js`、`frontend/dist/app-settings.js`、`frontend/dist/home-code.js`、`frontend/dist/model-settings.js`、`frontend/dist/collaboration.js`
  - 左侧新增两个独立入口：**主 Agent** 展示需求/Worktree/分支会话、当前会话主执行器、外部 CLI 会话状态、实时「执行过程」事件面板、自动派发得到的子任务进度与结果，支持归档/恢复、Worktree 换绑及会话删除（可选退回需求池）；用户发送消息时不再选择任务类型或指定执行器，而由主 Agent 在执行中按“可独立交付的功能切片”调用 `delegate_task` 派发子任务，并通过 `wait_tasks` / `list_tasks` 跟踪、用 `update_context_notes` 维护跨轮工作记忆、最终整合子 Agent 成果。**Agent 规则** 顶层分为“执行器能力”“子任务路由”“项目工具”三页签：能力卡保留来源、项目访问状态、评分、能力和调用参数，API 与 CLI 均可在编辑时自由切换「只读检查 / 可修改 Worktree」工作区权限；子任务路由以六行路由卡展示六类子任务的首选、备选顺序、硬条件和预期产物，供主 Agent 派发时选择子 Agent；全局硬约束模块位于路由页下方；“项目工具”页展示已就绪的统一受控工作区 Harness（`status="ready"`）。看板领取成功后会直接打开对应主 Agent 会话，已有的已领取需求可通过“同步需求”补齐。
  - **普通模式默认可见「协作工作台」**（`proMode = false`）：左侧导航默认展示 7 项（首页、流程图、协作工作台、主 Agent、Agent 规则、项目、协作开发）+ 底部统一「设置」；开启专业模式额外显示「对话历史」与协作页「需求看板」。统一设置新增 `autoRework` 开关（默认 `false`，验收不通过时停在画布等待用户点击一键返工；开启后自动打回返工），通过 `postMessage({ type: 'fp-ui-settings' })` 同步。
  - **极简 3 类卡片多 Agent 协作流程图工作台 + 内嵌需求池**：`flow-workbench.jsx` 复用 `@xyflow/react`、`flow-layout.js`（Kahn 拓扑分层布局 + `truncateBrief` ≤15 字摘要）与 `flow-nodes.jsx`（严格收敛为「任务分配型 `assignNode` / 任务执行型 `executeNode` / 任务验收型 `verifyNode`」三类卡片，均展示流程名、≤15 字任务简介、执行状态与红字报错提示；执行卡片行内支持通过 `Choice` 手动切换 Agent 与模型并即时持久化）；底部对话框支持自由选择供应商/CLI 与模型并拆解生成流程图；后端 `cli_agents.py` / `parallel_planner.py` / `parallel.py` / `orchestration_routes.py` 支持节点级 `model`/`brief` 透传及验收型卡片只读 CLI 实质验收；内置 `RequirementDrawer`（复用 `/api/kanban` 实现新建需求、AI 拆解入池、领取分支、一键载入工作台，且后端在派发/验收通过/交付确认时自动驱动需求状态 `backlog → doing → review → done`）和 `TeamDrawer`（支持 `codex` / `claude` / `gemini` 扫描、一键试跑与 6 维能力打分路由）。
- **桌面壳**：`desktop/`，通过 `.\scripts\build.ps1` 构建根目录 `FlowPilot.exe`，冒烟脚本 [desktop/smoke.ps1](file:///c:/Users/DukeChen/Desktop/FlowPilot/desktop/smoke.ps1)

## 2. 工作台模块地图（S1–S8）

| 阶段 | 后端模块 | 前端模块 | 数据表 | 核心测试 |
|---|---|---|---|---|
| S1 只读分析 | `repositories.py`, `analysis_input.py`, `codex_adapter.py`, `aliyun_adapter.py`, `codex_bridge.py` | `workbench-s1.jsx`, `app.jsx` | `wb_repo`, `wb_task`, `wb_confirmation`, `wb_attempt`, `wb_event` | `test_aliyun_adapter.py`, `test_codex_agent_e2e.py` |
| S2 隔离修改 | `changes.py`, `change_git.py`, `change_files.py`, `change_agent.py` | `changes.jsx` | `wb_change`, `wb_change_event` | `test_codex_agent_e2e.py` |
| S3 独立验收 | `checks.py`, `check_snapshot.py`, `check_runner.py`, `verification.py` | `checklist.jsx`, `review.jsx` | `wb_checklist`, `wb_check_run`, `wb_check_invalid`, `wb_candidate_history` | `test_checklists.py`, `test_check_snapshot.py`, `frontend/workbench-smoke.cjs` |
| S4 队列与恢复 | `scheduler.py` | `overview.jsx` | `wb_scheduler_config`, `wb_queue` | `test_s4_scheduler.py`, `test_s4_cancel.py`, `test_s4_recovery.py`, `frontend/overview.test.mjs` |
| S5 独立审查 | `review_adapters.py`, `peer_review.py` | `peer-review.jsx` | `wb_peer_review`, `wb_review_finding`, `wb_handoff_event` | `test_s5_peer_review.py`, `frontend/peer-review.test.mjs` |
| S6 并行开发与集成 | `parallel_git.py`, `parallel_planner.py`, `parallel.py`, `orchestration_routes.py`, `cli_agents.py` | `flow-workbench.jsx`, `flow-workbench.css`, `flow-nodes.jsx`, `team-drawer.jsx`, `parallel.jsx` | `wb_parallel_plan`, `wb_workstream`, `wb_integration_run`, `wb_parallel_event`, `wb_cli_custom`, `wb_agent_profile` | `test_cli_agents.py`, `test_s6_core.py`, `test_s6_parallel.py`, `test_s6_orchestration.py`, `frontend/parallel.test.mjs` |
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
