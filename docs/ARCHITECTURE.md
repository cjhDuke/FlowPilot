# FlowPilot 系统架构与后端设计规范

本文档定义 FlowPilot 的整体系统架构、核心模块职责，以及团队成员在扩展后端接口、工作流工具与评审 Agent 时必须遵守的设计规范。

---

## 1. 整体架构概览

FlowPilot 采用 **本地优先（Local-First）、单机一体化** 架构，每位开发者在各自电脑的 `127.0.0.1` 上独立运行完整系统：

- **Frontend (`frontend/dist/`)**：基于 Glisse 液态玻璃体系与 React Flow 画布构建的浅色工作台界面。外壳与交互层（`shell.js/css`、`paper.css`、`motion.css`、`rail.js/css`、`controls.js/css`、`toolbar.js`、`sky.js`、`press.js`）为清晰可读的纯文本模块，由后端直接静态托管。
- **Backend (`backend/`)**：基于 Python 3.12 + FastAPI + Pydantic v2 + SQLite 构建，提供项目管理、文档解析、DAG 图编译与并发执行、多角色评审 Agent 调度与 DeepSeek 智能规划接口。
- **Desktop (`desktop/`)**：基于 Windows .NET WinForms + WebView2 的轻量高清桌面壳（已开启 Per-Monitor V2 High-DPI 感知并内嵌品牌图标），通过 `desktop/host.py` 启动本地随机端口后端并加载 `frontend/dist/`。

---

## 2. 后端核心模块职责 (`backend/`)

| 模块文件 | 核心职责 |
| :--- | :--- |
| `main.py` | FastAPI 应用工厂 (`create_app` / `app_factory`)、SQLite 持久化、并发步骤执行器 (`execute_steps`)、运行租约防重入、内置 4 套回放示例与静态前端托管。 |
| `engine.py` | 工作流契约模型 (`Contract` / `Workflow`)、DAG 拓扑编译与校验 (`compile_graph`)、12 项工具目录 (`tool_catalog`) 与节点执行分发 (`evaluate`)。 |
| `agents.py` | 多角色评审 Agent（需求识别 `identify`、风险评估 `risk`、验收标准 `acceptance`、综合评审 `review`），采用结构化交接对象通信，不共享自由聊天历史。 |
| `planner.py` | 任务意图解析与工作流草稿生成，输出严格受 Pydantic 校验，生成草稿绝不自动执行。 |
| `document_tools.py` | 章节切分、长文档分块并发提炼、三级引文校验与 Markdown 报告生成。 |
| `providers.py` | 多供应商模型会话转发、SSE 流式解析及兼容网关降级重试。 |
| `key_store.py` | Windows 本机 DPAPI 安全密钥加密与持久化存储。 |
| `conversations.py` | 多轮对话历史持久化与恢复。 |
| `kanban.py` | 本地需求看板：四列状态、优先级、标签、负责人、位置排序与拖放持久化。 |
| `git_tree.py` | 只读 Git 信息：任意本地仓库/worktree 的引用、拓扑、上游领先落后、提交历史、文件统计与 diff。 |
| `office_documents.py` | Word（`.docx`）与 PowerPoint（`.pptx`）正文及表格解析。 |
| `deepseek_api.py` | DeepSeek HTTP 客户端封装，统一超时、重试与错误码映射。 |
| `tests/` | 覆盖文档处理、工作流引擎、多供应商调用、智能规划、需求看板与 Git 拓扑的 130 项自动化测试。 |

---

### 项目文件

单文件上传上限为 20 MiB。前端各入口共享 documents.js，服务端独立校验扩展名及流式累计大小。engine.py 读取 UTF-8 文本、Markdown 和文本型 PDF，office_documents.py 解析 DOCX、PPTX 正文及表格，按演示顺序读取幻灯片。Office 压缩包单项解压上限 20 MiB，合计 40 MiB。本地读取和报告流程支持大文本，分析节点保留 256000 字符限制。

### 模型调用和首页任务

桌面端的服务端口会变化，非敏感的供应商配置通过 `GET /api/settings/models` 和 `PUT /api/settings/models` 在本地 SQLite 表 `model_settings` 保存并恢复。序列化字段与接口契约均排除 API Key。

