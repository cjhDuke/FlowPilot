# FlowPilot 小组协同开发规范

本文档约定小组成员在各自电脑上基于同一份源码并行开发 FlowPilot 时的协作原则、Git 工作流、验收标准与禁止提交清单。

---

## 1. 核心协作原则

1. **源码共享，主机独立**：
   - 小组成员通过 Git 协同维护代码与文档。
   - **每人使用自己的电脑作为独立主机（`127.0.0.1`）运行与调试**，无需共用同一台服务器或数据库。
2. **数据与密钥绝不入库**：
   - 本地运行产生的 `data/flowpilot.sqlite3`、`.venv/`、`.env` 和本机编译的 `FlowPilot.exe` 仅保留在各自电脑，严禁提交到远程仓库。
   - Windows 下选择保存密钥时，当前用户的 DPAPI 会加密密钥并写入本机 SQLite，重启可复用。清除密钥后保存或删除供应商可移除记录。跨账户恢复后若无法解密，请重新输入。切勿提交凭据、数据库、备份或浏览器资料。
3. **修改前先读规范**：
   - 改界面、样式、动效或组件前，先阅读 [UI 设计与动效标准](UI-STANDARD.md)。
   - 改后端接口、DAG 引擎、工具或 Agent 前，先阅读 [系统架构与后端设计规范](ARCHITECTURE.md)。

---

## 2. Git 分支与提交流程

### 2.1 分支策略
- **`main` 分支**：始终保持干净、可直接运行、全部测试通过的状态，禁止直接在 `main` 上提交未经验证的半成品。
- **功能/修复分支**：每次开发前从最新 `main` 切出独立分支：
  - 新功能：`feat/<姓名或缩写>-<简短功能名>`（如 `feat/zhangsan-export-pdf`）
  - 修缺陷：`fix/<姓名或缩写>-<简短问题描述>`（如 `fix/lisi-rail-scroll`）
  - 文档/样式：`docs/<主题>` 或 `style/<主题>`

### 2.2 标准日常操作
```powershell
# 1. 同步最新 main
git checkout main
git pull origin main

# 2. 创建自己的开发分支
git checkout -b feat/yourname-my-feature

# 3. 本地开发、测试通过后提交
git status
git add <修改的文件>
git commit -m "feat(backend): add custom report template"

# 4. 推送分支并在 GitHub 发起 Pull Request 合并到 main
git push -u origin feat/yourname-my-feature
```

### 2.3 Commit Message 约定
建议采用简洁的 Conventional Commits 前缀，方便追溯改动范围：
- `feat(backend): ...` / `feat(ui): ...`：新增功能或界面模块
- `fix(backend): ...` / `fix(ui): ...` / `fix(desktop): ...`：修复缺陷
- `refactor(...): ...`：重构与目录整理
- `docs: ...`：文档与规范更新
- `test: ...`：补充或更新自动化测试

---

## 3. 提交前自测验收清单（必须全部通过）

在提交 PR 之前，请在自己电脑上完成以下检查：
1. **后端测试全绿**：
   ```powershell
   .\.venv\Scripts\python.exe -m pytest -v
   ```
2. **本地单机运行正常**：
   - 运行 `.\scripts\dev.ps1`，打开 `http://127.0.0.1:8000/` 确认首页、内置回放示例、工作台画布与控制台无报错。
   - 如修改了 `desktop/` 源码，运行 `.\scripts\build.ps1` 并双击 `FlowPilot.exe` 确认高清显示且图标正常。
3. **无脏文件与敏感信息**：
   - 执行 `git status` 与 `git diff`，确认未混入个人密钥、本地数据库、虚拟环境或临时调试文件。

---

## 4. 禁止提交到远程的文件清单

以下目录/文件已在 `.gitignore` 中配置忽略，请勿强制 `git add -f` 提交：
- `local-course-materials/`（个人本地保留的课程报告、答辩 PPT 等资料）
- `.venv/`、`venv/`、`__pycache__/`、`.pytest_cache/`（Python 虚拟环境与缓存）
- `data/`、`*.sqlite3`、`*.db`（各自电脑本地生成的项目与运行数据库）
- `/FlowPilot.exe`、`desktop/FlowPilot.exe`、`desktop/packages/`、`release/`（本地编译与发行产物）
- `.env`、`.env.*`（个人本地环境变量，绝不提交任何 API Key）

> **注意**：`frontend/dist/` 包含当前新版 Glisse UI 的直接可编辑源码文件（`shell.css/js`、`paper.css`、`rail.css/js`、`controls.css/js`、`motion.css`、`index.html` 等），**属于受 Git 追踪的正式源码**，修改界面后需正常提交。
