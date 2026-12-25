# FlowPilot · 本地优先的多 Agent 代码工作台与文档工作流 (v1.3.0)

FlowPilot 是一款采用 **本地优先（Local-First）** 架构的软件工程多 Agent 协作与可视化文档工作流工作台（当前版本 **v1.3.0**）。所有数据、任务历史与加密凭据均保存在本机 `127.0.0.1`（无需共用远程服务器），在保留原有 DAG 文档工作流的同时，集成完整的本地代码工作台（S1–S8）与协作开发模块（需求看板、交互式 Git 树与 PR 协作）：只读全仓分析、独立 Git worktree 修改、需求看板管理、任意仓库 Git 拓扑与模型辅助冲突解决、多项目持久化调度与运维诊断。

---

## 快速上手与完整能力概览

- **进度与路线图**：见 [长期开发总计划](docs/FlowPilot-长期开发总计划.md)
- **数据流与权限白皮书**：见 [权限与数据流透明说明](docs/DATA-FLOW-AND-PERMISSIONS.md)
- **升级、备份回退与发布规范**：见 [升级迁移与发布指南](docs/MIGRATION-AND-RELEASE.md)

双击 `FlowPilot.exe` 启动本地高清桌面应用：左侧导航栏可在 **新建任务（文档工作流）** 与 **代码工作台** 之间瞬时切换（支持保活防卡顿）；代码工作台顶栏提供 **维护与诊断** 入口用于环境体检、一键在线备份、归档工作区安全清理与可预览脱敏诊断包导出。

在 Windows 10 / 11 上准备 Python 3.12+、Node.js 22+、Git、Microsoft Edge 与 WebView2。首次构建请关闭正在运行的 FlowPilot，在仓库根目录执行：

```powershell
.\scripts\setup.ps1
npm ci
.\scripts\build.ps1
```

构建脚本会先从 `frontend/workbench/` 生成页面，再编译根目录 `FlowPilot.exe`。若需隔离演练，请运行 `.\scripts\preview.ps1`（使用独立 `data/preview/` 数据库与浏览器资料）。开发时可运行 `npm run build` 和 `.\scripts\dev.ps1`，在浏览器打开 `http://127.0.0.1:8000/`。不要清空 `frontend/dist`，只从源码更新其中的 `workbench/`。

## 目录结构

```text
FlowPilot/
├── backend/                 # FastAPI 后端、并发 DAG 引擎、多角色评审 Agent 与 pytest 测试
│   ├── main.py              # FastAPI 应用工厂、REST API 与静态工作台托管
│   ├── engine.py            # DAG 拓扑编译、类型/环路校验、12 项内置工具调度
│   ├── agents.py            # 角色评审 Agent（需求识别/风险/验收/评审）与结构化交接
│   ├── planner.py           # 智能工作流草稿规划与安全校验
│   ├── document_tools.py    # 长文档分块、切分与三级引文校验
│   ├── providers.py         # 多供应商模型会话转发与 SSE 流式解析
│   ├── key_store.py         # Windows DPAPI 安全密钥加密存储
│   ├── cli_agents.py        # 多 CLI 探测、本机模型发现、参数与环境变量构建
│   ├── main_agents.py       # 需求主 Agent 会话、执行器能力/预设与子任务路由
│   ├── attachments.py       # 主 Agent 附件受控存储、多格式解析与分页读取
│   ├── codex_main_agent.py  # Codex App Server 持久化主 Agent 运行器
│   ├── conversations.py     # 多轮对话历史持久化
│   ├── kanban.py            # 需求看板（新建/编辑/拖动/持久化）
│   ├── github_issues.py     # GitHub Issues 在线需求池映射、同步与写回
│   ├── git_tree.py          # 任意本地仓库的 Git 拓扑、worktree、冲突、日志与批量操作
│   ├── git_proxy.py         # Git 子进程代理解析，模型 API 不经过该代理
│   ├── github_pr.py         # 可选的 GitHub Pull Request 协作与本地 DPAPI 登录凭据存储
│   ├── office_documents.py  # DOCX/PPTX 解析器
│   ├── deepseek_api.py      # DeepSeek API 客户端封装
│   ├── requirements.txt     # Python 依赖清单
│   └── tests/               # 后端单元测试、恢复演练与 fixtures（pytest，159 项测试）
├── frontend/                # 新版 Glisse 液态玻璃工作台前端
│   ├── workbench/           # 项目任务预览源码
│   └── dist/                # 完整可运行的界面文件（含代码工作台、collaboration/kanban/git-tree 模块）
├── desktop/                 # Windows High-DPI WebView2 桌面壳（FlowPilot.cs / host.py / FlowPilot.ico）
├── examples/                # 内置 4 套回放示例与演示文档（需求协作、分支汇合、课程资料等）
├── scripts/                 # 一键环境初始化 (setup.ps1)、本地开发 (dev.ps1)、桌面构建 (build.ps1)
├── docs/                    # 完整开发与设计规范文档
│   ├── FlowPilot总体目标与需求规划.md      # 最终目标、应用场景、现状与工作包
│   ├── FlowPilot构建与协作贡献规范.md      # 跨文档构建原则与团队协作贡献规范
│   ├── ARCHITECTURE.md      # 系统架构、接口、Agent/CLI 与后端设计规范
│   └── UI-STANDARD.md       # 界面、交互、动效与液态玻璃 UI 设计规范
├── pytest.ini               # pytest 配置（根目录直接运行 pytest 即可）
└── CHANGELOG.md             # 版本变更记录
```

