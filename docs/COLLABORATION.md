# FlowPilot 小组协同开发指南

欢迎参与 FlowPilot 项目开发！为了保证多人在各自电脑上独立开发、高效协作且互不冲突，请严格遵循本指南。

---

## 1. 核心协作原则

1. **本地运行独立，源码版本一致**：
   - 团队所有成员通过 Git 共享源码与测试脚本。
   - 运行环境各自独立：**每人将自己的电脑作为本地主机运行（`127.0.0.1`）**。
   - **严禁**共用数据库、共用服务器环境或互相提交本地生成的数据库文件。
2. **密钥与敏感信息隔离**：
   - **绝对禁止**将任何 DeepSeek API Key、个人 `.env` 配置或 `.sqlite3` 数据库文件提交到 Git 仓库中。
   - 根目录 `.gitignore` 已配置自动忽略本地临时文件、虚拟环境及数据目录。

---

## 2. Git 分支与提交流程

1. **保持 `main` 分支干净可运行**：
   - `main` 分支永远保持可编译、可测试状态。
2. **功能开发分支命名规范**：
   - 新功能：`feat/<your-name>-<feature-name>` （例如 `feat/zhangsan-workflow-export`）
   - 问题修复：`fix/<your-name>-<bug-name>` （例如 `fix/lisi-node-connection`）
3. **提交前本地自测与验证**：
   - 提交 Pull Request 前，请确保在本地完成以下验证：
     - 后端测试通过：`& .venv/Scripts/pytest backend/tests/`
     - 前端构建成功：`pnpm --dir frontend build`

---

## 3. 禁止提交清单（FAQ）

- ❌ `local-course-materials/`（课程报告、答辩文件与历史评测工具）
- ❌ `.venv/` 或 `venv/`（Python 虚拟环境）
- ❌ `node_modules/`（前端依赖包）
- ❌ `frontend/dist/`（前端打包产物）
- ❌ `backend/data/*.sqlite3`（本地 SQLite 数据库）
- ❌ 任何包含真实 API Key 的 `.env` 或配置文件
