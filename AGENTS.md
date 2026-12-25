# FlowPilot 开发导航

本文件面向参与 FlowPilot 开发的 Agent。它只记录定位代码、遵守约束和协作交付所需的信息；具体行为以源码和测试为最终事实来源。更完整的设计背景见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)、[`docs/UI-STANDARD.md`](docs/UI-STANDARD.md) 和 [`docs/DATA-FLOW-AND-PERMISSIONS.md`](docs/DATA-FLOW-AND-PERMISSIONS.md)。

## 项目架构

FlowPilot 是本地优先、单机一体化应用：Windows 桌面壳或浏览器连接本机 FastAPI 服务，SQLite 保存业务状态，Git 管理工作树与历史，模型 API 和本机 CLI 按任务授权参与执行。

| 领域 | 源码路径 | 职责与关键入口 |
| --- | --- | --- |
| 服务与文档工作流 | `backend/main.py`、`engine.py`、`planner.py`、`agents.py`、`document_tools.py` | `create_app` / `app_factory` 注册接口并托管 `frontend/dist/`；DAG 编译与执行、任务规划、结构化评审和报告生成。文档读取从 `engine.py` 与 `document_tools.py` 查起。 |
| 模型与凭据 | `backend/providers.py`、`key_store.py`、`office_documents.py`、`attachments.py` | 多供应商协议转换、流式响应、DPAPI 密钥保存，以及 Office、PDF、图片和文本附件解析。 |
| 需求、看板与 Git | `backend/kanban.py`、`git_tree.py`、`git_proxy.py`、`github_issues.py`、`github_pr.py` | 需求状态、领取与工作树、提交图和冲突操作、GitHub Issues/PR 同步。Git 写操作集中在 `git_tree.py`，网络代理只作用于 Git 子进程。 |
| 主 Agent 与执行器 | `backend/main_agents.py`、`codex_main_agent.py`、`codex_rpc.py`、`cli_agents.py`、`backend/harness/` | 会话上下文、执行器能力、子任务路由、Codex App Server、通用 CLI 沙箱和动态协作工具。主 Agent 路由从 `main_agents.py` 查起。 |
| 代码工作台 | `backend/workbench.py`、`repositories.py`、`changes.py`、`change_files.py`、`change_git.py`、`checks.py`、`verification.py`、`scheduler.py`、`peer_review.py` | `/api/workbench` 统一入口，覆盖仓库绑定、只读分析、隔离修改、候选快照、检查与验收、任务队列、独立审查和工作树交付。 |
| 并行与冲突处理 | `backend/parallel.py`、`parallel_planner.py`、`parallel_git.py`、`conflict_agent.py`、`pr_integration.py`、`collab_hub.py`、`pty_manager.py` | 多工作树并行开发、三路集成与返工、冲突会话、多 PR 调度、顺序集成、人工决策、差异批注和实时终端。 |
| 维护与恢复 | `backend/maintenance.py`、`worktree_ops.py`、`worktree_env.py`、`process_tree.py`、`scripts/recovery.py` | 备份、诊断脱敏、受控清理、共享依赖联接和进程树终止。 |
| 前端 | `frontend/dist/`、`frontend/workbench/`、`frontend/collab-flow/` | `frontend/dist/` 是实际静态根目录，外壳、首页、看板等独立模块在此维护；工作台和协作流图由源码构建到 `frontend/dist/`。 |
| 桌面与脚本 | `desktop/FlowPilot.cs`、`desktop/host.py`、`scripts/` | 桌面壳启动本机服务，`scripts/setup.ps1`、`dev.ps1`、`build.ps1` 负责环境、开发和桌面构建。 |
| 测试与文档 | `backend/tests/`、`frontend/*.test.mjs`、`docs/` | 后端 pytest、前端 Node 测试、浏览器和桌面冒烟脚本，以及架构、UI、权限和发布规范。 |