---

## 3 分钟本地快速启动（每人电脑即主机）

### 1. 环境要求
- **Windows 10 / 11**（macOS / Linux 也可直接运行 Web 浏览器模式）
- **Python 3.12+**

### 2. 初始化本地环境
在仓库根目录打开 PowerShell，执行：
```powershell
.\scripts\setup.ps1
```
脚本会自动创建独立的 `.venv` 虚拟环境并安装 `backend/requirements.txt` 中的依赖。

### 3. 启动本地工作台（任选一种方式）

**方式 A：浏览器开发模式（推荐日常开发）**
```powershell
.\scripts\dev.ps1
```
打开浏览器访问 `http://127.0.0.1:8000/`：
- 修改 `backend/` 下代码自动热重载；
- 修改 `frontend/dist/` 中的 CSS/JS（如 `shell.css/js`、`paper.css`、`rail.css/js`、`controls.css/js`、`motion.css`）刷新浏览器立即生效。

**方式 B：Windows 桌面端模式（High-DPI 高清 + 品牌图标）**
```powershell
npm ci
.\scripts\build.ps1
```
编译生成本机根目录的 `FlowPilot.exe`（已被 `.gitignore` 忽略，不提交到远程），直接双击即可启动独立桌面工作台。

### 4. 用自己的文档完成第一项任务

桌面端请先点击右上角 **文档工作流**。浏览器可直接打开根页面。

在首页直接提问，或添加文档（单个不超过 20 MiB）并发送任务。离线任务点击 **预览计划**。确认后执行，报告会自动打开，点击 **下载报告** 保存 Markdown。只有需要调整步骤时才进入 **编辑工作流**。

支持 UTF-8 TXT、Markdown（.md、.markdown）、文本型 PDF、Word（.docx）和 PowerPoint（.pptx）。旧版 .doc、.ppt 请先另存为新版格式。读取正文和表格文字，不识别扫描件或图片中的文字。分析节点的输入仍限 256000 字符，超长资料请分段处理。

工作台可以从任务输入框旁或工具栏顶部上传文件。在 **读取文档** 的节点参数中点击 **上传并选用**，新文件会自动成为该节点的来源。其他节点保持原来的选择。

- **需求评审** 使用本地规则处理 R1、R2 等编号需求，生成风险和验收建议，无需密钥。
- **原文转报告** 在本地提取文字并加标题，无需密钥。
- **对话** 在首页选择供应商与模型。打开 **模型与密钥** 填入 API Key，获取模型或手填模型 ID，也可发一条简短请求测试连接。测试可能产生费用。在线规划发送任务、文件名、文件 ID 和工具目录，正文在确认执行后按需发送。

