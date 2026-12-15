# FlowPilot · 本地优先的多 Agent 代码工作台与文档工作流

FlowPilot 是一款采用 **本地优先（Local-First）** 架构的软件工程多 Agent 协作与可视化文档工作流工作台。所有数据、任务历史与加密凭据均保存在本机 `127.0.0.1`（无需共用远程服务器），在保留原有 DAG 文档工作流的同时，提供完整可控的本地代码工作台（S1–S8）：只读全仓分析、独立 Git worktree 修改与差异交付、变更绑定的独立测试与人工验收、多项目持久化调度队列与中断恢复、跨工具独立只读审查、多工作流并行开发与三路集成、跨项目复用工作流模板与策略透明面板，以及日常运维备份、工作区安全清理与脱敏诊断导出。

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
│   ├── conversations.py     # 多轮对话历史持久化
│   ├── office_documents.py  # DOCX/PPTX 解析器
│   ├── deepseek_api.py      # DeepSeek API 客户端封装
│   ├── requirements.txt     # Python 依赖清单
│   └── tests/               # 后端单元测试与恢复演练
├── frontend/                # 新版 Glisse 液态玻璃工作台前端
│   ├── workbench/           # 项目任务预览源码
│   └── dist/                # 旧工作台和静态资源，另托管独立构建的预览
├── desktop/                 # Windows High-DPI WebView2 桌面壳（FlowPilot.cs / host.py / FlowPilot.ico）
├── examples/                # 内置 4 套回放示例与演示文档（需求协作、分支汇合、课程资料等）
├── scripts/                 # 一键环境初始化 (setup.ps1)、本地开发 (dev.ps1)、桌面构建 (build.ps1)
├── docs/                    # 完整开发与设计规范文档
│   ├── ARCHITECTURE.md      # 系统架构与后端设计规范
│   ├── UI-STANDARD.md       # 界面、动效与液态玻璃 UI 设计规范
│   └── COLLABORATION.md     # 小组 Git 协作与开发流程规范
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

---

## 常用测试命令

```powershell
# 运行全部后端单元测试
.\.venv\Scripts\python.exe -m pytest -v
npm ci
npm test
npm run preview:test
npm run smoke
# 以下三项在干净副本运行，构建会替换该副本的 FlowPilot.exe
.\scripts\build.ps1
.\desktop\smoke.ps1
.\desktop\test-download.ps1
```

---

产品版本取自 `VERSION`，应与最近发布的更新日志条目相符。FastAPI 的 0.4 是独立的接口元数据。备份、校验、恢复到新路径的命令和密钥边界见[恢复手册](docs/preview/s0/recovery.md)。

## 开发、设计与协作规范文档

开始编写代码或修改界面前，请务必先阅读以下三份规范文档：
- **后端架构与设计规范**：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **UI 视觉、动效与组件规范**：[docs/UI-STANDARD.md](docs/UI-STANDARD.md)
- **小组协作与 Git 提交流程规范**：[docs/COLLABORATION.md](docs/COLLABORATION.md)
