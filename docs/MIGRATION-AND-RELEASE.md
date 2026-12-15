# FlowPilot 升级迁移、故障恢复与发布指南

> 适用版本：当前产品版本见根目录 `VERSION`（与 `backend/main.py` 中的 FastAPI 元数据版本独立管理）。

---

## 1. 支持环境与已知限制

- **推荐环境**：Windows 10 / 11 (x64)、Python 3.12+、Node.js 22+、Git 2.40+、Microsoft Edge & WebView2 Runtime。
- **浏览器模式**：macOS / Linux 可运行 Web 浏览器模式（Windows DPAPI 密钥存储仅在 Windows 生效，跨 Windows 账户迁移加密密钥不作保证）。
- **已知边界**：
  - Git worktree 提供工作目录分离，但不等同于操作系统级沙箱隔离；
  - 外部 CLI（如 Codex / Claude）未公开的额度与内部子代理状态如实标注为“未知”；
  - 含中文与空格的本地仓库路径已纳入自动化回归测试，建议开启 Git `core.quotepath=false` 以便终端清晰展示中文文件名。

---

## 2. 干净环境安装与首个任务

```powershell
# 1. 初始化 Python 虚拟环境与后端依赖
.\scripts\setup.ps1

# 2. 安装前端构建依赖
npm ci

# 3. 构建前端工作台与 Windows 高清桌面壳（生成根目录 FlowPilot.exe）
.\scripts\build.ps1
```

双击 `FlowPilot.exe` 启动后：
- 左侧导航栏可自由切换「新建任务（文档工作流）」与「代码工作台」；
- 在代码工作台绑定一个本地 Git 仓库即可发起只读分析、隔离修改、独立测试验收、独立审查、并行开发或套用标准模板；
- 点击顶栏 **维护与诊断** 可随时查看环境体检、数据流说明、执行安全备份或导出脱敏诊断包。

---

## 3. 旧版升级、备份与迁移失败回退

### 3.1 自动与手动备份
- **升级前自动保护**：从旧版库升级到 S3 / S5 / S6 / S7 新表结构时，后端会自动使用 SQLite 在线 backup API 生成 `<db_stem>.pre-s*-<UTC>.sqlite3` 并执行 `PRAGMA quick_check`。
- **界面一键备份**：在代码工作台 → **维护与诊断** → 点击 **创建安全备份**，将在 `<db_dir>/backups/` 下生成带 SHA-256 与外键校验的独立快照（绝不覆盖旧备份；低磁盘空间 `< 512 MiB` 时自动阻止写入）。
- **命令行备份/校验**：
  ```powershell
  .\.venv\Scripts\python.exe scripts\recovery.py backup data\flowpilot.sqlite3 data\backups\manual.sqlite3
  .\.venv\Scripts\python.exe scripts\recovery.py verify data\backups\manual.sqlite3
  ```

### 3.2 迁移失败或异常回退步骤
> **安全原则**：恢复永远写入新文件路径，绝不直接覆盖活跃中的数据库；数据库回退不会撤销已交付到用户本地仓库的 Git 分支。

1. 关闭正在运行的 `FlowPilot.exe` 或 `uvicorn` 服务。
2. 选择最近的校验通过备份（如 `.pre-s7-*.sqlite3` 或 `backups/*.sqlite3`），恢复至新路径：
   ```powershell
   .\.venv\Scripts\python.exe scripts\recovery.py restore "<备份文件路径>" "<新目标库路径>"
   ```
3. 通过环境变量指向恢复库验证历史与成果完整无误：
   ```powershell
   $env:FLOWPILOT_DB = "<新目标库路径>"
   .\.venv\Scripts\python.exe -m uvicorn main:app_factory --factory --app-dir backend --host 127.0.0.1 --port 8765
   ```
4. 确认所有历史项目、报告、对话与任务记录完好后，再将旧库重命名留档并替换为恢复库。

---

## 4. 工具路径变更与工作区清理

- **工具路径变更**：若 `codex`、`claude` 或 `git` 安装路径变化，更新系统 `PATH` 后在 **维护与诊断** 页点击 **重新检测**；路径不可用时系统会给出中文排查提示且绝不伪造通过或静默切换至昂贵模型。
- **归档工作区安全清理**：在 **维护与诊断** 页查看工作区归属盘点。仅状态为“已归档可安全清理”的 FlowPilot 自建 worktree 允许勾选清理；用户原仓库、运行中任务与待审工作区均受服务端硬性保护（返回 `409` 拒绝）。

---

## 5. 发布前自检清单（仅在用户授权时执行推送/发布）

```powershell
# 1. 运行版本、文档与产物一致性检查
.\.venv\Scripts\python.exe scripts\release_check.py

# 2. 全量前后端与桌面端验证
.\.venv\Scripts\python.exe -m pytest backend/tests/test_s8_stability.py backend/tests/test_s7_templates.py backend/tests/test_s6_core.py -q
npm run build
npm test
npm run preview:test
.\scripts\build.ps1
.\desktop\smoke.ps1
```

核对未跟踪个人文件（如 `agent.md`）未被暂存或打入发布包；**未经用户当次明确授权，严禁执行 `git push` 或创建远程 Release**。