预设包括 DeepSeek、OpenAI 和 Anthropic。可新增自定义供应商，选择 OpenAI 兼容 Chat Completions 或 Anthropic Messages 格式。填写公网 HTTPS 基础地址，包含服务要求的版本路径，例如 `https://example.com/v1`。无需添加 `/models`、`/chat/completions` 或 `/messages`。请使用支持对话及结构化 JSON 输出的模型。

在 Windows 上点击 **保存并使用**，密钥用当前用户的 DPAPI 加密保存在本机。需要移除时，选择 **清除密钥** 后保存。供应商名称、基础地址、协议和模型选择会保存在本机，桌面端重启后可恢复。不要将密钥写入名称、地址、聊天内容或模型 ID。

从首页或工作台进入 **对话历史**，可继续提问或打开关联项目。问答内容保存在本机 SQLite 中，切换供应商后不会自动转发之前供应商的聊天上下文。

### 协作开发

左侧导航的 **协作开发** 是一个模块内的双视图页面，顶端可以切换：

- **需求看板**：待办、开发中、待合并、已完成四列。支持新建、编辑、删除、搜索、拖动排序和左右移动，数据默认保存在本机 SQLite；也可在项目设置中把需求来源切换为 **GitHub Issues**（读写目标可在项目设置中选择本地仓库的 GitHub `upstream` 原始仓库或 `origin` 当前远端，所选远端不存在时提示切换）：仓库中的 Issue（排除 PR）作为线上真源同步进看板，标题和正文对应需求标题与说明，`fp:doing / fp:ready` 标签映射进行中、待合并（旧 `fp:review` 自动归入待合并），关闭 Issue 对应已完成，`priority:*` 标签映射优先级，assignee 对应负责人；未指派时视为未领取。看板中的新建、编辑、领取和拖动状态会写回 Issue，分支与 worktree 等执行信息仅保存在本地并在重复同步时保留；`.github/ISSUE_TEMPLATE/requirement.yml` 提供带背景、范围、验收标准与优先级字段的 Issue 表单。每个项目仓库对应一块独立看板，每张需求绑定所属 `project_repo`；看板顶部可在已有项目间切换或输入新的 Git 仓库路径，切换后立即加载该项目的需求，并在窗口重新聚焦和每 5 秒轮询时刷新，其他来源新增的需求会自动出现。新建需求时可选择一个已在“模型与密钥”中配置好的 Agent，把当前标题、说明和标签一次性交给它按可独立交付的功能拆成子需求（不按文件、函数或步骤细碎切分，每条子需求之后各自领取并创建独立 worktree）；拆解结果以自包含说明直接写入当前项目看板的“待办”（GitHub 模式下逐条创建 Issue），不保存父需求或对话上下文。待办卡片提供“领取”：领取只作用于需求绑定的项目仓库，新分支名称和可自定义的 worktree 路径均可修改，同一项目会记住上一次填写的 worktree 路径；也可以调用已配置 Agent 一次性生成分支名与 worktree 目录名，再手动调整，同样不保存对话上下文。领取时先 Fetch 并比较本地 `main` 与其上游 `main`，完全一致才创建分支和 worktree，并把卡片移到“开发中”；GitHub 模式下领取会先把当前 GitHub 账号写入 Issue 负责人并加 `fp:doing` 标签再创建 worktree，失败时回滚标签和负责人。未指定分支名时使用 `requirement/<需求短编号>`。不一致或没有上游时不会创建分支与工作树，卡片仍留在“待办”，创建成功后会显示实际 worktree 位置。
- **Git 树**：默认查看当前项目仓库，点击左上角仓库名，可通过紧凑下拉框选择最近仓库，也可切换到路径框输入**任意本地 Git 仓库或 worktree 文件夹**。右键最近仓库中的某一项并确认后，可单独移除该条历史记录；这只删除浏览器历史，不会删除磁盘目录、当前仓库或其他历史项。集成分支可在本地或远端引用中自定义，并按仓库记住。页面展示集成分支、开发分支、提交节点、待并入/已并入状态、相对主线与上游的领先/落后、同一提交上的分支与标签指向、全部 worktree 路径、锁定状态及未提交改动。已合并的历史侧枝默认精简；顶栏“视图设置”统一管理分支范围、提交范围和拓扑精简（隐藏未关注的已合并侧枝、折叠连续提交），偏好保存在浏览器本机。远端标签随关注项展示，不再单独隐藏。
- **浏览拓扑**：拖动空白处平移，滚轮以指针为中心缩放。同一提交上的分支名逐条显示，外层卡片保持单行省略，悬停可查看完整名称；点击提交打开详情，分支标签完整显示不省略，并在“分支情况”中说明当前检出、本地/远端分支顶端、所属提交链或分叉点、工作树及未提交状态，点击 `+数字` 展开连续提交。右下角“分支与工作树”可定位分支与共同祖先。Squash 合并会复用 PR 与合并记录，以独立虚线箭头连接合入前的源提交和 Squash 新提交，并标注 `Squash · PR #编号`；Squash 提交仍使用普通 Git 节点样式，虚线会避让真实提交线，只有源提交和目标提交都可见时才绘制合入关系。普通 Merge 仍只显示原有合并节点，不额外叠加 PR 标签，也不修改真实父子拓扑、领先/落后或普通 Merge 的实线。上游状态以本地跟踪引用为准。
- **提交历史**：按分支、标签或全部引用筛选，在最近 1000 条中搜索提交/作者/引用，查看提交图、修改文件统计和逐行彩色 diff；有 GitHub 远程地址时可直接跳转。
- **视图设置**：默认关注当前集成分支、HEAD、所有本地 worktree 的检出分支、`origin`/`upstream` 主线，以及当前开发分支对应的远端跟踪引用。顶栏“视图设置”在同一浮层内提供“单人开发 / 远端协作 / 全部分支”预设、本地/远端分支逐项多选、提交范围（全部提交 / 仅未合并）与拓扑精简（隐藏未关注的已合并侧枝 / 折叠连续历史提交）。关注项始终优先保留，远端标签随关注项显示；“全部分支”模式保留全部历史侧枝；支持一键恢复默认。选择按仓库保存，默认集合在集成分支、worktree 或远端引用变化后动态刷新。
- **分支与工作树**：在卡片和右键菜单中执行 Merge、Rebase、删除、Checkout、Push、Cherry-pick、Revert；支持创建、切换、同步、锁定、解锁和删除 worktree。“分支与工作树”面板始终列出仓库的全部本地分支，不受图形视图的聚焦与折叠设置影响；删除 worktree 不会删除对应分支，操作完成后该分支会继续显示并提示仍保留，单人开发图形视图也会保留尚未合并的本地活动分支。顶栏、分支卡片和右键菜单的“同步”用于本地分支与其远端上游之间的双向同步：支持双向同步、仅拉取远端更新（Fetch 后快进本地分支）和仅推送本地提交；优先使用分支已配置的上游分支名（包括异名上游）。同步分支列表会只读查询所选远端的远端分支，也可直接选择远端独有分支；拉取或双向同步时会自动创建同名本地分支并建立跟踪关系，仅推送则仍要求本地分支存在。远端领先时只做快进，本地领先时普通 Push，分叉、脏工作树、锁定或未完成 Git 操作时停止，不强推、不自动 merge/rebase。运行 Fetch 本身仍只更新远端跟踪引用，不会修改本地分支。Merge 只在目标分支的干净工作树中运行，Rebase 只在源分支的干净工作树中运行。
- **GitHub Fork 协作与 Pull Request（可选）**：按 `upstream`（原始 GitHub 仓库）→ `origin`（个人 Fork）→ `local`（本地仓库）组织协作。PR 与 Fork 同步要求仓库显式配置与 `origin` 不同的 `upstream` 原始 GitHub 仓库；未配置时，PR 入口显示“配置原始仓库”，弹窗可直接输入 GitHub 仓库网址，FlowPilot 校验后自动添加或更新 `upstream` 远端（支持常见 HTTPS、裸域名和 SSH 地址并规范为 HTTPS），不会回退显示 `origin` 的同仓库 PR 列表。配置有效的 `upstream` 后，FlowPilot 自动识别 Fork 关系：Git 树顶栏和分支右键菜单的“Fork 同步”执行 `upstream → origin`（先 Fetch 两个远端，仅在上游领先时快进推送个人 Fork；Fork 领先时提示创建 PR，分叉时停止，不强推、不自动合并、不改动本地工作树）；顶栏“一键同步 main”会在完整预检后把 `upstream/main` 同时快进到 `origin/main` 与本地 `main`，若 Fork 或本地 `main` 领先/分叉、本地 `main` 工作树有未提交改动或未完成 Git 操作，则在推送前停止，不强推、不 reset；同步分支列表会只读查询 `upstream` 与 `origin` 的远端分支，不依赖本地是否已 Fetch，也不会因打开列表改写本地引用；顶部“PR”打开的 Pull Request 面向 `upstream` 原始仓库，源分支来自个人 Fork（`forkOwner:branch`），可在创建前普通推送到 `origin`，并查看提交、文件、检查、评审、讨论，编辑、关闭/重开、评论和合并 PR；读取列表、详情或 CI 信息时可直接关闭弹窗，FlowPilot 会中止原读取请求。个人 Fork 与本地仓库之间的拉取/推送继续使用“同步”、Push 与 Fetch。GitHub 登录复用系统 Git Credential Manager（Git for Windows 默认包含）：点击“使用 GitHub 登录”会优先复用本机已有 GitHub 授权，否则自动打开浏览器完成 OAuth 登录并轮询授权结果，无需手工填写 PAT。登录凭据仅在本机 SQLite 中通过 Windows DPAPI 加密保存，不写入仓库、协作状态或浏览器存储；GitHub API 复用 Git 代理，模型 API 不受影响。合并 PR 后经代理 Fetch 上游，并仅在目标集成分支工作树干净且可快进时更新本地；个人 Fork 可再通过 Fork 同步更新。连接 GitHub 且已配置 Fork 时，Git 树通过 GitHub API 轻量读取上游最新 SHA；只有发现本地 `upstream/main` 跟踪引用与远端不同，才自动 Fetch 上游一次并刷新拓扑，且只更新远端跟踪引用，不改写本地 `main`、工作区或 `origin`。随后继续比较上游跟踪、`origin/main` 和本地 `main`，存在差异时在顶栏提示并可进入 Fork 同步；未连接 GitHub 时仍按已有本地引用提示差异。未连接 GitHub 时，本地 Git、Worktree、Agent 流程和仅依赖 Git 远端的 Fork 同步仍可用。
- **冲突处理**：检测 Merge、Rebase、Cherry-pick、Revert 的未完成状态，列出冲突文件并展示共同祖先、我方、对方和当前工作区四个版本；可逐文件采用我方/对方或标记已解决，再继续、中止或跳过当前操作。
- **Agent 冲突处理**：冲突面板直接复用“模型与密钥”中当前供应商，一键由 Agent 内部完成分析、列目录/读文件/搜索、修改冲突文件、校验、暂存和继续 Rebase/Merge。FlowPilot 负责校验路径、拒绝残留冲突标记、备份到 `.git/flowpilot-agent/<会话>/`。当前模型执行器不具备终端和测试执行能力，完成 Git 操作后只生成“验证待运行”任务，不把 Git 成功当作测试通过；CLI/Harness 执行器接口已预留。
- **多 PR 调度与顺序集成**：统一调度中心可持续发现远端新增开放 PR，并为每条 PR 记录等待处理、处理中、待验收、失败、已合入或已放弃状态。只有轮到处理的 PR 才按需创建独立工作树，不同 PR 的文件、测试与会话互不共用；并行准备不会占用最终集成锁。每个仓库/目标分支只绑定一个长期存在的集成工作树，最终验收时重新同步最新目标分支、核对已验证目录树和 PR 头提交，再顺序合入并记录下一 PR 的重验状态。工作树清理仅发生在确认合入或明确放弃且任务空闲、没有未保存改动后，清理前保存恢复引用，保留分支、会话记录和提交结果；集成工作树只在项目或任务明确移除时清理。
- **操作记录与恢复**：每次写操作记录动作、结果、分支、前后提交、引用快照和时间；Reflog 面板可把任意恢复点建成分支。批量操作支持依次 Rebase、快进合并和同步工作树，执行前统一预览命令与阻塞原因，遇到冲突立即暂停。
- **Agent 交接**：一键复制当前仓库、集成分支、HEAD、上游、工作树、未合并分支和最近操作的 Markdown 摘要，方便直接交给下一个 Agent。