核心启动链路：`desktop/FlowPilot.cs` → `desktop/host.py` → `backend/main.py:app_factory` → `frontend/dist/shell.js`；协作工作台从 `frontend/workbench/app.jsx` 进入，协作流图从 `frontend/collab-flow/index.jsx` 进入。

## 设计约束

- **本地优先**：服务默认绑定 `127.0.0.1`，不引入强制账号或共享数据库；禁止硬编码本机绝对路径或固定 IP。数据库默认位于 `data/flowpilot.sqlite3`，测试和预览通过 `FLOWPILOT_DB` 隔离。
- **权限与外发**：本机密钥、CLI API Key 和 GitHub 凭据使用 Windows DPAPI 保存，接口、日志和页面不得返回明文。涉及文档正文或仓库内容外发的模型/CLI 调用，必须经过展示范围、确认摘要和 `allow_external` 校验。
- **契约与状态**：请求和工作流参数使用 Pydantic 严格校验；状态使用集中枚举和显式转换。写接口应支持幂等键或操作编号，并发修改冲突时拒绝静默覆盖；失败、取消和未验证必须如实记录，不能伪造成功或测试通过。
- **工作树与 Git 安全**：Git 子进程使用参数数组和 `shell=False`，路径与引用必须校验。写操作前检查工作树是否干净、锁定或存在未完成操作；禁止擅自强推、reset、覆盖历史或清理非本任务工作树。`.venv`、`node_modules` 等共享联接在清理时只能解除链接，不能删除目标目录。
- **多 PR 集成安全**：每条待处理 PR 使用独立工作树，不同 PR 的文件、测试和会话互不共用；每个仓库/目标分支使用一个长期集成工作树顺序合入。验收合并前必须重新同步目标分支，并核对已验证目录树、PR 头提交和当前批次归属；目标分支变化后不得沿用旧验证。只有确认合入或明确放弃且任务空闲、没有未保存改动时才能清理工作树，清理前保存恢复引用并保留分支、提交和会话记录。
- **验证可追溯**：候选修改、项目检查、独立审查和人工接受必须绑定当前提交与内容。代码或基线变化后，旧证据不得继续冒充有效；缺少测试、CLI 或审查时必须标记阻塞或待运行。并行集成前基于最新目标分支重新验证。
- **工作流与交接**：执行或保存工作流前必须通过 `compile_graph`；Agent 之间通过明确的数据结构交接，不拼接无限制的聊天历史。新增工具同步更新 `tool_catalog()` 和对应测试。
- **模块边界**：各领域负责自身校验、持久化和状态转换，跨模块通过服务或适配器交互，不直接读写其他模块的内部表。外部系统（GitHub、CLI、模型）放在可替换适配层后；新能力优先独立模块或清晰扩展点，避免继续膨胀超大文件。
- **前端边界**：不要清空或整体覆盖 `frontend/dist/`。外层独立脚本直接在该目录维护；修改 `frontend/workbench/` 或 `frontend/collab-flow/` 后运行 `npm run build` 生成产物，不手改 `frontend/dist/workbench/` 或生成的 `collab-flow.js/css`。界面与控件规范以 `docs/UI-STANDARD.md` 为准。

## 协作规范

### 主 Agent 与子 Agent

- 主 Agent 负责理解需求、核对上下文、划分可独立验收的工作、决定并行或串行、整合结果并完成最终验证。简单问答和小改动直接处理，不无故全仓扫描。
- 子任务必须写清目标、允许改动或只读范围、适用限制、预期产物和验收方式。只读任务保持只读；可写任务只能修改声明范围内的文件，不得借派发绕过权限或硬约束。
- 同一工作树内的写任务串行执行，避免互相覆盖；只读调研和基于已完成改动的独立审查可以并行。独立审查优先使用与实现执行器不同来源的模型；证据冲突时回到源码和测试核实。
- 主 Agent 必须在交付前查询并整合所有子任务结果，核实失败、超时和未完成项；需要跨轮保留的事实写入工作记忆。子 Agent 返回改动、验证结果、风险和未解决项，不自行提交、推送、合并或清理工作树。

