# FlowPilot · 本地优先的可视化工作流引擎与 AI 辅助平台

FlowPilot 是一款专为高校课程设计、小组协作及本地单机运行打造的智能工作流编排与文档处理系统。系统支持可视化拖拽编排、多节点条件分支与循环、内置文档解析，并支持按需接入 DeepSeek API 实现智能化工作流草稿生成。

---

## 📂 仓库目录结构

```text
FlowPilot/
├── backend/               # FastAPI 后端核心引擎、工具函数及 pytest 测试
├── frontend/              # React + Vite + Ant Design 工作台前端源码
├── desktop/               # C#/.NET 桌面端宿主、WebView2 封装与启动脚本
├── examples/              # 工作台内置回放演示样例与测试文档（JSON/PDF/TXT）
├── scripts/               # 本地 PowerShell 开发辅助脚本（setup, dev, build）
├── docs/                  # 架构设计 (ARCHITECTURE.md) 与协作指南 (COLLABORATION.md)
└── local-course-materials/# [已忽略] 课程报告、答辩文件与历史验收工具（完整保留）
```

---

## 🚀 5 分钟本地快速启动（每人电脑即主机）

本项目采用 **本地优先、独立运行** 架构。每个小组成员在自己电脑上将仓库克隆到本地后，均可将本机作为独立主机运行（不与他人共用数据库、不共用服务器环境）。

### 1. 环境要求
- **Python**: `3.12+`
- **Node.js**: `LTS`（自带 npm）
- **pnpm**: 推荐（若未安装，`setup.ps1` 会自动全局安装）

### 2. 初始化环境（首轮运行或依赖更新时执行）
打开 PowerShell 5.1，在仓库根目录下执行：
```powershell
.\scripts\setup.ps1
```
该脚本会自动创建 Python 虚拟环境 `(.venv)`、安装后端依赖并执行 `pnpm install` 安装前端依赖。

### 3. 一键启动前后端开发服务
```powershell
.\scripts\dev.ps1
```
启动后：
- **后端服务**运行于：`http://127.0.0.1:8000`（支持热重载）
- **前端工作台**运行于：`http://127.0.0.1:5173`

### 4. 接入 DeepSeek API（内存级安全隔离）
进入前端页面后，若需使用 AI 智能规划功能，请点击右上角在弹出框中临时输入您自己的 **DeepSeek API Key**。
> 🔒 **安全承诺**：API Key 仅保存在浏览器内存与单次请求的 `Authorization` 头中，**绝不写入后端数据库、绝不入库、绝不上传**。

---

## 🛠️ 常用开发与测试命令

- **运行后端单元测试 (pytest)**:
  ```powershell
  & .venv/Scripts/pytest backend/tests/
  ```
- **构建前端静态资源**:
  ```powershell
  .\scripts\build.ps1
  ```
- **构建桌面端应用 (.exe)**:
  ```powershell
  Set-Location desktop; .\build.ps1
  ```

---

## 📚 延伸阅读
- [系统架构文档 (docs/ARCHITECTURE.md)](file:///c:/Users/DukeChen/Desktop/FlowPilot/docs/ARCHITECTURE.md)
- [小组协作指南 (docs/COLLABORATION.md)](file:///c:/Users/DukeChen/Desktop/FlowPilot/docs/COLLABORATION.md)