需求看板领取成功后，FlowPilot 会把需求说明、仓库、分支、Worktree 和基准提交打包成一个主 Agent 会话，并保持“待选择执行器”状态，不会自动调用模型。左侧 **主 Agent** 界面可同时管理多个绑定不同 Worktree 的会话，并为每个会话选择一个 CLI Harness 作为主 Agent 执行器；支持 Codex、Claude Code、Gemini CLI、Qwen Code 等多 CLI 执行器主动配置模型与思考强度（`reasoning_effort`），并可基于同一底层 CLI 创建多个独立预设条目作为独立主/子 Agent 参与选择与路由；支持按预设试跑。子任务路由表的“首选执行器”支持路由级模型与思考强度覆盖，允许同一个 CLI 在不同子任务路由中使用不同模型和思考强度。执行器列表、主 Agent 与会话路由都会显示 CLI 当前实际使用的模型：显式选择的模型直接显示，留空时显示 CLI 默认模型。模型与思考强度留空时不向 CLI 传覆盖参数（沿用本机配置），模型支持自由输入；点击“刷新模型”时 Codex CLI 通过 `codex debug models` 实时读取当前模型目录，读取失败才回退 `~/.codex/models_cache.json`、`~/.codex/config.toml` 等本地配置，其他 CLI 继续读取各自本机配置；刷新结果会替换旧缓存，不再把历史执行器规则中的模型拼回候选列表。来源标注支持自由填写以配合交叉审查约束。CLI 执行器与预设支持配置第三方 API（可选“官方登录/本机默认”、“复用已保存第三方 API 渠道”或“自定义 Base URL + 本地 DPAPI 加密 API Key”），执行时仅按对应 CLI 环境变量映射注入子进程，接口与日志不返回明文密钥。模型 API 仅保留给看板需求拆解、命名等不读取项目文件的文本任务，不能加入执行器规则，也不能作为主 Agent 或子任务执行器。发送消息时不再手动选择任务类型或指定执行器。Codex CLI 主 Agent 使用 Codex App Server 的持久化结构化线程：服务端绑定 Worktree 和只读/可写沙箱，保存 Harness 类型、外部 session_id 与运行状态，跨消息恢复同一外部会话；同时通过 `delegate_task`、`wait_tasks`、`list_tasks`、`update_context_notes` 四个动态工具接入现有任务路由与子任务表。用户消息、可见回复、工具调用与结果、子任务状态会写回项目会话数据库并显示在主 Agent 页面，不保存隐藏推理内容；取消或超时会中断并终止外部运行。其他 CLI Harness 仍保持一次性执行，不提供通用多 CLI 工具桥。主 Agent 在执行过程中判断任务如何拆分，按“可独立交付的功能切片”调用 `delegate_task` 派发子任务，系统根据子任务类型从路由表选择子 Agent；主 Agent 通过 `wait_tasks` / `list_tasks` 跟踪进度与结果，用 `update_context_notes` 维护跨轮工作记忆，并在最终答复中整合子 Agent 成果。左侧独立的 **Agent 规则** 界面分为三层：**执行器能力**只按需手动添加 CLI，维护来源、权限、评分、能力和调用参数；**子任务路由**预置需求规划、代码调研、通用实现、前端视觉、独立审查、测试验收六类子任务，分别配置首选、备选顺序与硬条件；**项目工具**登记统一项目文件夹访问工具的待实现需求。自动派发依赖主执行器支持 FlowPilot 工具调用；非 Codex CLI 暂时不能自动派发子 Agent，会在上下文和回复中明确说明限制。CLI 当前使用自身原生目录访问。确定性的子任务筛选按“首选 → 备选”推进，未配置整条路由时才用成本与智力评分兜底；没有匹配项会明确返回空结果。主 Agent 派发子任务时按可独立交付的功能切片拆分，并在 scope 中写清改动范围与验收边界；同一会话内并行派发的实现类子任务会排队串行执行，避免在共享 Worktree 中互相覆盖。全局硬约束模块只保留交叉审查、审美门槛、失败换人等附加原则。