首页无附件的普通问答不创建项目。附加文件后发送任务时，通过 `PUT /api/projects/guided/{operation}` 创建新项目，同一个操作编号可安全重试。上传文件后，本地评审使用已有协作模板，原文转报告使用读取与报告节点。新项目先保存已校验的计划，用户确认后才创建运行。

`POST /api/chat` 接收消息、连接配置、可选项目 ID 和默认同供应商最近六轮上下文。通过 /api/conversations 在本地 SQLite 单独保存问答及关联项目 ID，首页和工作台共用对话历史。失败轮保留用户目标，未完成的回答以中断状态代替。切换供应商或接口地址后默认隔离聊天正文。发送“继续”时先尝试从本地记录恢复。仅当用户同意分享上文时才把相应对话发送给新供应商。服务按项目 ID 读取文件名和 ID，不将文件正文带入聊天。高级编辑继续使用原有的 `/plan` 接口。

同一对话保存附件 ID 和经校验的计划快照。恢复计划时检查文件 ID、重新校验流程并展示确认卡，不覆盖已有画布。旧记录缺少快照时用原始任务重新规划。明确的单文档摘要使用本地标准流程并走同一套图与文件校验。`local_only` 请求无法在本机完成规划时会返回 `needs_context`，不会请求模型。只有已展示确认卡、模型配置保持一致时，“继续”才等效于确认运行。

`providers.stream_text` 读取供应商 SSE 正文增量，兼容直接返回 JSON 的服务。`planner.chat` 隔离模型回复末尾的 `<flowpilot-plan>` 草稿，共用规划器的图校验与文件归属检查。浏览器通过 `chat-stream.js` 消费 NDJSON 的 `delta`、`done` 和 `error` 事件。只有完整的 `done/draft` 才能展示可执行计划。停止生成会中止请求，保留已经显示的文本。

`POST /api/providers/models` 和 `POST /api/providers/test` 使用 `connection` 对象，字段为 `protocol`、`base_url` 和 `model`。前者只查模型目录，后者发送单条简短探测消息。规划和运行可携带同一对象。未传对象的旧调用仍使用 DeepSeek。工作流中已有的 `mode: "DeepSeek"` 保持兼容，在界面显示为“在线模型”，实际调用服从本次请求。

`providers.py` 负责 OpenAI 兼容 Chat Completions 与 Anthropic Messages 的协议转换。自定义地址限公网 HTTPS，不跟随重定向。密钥通过请求头中的引用在后端解析，与连接参数一起通过 `ModelSession` 传入规划器和工作线程，不写入流程或全局变量。新增协议需同步测试列模型、探测、结构化输出和异常处理。

### 协作开发数据

协作开发与工作流执行彼此独立，共用同一个本地 SQLite：

- `GET/POST /api/kanban`、`PATCH/DELETE /api/kanban/{id}` 管理需求。状态只允许 `backlog/doing/review/done`，优先级只允许 `high/medium/low`；同一列用浮点 `position` 排序，写入后归一化为整千间隔。
- `GET /api/git/overview?repo=…`、`GET /api/git/topology?repo=…` 读取仓库概览与开发拓扑。`repo` 可省略，省略时使用项目根目录；也可传入任意本地文件夹，后端先验证目录和 `git rev-parse`，再执行只读命令。
- `GET /api/git/graph?repo=…&skip=…&limit=…` 按拓扑顺序追加更早的提交，每批最多 300 条。首页随拓扑一起返回。
- `GET /api/git/commits?repo=…&ref=…&query=…` 与 `GET /api/git/commits/{sha}?repo=…` 读取提交图、分支/标签装饰、文件 numstat 和 diff。diff 超过 200000 字符时截断并标记。
- `PUT /api/git/topology/notes` 保存分支负责人、状态、备注和颜色。备注以仓库公共 Git 目录为键，因此在主工作树和链接 worktree 中打开同一仓库时共享。
- `POST /api/git/branches`、`POST /api/git/branches/delete` 在指定提交创建本地分支或删除本地分支。删除默认使用安全模式，只有用户勾选后才使用强制删除；正在工作树中检出的分支和 `main`/`master` 会被拒绝。
- `POST /api/git/operations` 执行 `merge` 或 `rebase`。Merge 在目标分支的干净工作树中运行，Rebase 在源分支的干净工作树中运行；未提交改动、锁定的工作树或未完成的 Git 操作会阻止执行。冲突不会自动回滚，返回工作树路径供用户解决。