### 工作树管理

- 一个需求对应一个任务分支和独立工作树。始终在当前绑定工作树内开发，不编辑主工作区或其他工作树；修改前先查看 `git status`，保留与任务无关的现有改动。
- 工作树可能通过目录联接复用主仓库的 `.venv` 和 `node_modules`。依赖缺失时按脚本重新准备，不删除联接指向的原目录。
- 除非当前任务明确授权，不执行 commit、push、merge、rebase、reset、cherry-pick 或删除工作树。测试结束后关闭本任务启动的进程。
- 交付时说明工作树路径、改动摘要、验证命令与结果、遗留风险和 Git 状态。

### PR 提交与集成

1. 完成范围实现和分层验证后检查完整 diff，只暂存本任务文件，按要求提交清晰说明；未经用户确认不提交或推送。
2. 从任务分支向项目约定的集成分支或 `main` 提交 PR。PR 需写明需求范围、主要改动、验证证据、已知风险和关联需求。
3. 由独立审查与项目 checks 验证 PR 头提交；后续提交会使旧审查或旧检查失效，必须重跑受影响项。必选检查失败或结果不完整时不得进入待合并。
4. 集成前同步最新目标分支；只在授权范围内使用仓库约定的 Merge/Rebase 流程。发生冲突时保留可恢复状态，解决后重跑验证，再做普通合并；禁止 force-push 或改写共享历史。
5. 满足检查与审查要求后由授权集成者或冲突合并 Agent 完成合并，更新需求状态为完成并回写关联 Issue。PR、分支和工作树清理必须有明确授权，清理前核对运行状态、锁定状态和未提交改动。
6. 批量处理远端 PR 时允许按需创建独立冲突工作树并并行准备，但最终验收与合入必须串行；并行准备不得占用最终集成锁。合入一条 PR 后，尚未处理的 PR 必须针对新的目标分支重新验证。

## 验证方式

环境要求：Windows 10/11、Python 3.12+、Node.js 22+、Git；桌面模式还需 Microsoft Edge 与 WebView2 Runtime。

```powershell
# 初始化环境与依赖
.\scripts\setup.ps1
npm ci

# 浏览器开发：http://127.0.0.1:8000/
.\scripts\dev.ps1

# 修改工作台或协作流图源码后构建
npm run build

# 构建并启动 Windows 桌面端
.\scripts\build.ps1
.\FlowPilot.exe
```

按改动范围选择验证，不要只依赖构建成功：

```powershell
# 后端全部测试
.\.venv\Scripts\python.exe -m pytest -q

# 后端定向测试（示例）
.\.venv\Scripts\python.exe -m pytest -q backend/tests/test_workbench.py backend/tests/test_main_agents.py

# 前端单元测试
npm test

# 工作台构建与浏览器冒烟
npm run preview:test

# 首页、引导流程与桌面形态冒烟
npm run smoke
.\desktop\smoke.ps1
```

新增或修改 API、状态转换、Git 操作、权限边界和前端交互时补充对应测试。外部 GitHub、模型和 CLI 调用在自动化测试中使用 mock/fake，不依赖真实密钥和公网。纯文档改动至少验证 Markdown 链接与图片路径；若同时改变文档中的命令或环境要求，应实际执行受影响命令。

## 增量维护

- 当模块职责、关键入口、架构约束、协作流程或验证命令发生变化时，在同一提交中更新本文件；涉及使用者步骤时同步更新 `README.md`。
- 普通内部实现或局部缺陷修复无需机械更新本文件；只有开发导航或约束发生变化才更新。
- 保持本文件精简：不复述源码细节，不记录开发流水账，不写临时路径、个人环境或易过期数量；详细设计放入 `docs/`，入口示例放入 `README.md`。
