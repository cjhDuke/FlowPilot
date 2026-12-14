# FlowPilot 小组协同开发规范

本文档约定小组成员在各自电脑上基于同一份源码并行开发 FlowPilot 时的协作原则、Git 工作流、验收标准与禁止提交清单。

---

## 1. 核心协作原则

1. **源码共享，主机独立**：
   - 小组成员通过 Git 协同维护代码与文档。
   - **每人使用自己的电脑作为独立主机（`127.0.0.1`）运行与调试**，无需共用同一台服务器或数据库。
2. **数据与密钥绝不入库**：
   - 本地运行产生的 `data/flowpilot.sqlite3`、`.venv/`、`.env` 和本机编译的 `FlowPilot.exe` 仅保留在各自电脑，严禁提交到远程仓库。
   - DeepSeek API Key 仅在工作台界面临时输入并保存在内存，严禁写入任何源码或配置文件。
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

### 2.4 使用 FlowPilot 的协作开发面板

- 左侧进入 **协作开发 → Git 树**，点击左上角仓库名切换到自己的 worktree 路径；最近路径会保存在本机。
- 每个 Agent 使用独立 worktree，并在分支卡片中填写负责人、状态和备注。暂时不参与集成时使用“工作树 → 锁定”，避免其他流程误同步或删除。
- 顶栏“视图设置”在一个浮层中管理分支范围、提交范围和拓扑精简：分支可切换单人开发、远端协作、全部分支或逐项自定义，默认包含集成分支、HEAD、worktree 检出分支、origin/upstream 主线和当前开发分支的远端跟踪引用；提交范围可选全部提交或仅未合并；拓扑精简可隐藏未关注的已合并侧枝、折叠连续历史提交。关注项始终优先保留，远端标签随关注项展示，“全部分支”保留全部历史侧枝，浮层支持一键恢复默认。
- 交接前点击“交接”，复制仓库、集成分支、HEAD、上游、工作树、未合并分支和最近操作的摘要，直接粘贴给下一个 Agent。
- 需要连续处理多个分支时，先在“批量”中预览命令和阻塞原因，再统一执行；遇到冲突会立即暂停。
- 冲突在“冲突”面板中处理：逐文件比较共同祖先、我方、对方和当前工作区，解决后继续或中止。
- Agent 冲突处理与普通操作共用同一面板：选择模型后点击“交给 Agent 自动处理”，Agent 可按需列目录、读取和搜索仓库文件，再写回冲突文件；FlowPilot 负责校验、备份、暂存并继续 Git 操作。开启“连续自动处理”时会复用同一会话处理下一轮冲突，默认最多 6 轮。密钥只在本机解密，Git 命令始终由 FlowPilot 执行。
- 当前本地模型执行器只具备文件读取、搜索和冲突文件写回工具，不具备终端和测试执行能力；完成 Git 操作后验证仍显示“待运行”。CLI/Harness 可用于后续补齐测试与命令执行，目前只保留统一接口。
- Agent 的“暂停 / 人工接管”会阻止本轮模型结果写回。Git 操作完成只代表冲突已解除，测试结果仍显示“验证待运行”或真实反馈，不能据此宣称集成验证通过。
- 所有写操作都会进入“记录”，可按 Reflog 恢复点建分支。FlowPilot 不会在后台自动 fetch、commit、push 或改写历史。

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
