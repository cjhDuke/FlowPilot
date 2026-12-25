# FlowPilot

FlowPilot 是本地优先的多 Agent 代码工作台与文档工作流应用。文档、任务记录和密钥配置默认保存在本机，桌面端与浏览器共用同一套 FastAPI 服务；既可完成文档评审、原文提炼和报告生成，也可完成需求管理、隔离开发、测试验收与 PR 合并。

![FlowPilot 任务确认界面](docs/preview/guided/guide-confirm.png)

## 核心能力

- **文档工作流**：读取 TXT、Markdown、PDF、Word、PowerPoint，按确认后的 DAG 流程生成 Markdown 报告。
- **多 Agent 协作**：主 Agent 拆分可独立交付的子任务，按执行器能力派发、跟踪并整合结果。
- **本地代码工作台**：在独立 worktree 中分析、修改、检查和审查代码，支持并行开发、冲突处理与本地交付。
- **需求与 Git 协作**：使用看板管理需求，查看 Git 树，同步 GitHub Issues/PR，并在明确确认后执行写操作。
- **模型与数据安全**：支持 DeepSeek、OpenAI、Anthropic、兼容端点及多 CLI；密钥通过 Windows DPAPI 保存在本机，外发内容执行前确认。

## 快速开始

### 1. 准备环境

Windows 10/11、Python 3.12+、Node.js 22+、Git；桌面模式还需 Microsoft Edge 与 WebView2 Runtime。

### 2. 安装

```powershell
git clone https://github.com/cjhDuke/FlowPilot.git
cd FlowPilot
.\scripts\setup.ps1
npm ci
```

### 3. 启动

**桌面端**

```powershell
.\scripts\build.ps1
.\FlowPilot.exe
```

**浏览器开发模式**

```powershell
.\scripts\dev.ps1
```

打开 `http://127.0.0.1:8000/`。修改 `frontend/workbench/` 或 `frontend/collab-flow/` 后，先运行 `npm run build` 再刷新。

## 完成第一项任务

1. 打开 **新建任务**，选择 **需求评审** 或 **原文转报告**，点击 **添加文件**。
2. 点击 **预览计划**，核对步骤、输入和模型去向；只在必要时调整工作流。
3. 点击 **确认并运行**，完成后查看结果并点击 **下载报告**。

![上传文档并预览计划](docs/preview/guided/chat-plan.png)

![查看并下载报告](docs/preview/guided/guide-results.png)

需求评审和原文转报告可使用本地规则，无需密钥。涉及在线模型时，先在 **模型与密钥** 中完成配置；只有确认后的内容才会发送给对应供应商。

## 主要入口

| 入口 | 用途 |
| --- | --- |
| 新建任务 | 对话、需求评审、原文转报告和任务计划确认 |
| 工作台 | 查看流程、执行进度、报告和历史运行 |
| 主 Agent | 管理需求会话、执行器、子任务和交付结果 |
| 协作开发 | 需求看板、Git 树、worktree、PR 与冲突处理 |
| 模型与密钥 | 配置供应商、模型和本机加密凭据 |

协作开发支持按 PR 独立准备冲突处理工作树，并在长期集成工作树中重新同步目标分支、核对已验证目录树后顺序合并；合入或明确放弃后可清理工作树，同时保留分支、提交、恢复引用和会话记录。

## 开发与验证

```powershell
# 后端单元测试
.\.venv\Scripts\python.exe -m pytest -q

# 前端单元测试
npm test

# 工作台构建与浏览器冒烟
npm run preview:test

# 首页、引导流程与桌面冒烟
npm run smoke
.\desktop\smoke.ps1
```

架构、设计边界、协作流程和更完整的验证说明见 [AGENTS.md](AGENTS.md)。

## 文档导航

- [系统架构与后端规范](docs/ARCHITECTURE.md)
- [界面与交互规范](docs/UI-STANDARD.md)
- [权限与数据流说明](docs/DATA-FLOW-AND-PERMISSIONS.md)
- [升级、备份与发布](docs/MIGRATION-AND-RELEASE.md)
- [更新日志](CHANGELOG.md)