- **主 Agent 附件上传与读取（#49）**：主 Agent 对话框支持通过“上传附件”按钮多选、拖拽文件入框或剪贴板粘贴图片上传附件，支持仅发送附件（无须额外输入文字）。支持常用图片（`.png` / `.jpg` / `.jpeg` / `.webp` / `.gif` / `.bmp`）、PDF（`.pdf`）、新版 Office 文档（`.docx` / `.pptx` / `.xlsx`）、表格数据（`.csv` / `.tsv`）及常见纯文本/代码文件；旧版 `.doc` / `.ppt` / `.xls` 暂不支持，上传时返回明确转换提示。默认限制单文件不超过 20 MB、单条消息最多 10 个附件。图片在草稿栏和消息气泡中展示缩略图，点击可放大预览并下载原图；执行时 Codex App Server 通过 `localImage` 多模态直传图片，Claude Code 等其他 CLI 直接获得受控本地路径读取图片/解析文本；文档自动提取结构化正文并在上下文注入摘要，大文档可通过 `read_attachment` 动态工具分页读取。

主 Agent 执行时可以发送补充消息。Codex 主 Agent 会把运行中的补充消息通过 `turn/steer` 直接接入当前回合，使其无需等待本轮结束；当前回合不支持转向或转向失败时，消息会保留在原有队列中，在本轮结束后按原顺序继续。其他 CLI 主 Agent 以及尚未开始的补充消息继续按会话顺序执行，取消执行会同时取消尚未开始的补充消息。服务重启后，已排队的消息会保留，在该会话下次发送时按原顺序继续。未发送草稿按会话保留在当前浏览器标签页的内存中，刷新或关闭标签页后清除。

