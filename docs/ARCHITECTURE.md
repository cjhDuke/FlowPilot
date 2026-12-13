# FlowPilot 系统架构与模块设计文档

本文档详细介绍了 FlowPilot 的整体系统架构、核心模块职责、前后端交互设计及关键安全机制。

---

## 1. 整体架构概览

FlowPilot 采用前后端分离、轻量化本地优先（Local-First）的设计模式：
- **Frontend (`frontend/`)**: 基于 React、Vite、TypeScript 与 Ant Design 构建的高性能单页应用，使用 `@xyflow/react` 提供直观的流程图拖拽编排画布。
- **Backend (`backend/`)**: 基于 Python FastAPI 构建的高性能 RESTful API 服务，内嵌 SQLite 数据库引擎（默认存储于本地 `data/` 目录），提供工作流图解析、拓扑排序、节点安全沙盒评估与 DeepSeek API 转发。
- **Desktop (`desktop/`)**: 基于 C# (.NET) 及 WebView2 的纯本地桌面宿主（`FlowPilot.cs`），可通过 `host.py` 将 Python 后端与静态前端打包为单机桌面应用。

---

## 2. 核心模块职责

### 2.1 后端模块 (`backend/`)
- **`main.py`**: FastAPI 应用工厂与路由主入口。负责项目管理、文件上传、工作流保存校验、运行调度及静态资源托管。
- **`engine.py`**: 工作流有向图（DAG）编译、拓扑排序检查（`compile_graph`）、节点安全计算求值器（`evaluate`）与文档解析器。
- **`planner.py`**: 基于 DeepSeek 大模型的智能工作流草稿生成与结构化校验（使用 Pydantic 定义 `Draft` 与 `Feedback`）。
- **`document_tools.py`**: 本地 TXT / PDF 文档提取与文本切片工具。
- **`deepseek_api.py`**: 对接 DeepSeek 官方 API 的客户端封装。
- **`tests/`**: 包含 `test_documents.py`、`test_milestone.py`、`test_planner.py`，确保后端核心逻辑的 100% 单元测试通过率。

### 2.2 前端模块 (`frontend/`)
- **`workbench.tsx`**: 核心工作台画布、节点属性配置面板、运行状态监控、内置样例回放及 API Key 动态注入栏。
- **`vite.config.ts`**: 前端 Vite 构建配置，配置了 `/api` 代理至 `http://127.0.0.1:8000` 并允许安全读取上层 `examples/` 目录样例。

---

## 3. 数据流与安全机制

1. **本地存储隔离**:
   每个开发人员在本地运行 `dev.ps1` 时，所有项目元数据、工作流结构与运行历史均独立存储于本机的 `backend/data/flowpilot.sqlite3` 中，团队成员之间的数据互不干扰。
2. **API Key 内存隔离**:
   DeepSeek API Key 不会固化在任何配置文件或数据库中。用户在前端输入后，通过 HTTP `Authorization: Bearer <key>` 头部传递给后端，后端仅在当前代理请求中临时使用，确保密钥绝对安全。