路径参数只用于 `git -C <path>`，不拼接 shell；引用和提交号分别经过正则与 `check-ref-format` 校验，所有 Git 命令 `shell=False`。接口不提供 checkout、fetch、commit 或 push。仓库的 `worktree list --porcelain` 结果会补齐路径、HEAD、detached/bare/locked 与逐 worktree 未提交文件数；分支拓扑并行计算 merge-base、领先/落后、上游与同一提交的远端/标签指向。

## 3. 后端设计规范（团队开发必读）

### 3.1 路径与单机独立运行规范
- **禁止硬编码绝对路径或特定 IP**：所有路径必须基于 `ROOT = Path(__file__).resolve().parent.parent` 计算：
  - 前端目录：`ROOT / "frontend" / "dist"`
  - 内置示例：`ROOT / "examples"`
  - 本地数据库：默认 `ROOT / "data" / "flowpilot.sqlite3"`（支持通过 `FLOWPILOT_DB` 环境变量覆盖，便于测试隔离）。
- 后端默认只绑定 `127.0.0.1`，不引入强制账号登录或局域网共享数据库逻辑。

### 3.2 接口与数据契约规范
- **严格 Pydantic 校验**：所有请求体与工作流节点参数均继承 `Contract`（严格字段与类型约束），拒绝未声明或非法参数。
- **确定性 HTTP 错误码**：
  - `400`：参数格式非法（如无效 API Key 字符）
  - `401`：缺少本次请求所需的 DeepSeek API Key
  - `404`：项目、文件、运行记录或报告不存在
  - `409`：需用户确认外部发送范围，或重复提交同一 `run_id`
  - `422`：工作流 DAG 校验失败（存在环路、自环、未知节点、重复连线、缺参、未注册工具、上游类型不匹配等）

### 3.3 DAG 引擎与多角色 Agent 规范
- **先编译校验，后执行**：任何保存或执行工作流的入口都必须经过 `compile_graph(flow)` 校验，确保有向无环图合法且上下游端口类型匹配。
- **并发与独立分支容错**：`execute_steps` 使用线程池并发执行无依赖节点；单个分支失败时不得破坏互不依赖分支的结果，且必须完整保留运行快照与节点耗时。
- **结构化交接（Agent Handoff）**：新增评审或处理 Agent 时，必须在 `agents.py` 中定义明确的 Pydantic 输出结构，禁止将原始聊天上下文无限制拼接传递。

### 3.4 安全与密钥隔离规范
- **本机密钥** 使用 Windows 当前账户 DPAPI 加密，密文和随机引用保存在 SQLite 的 api_keys 表中，支持重启后恢复。保存新密钥时通过 Authorization 发送，后续仅用引用。服务端校验协议和地址，使用供应商编号、协议和地址绑定密文。移除供应商、变更地址或清除密钥时删除原凭据。禁止明文回退，且绝不写入日志或前端明文。
- **外发二次确认**：涉及将本地文档正文发送到外部大模型的执行请求，必须要求前端显式传入 `confirmed=true` 与 `allow_external=true`。

### 3.5 测试与回归规范
- 新增或修改后端工具、API 路由或校验逻辑时，必须在 `backend/tests/` 中补充对应测试用例，且保证 `.\.venv\Scripts\python.exe -m pytest -v` 100% 通过。
- 若新增内置工具，请同步更新 `engine.py` 中的 `tool_catalog()` 与 `backend/tests/test_milestone.py` 中的工具集合断言。

## 后台运行与重试

对话和工作台向 `POST /api/projects/{key}/runs` 提交 `background: true`。服务先校验流程和外发授权，再由工作线程取得运行锁、写入运行快照及待执行步骤，提交成功后返回 HTTP 202 和运行 ID。省略该选项仍同步返回完整结果。客户端通过 `/api/runs/{id}/progress` 获取轻量进度，结束后读取详情。切换页面或刷新不会取消已接收的任务。运行依赖本机后台进程，服务异常退出后，下一次启动按运行锁识别中断记录。

对话页丢失响应时先查询原 ID。用户确认重试失败或中断的流程后才生成新 ID，沿用流程快照和项目文件引用，使用当前确认的模型连接。重试会重跑所有节点并保留原记录。模型返回空正文或结构错误时不自动重复调用，旧记录中的空 JSON 解析异常在展示时转换为中文提示。