主 Agent 的每次 CLI 调用默认可运行 1800 秒。可在启动 FlowPilot 前设置环境变量 `FLOWPILOT_MAIN_AGENT_TIMEOUT`，接受 1 到 86400 秒的整数。例如在 PowerShell 中运行 `$env:FLOWPILOT_MAIN_AGENT_TIMEOUT = '3600'`。

分支的负责人、开发状态和备注保存在本机 `git_branch_note` 表，操作日志保存在 `git_operation_log` 表。所有写操作必须由用户在确认弹窗或明确按钮中触发；FlowPilot 不会在后台自动拉取、提交、推送或改写历史。

Git 网络操作（Fetch、Push、同步和批量集成中的远端步骤）会自动沿用本机代理：优先使用 `FLOWPILOT_GIT_PROXY`，其次读取 `HTTPS_PROXY` / `HTTP_PROXY` / `ALL_PROXY`，未设置时读取 Windows 系统代理（`ProxyEnable` / `ProxyServer`）。检测到代理后，FlowPilot 会把代理参数直接传给 Git 子进程，并忽略 `ProxyOverride` 与 `NO_PROXY` 的直连绕过规则，确保 Git 流量走代理；模型 API 保持原有连接方式。设置 `FLOWPILOT_GIT_PROXY=direct` 可临时关闭 Git 代理。

