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
| `planner.py` | 基于 DeepSeek 的任务意图解析与工作流草稿生成，输出严格受 Pydantic 校验，生成草稿绝不自动执行。 |
| `document_tools.py` | 本地 `.txt` / `.pdf` 文档读取、章节切分、证据引用边界校验与 Markdown 报告生成。 |
| `deepseek_api.py` | DeepSeek HTTP 客户端封装，统一超时、重试与错误码映射。 |
| `tests/` | 覆盖文档处理 (`test_documents.py`)、工作流引擎与 API 边界 (`test_milestone.py`)、智能规划 (`test_planner.py`) 的 25 项自动化测试。 |

---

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
- **DeepSeek API Key 绝不落盘**：后端仅通过 `request_model_key(request)` 从当前请求的 `Authorization: Bearer <key>` 头部读取密钥，不写入 SQLite、不写入日志、不读取写死在代码里的环境变量作为静默默认密钥。
- **外发二次确认**：涉及将本地文档正文发送到外部大模型的执行请求，必须要求前端显式传入 `confirmed=true` 与 `allow_external=true`。

### 3.5 测试与回归规范
- 新增或修改后端工具、API 路由或校验逻辑时，必须在 `backend/tests/` 中补充对应测试用例，且保证 `.\.venv\Scripts\python.exe -m pytest -v` 100% 通过。
- 若新增内置工具，请同步更新 `engine.py` 中的 `tool_catalog()` 与 `backend/tests/test_milestone.py` 中的工具集合断言。