---

## 常用测试命令

```powershell
# 运行全部后端单元测试
.\.venv\Scripts\python.exe -m pytest -v

# 运行前端测试与构建验证
npm ci
npm test
npm run preview:test
npm run smoke
node --test frontend\git-graph.test.mjs frontend\kanban-model.test.mjs

# 桌面构建与冒烟测试（在干净副本运行）
.\scripts\build.ps1
.\desktop\smoke.ps1
.\desktop\test-download.ps1
```

---

产品版本取自 `VERSION`，应与最近发布的更新日志条目相符。FastAPI 的 0.4 是独立的接口元数据。备份、校验、恢复到新路径的命令和密钥边界见[恢复手册](docs/preview/s0/recovery.md)。

## 开发、设计与协作规范文档

开始编写代码或修改界面前，请务必先阅读以下规范文档：
- **总体目标与需求规划**：[docs/FlowPilot总体目标与需求规划.md](docs/FlowPilot总体目标与需求规划.md)
- **构建与协作贡献规范**：[docs/FlowPilot构建与协作贡献规范.md](docs/FlowPilot构建与协作贡献规范.md)
- **后端架构、接口与 Agent/CLI 设计规范**：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **UI 视觉、交互与动效规范**：[docs/UI-STANDARD.md](docs/UI-STANDARD.md)
