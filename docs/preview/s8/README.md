# S8 交付与验收说明（日常稳定使用、升级迁移与发布验收）

> 对应总计划：`docs/FlowPilot-长期开发总计划.md` 第 04 节 S8 与第 07 节对照样本。  
> 产品版本：保持 `VERSION = 1.2.0`（按用户批复不升级版本号；API 元数据版本独立为 `0.4`）。

---

## 1. 本阶段交付内容

1. **统一维护与诊断后端**（`backend/maintenance.py`，挂载于 `/api/workbench/maintenance/*`）：
   - `GET /maintenance/health`：版本区分说明、Python/Git/Node 探测、SQLite 体积与 `quick_check`、磁盘剩余空间低阈值告警（支持 `FLOWPILOT_DISK_WARN_MB`）、外部工具路径探测与中文修复提示。
   - `GET /maintenance/data-flow`：6 大类数据去向与权限透明清单。
   - `GET /maintenance/backups` & `POST /maintenance/backup`：历史 `.pre-s*` / 手动备份列表与回退命令、一键在线安全备份（SHA-256 + `quick_check` + `foreign_key_check` + 低盘空间 507 保护）。
   - `GET /maintenance/workspaces` & `POST /maintenance/workspaces/cleanup`：FlowPilot 自建工作区归属盘点与严格白名单二次确认清理（原仓库、活跃、待审与未登记路径均返回 409 硬拒绝）。
   - `POST /maintenance/diagnostics/preview` & `/export`：可选范围脱敏诊断包预览与 `.json` 下载（强制过滤私钥、API 密钥、Token、Bearer 与用户名绝对路径）。
   - 支持只读降级开关 `FLOWPILOT_MAINTENANCE_WRITE=0`。
2. **浅色液态玻璃「维护与诊断」前端面板**（`frontend/workbench/maintenance.jsx`）：
   - 入口位于代码工作台顶栏次要链接 **维护与诊断**（不挤占 5 个主任务 Tab），零原生 `<select>`，窄屏自适应无溢出。
3. **发布一致性自检脚本与规范文档**：
   - `scripts/release_check.py`：自动核对 `VERSION`、`CHANGELOG.md`、必备文档、`FlowPilot.exe` SHA-256 及未跟踪个人文件提醒。
   - `docs/DATA-FLOW-AND-PERMISSIONS.md` 与 `docs/MIGRATION-AND-RELEASE.md`。
   - 更新 `README.md` 与 `CHANGELOG.md`（新增未发布变更说明，保持 `VERSION = 1.2.0`）。

---

## 2. 自动化稳定性与故障演练证据

| 验证项 | 命令 / 范围 | 结果 |
|---|---|---|
| S8 稳定性与故障演练（8 项） | `pytest backend/tests/test_s8_stability.py -q`（S0 旧库升级+在线备份+recovery 恢复、中文与空格路径仓库、工具路径失效提示、低磁盘空间 507 保护、工作区安全清理边界、诊断包零敏感值泄漏、只读降级开关、发布检查脚本） | **8/8 PASS** |
| S6–S8 后端联合回归 | `pytest backend/tests/test_s8_stability.py backend/tests/test_s7_templates.py backend/tests/test_s6_core.py -q` | **17/17 PASS** |
| 前端构建与单测 | `npm run build && npm test`（含 `frontend/maintenance.test.mjs`） | **56/56 PASS** |
| 真实 Edge 宽/窄屏 E2E | `npm run preview:test`（覆盖 S1–S8，含点击「维护与诊断」→ 环境体检与数据流 → 生成脱敏预览 → 无横向溢出与零 `pageerror`） | **PASS** (1m48s) |
| 桌面构建与 WebView2 冒烟 | `.\scripts\build.ps1 && .\desktop\smoke.ps1` | **PASS** (12s) |
| 发布一致性检查 | `.\.venv\Scripts\python.exe scripts\release_check.py` | **PASS** |

---

## 3. 第 07 节十项对照样本汇总与日常试用跟踪

> 说明：以下前 7 项汇总了 S0–S7 阶段已完成的真实仓库/离线演练证据；“连续两周日常试用”及剩余日常对比项留待用户在真实日常开发中持续记录，本报告不提前勾选未完成的长期试用项。

| # | 样本类别 | 对应阶段 / 实测记录 | 关键观察与已知代价 | 状态 |
|---|---|---|---|---|
| 1 | 局部修复 #1 | S2.5 真实 Agent 修复 `backend/main.py` 运行历史筛选（`4327ef6`） | 差异审阅与本地分支交付可控，零误改原工作区 | 已实测 |
| 2 | 局部修复 #2 | S3 隔离测试捕获“两项目共享筛选”回归 + 退回修复复验 | 防止旧通过记录掩盖新改动 | 已实测 |
| 3 | 跨模块开发 #1 | S6 FlowPilot 克隆库双真 Codex 并行修改 `scheduler.py` + `overview.jsx`（255.7s） | 无需人工复制上下文，集成后直通 S3 验收与分支交付 | 已实测 |
| 4 | 跨模块开发 #2 | S6 第二纯 Python 仓库双真 Codex 并行开发（24.61s） | 验证跨技术栈复用，无 FlowPilot 目录硬编码假设 | 已实测 |
| 5 | 现有改动审查 #1 | S5 Codex 开发 + 阿里云独立只读审查（12.81s / 2961 tokens，3 条有依据意见） | 独立意见可逐条采纳/拒绝并留存理由，转交失败仅重发不重跑 | 已实测 |
| 6 | 现有改动审查 #2 | S7 `diff-review` 模板复用与策略透明面板 | 规则来源清晰可见，硬约束不满足停在 `paused_policy` | 已实测 |
| 7 | 多项目并行 / 中断恢复 / 集成冲突 / 发布前检查 | S4 队列与中断恢复 + S6 冲突归因与返工上限 + S7 `release-prep` + S8 备份回退与脱敏诊断 | 故障演练均无越权写入、无误删用户文件、无敏感值泄漏 | 已实测 |
| 8–10 | **两周连续日常试用对比（待用户后续记录）** | 日常真实开发中对比「直接用 Agent」vs「FlowPilot 工作台」的人工分钟、手动交接与复用意愿 | 留待用户实机日常使用后补充真实记录 | 待日常试用 |

---

## 4. 用户实机验收步骤

1. 双击根目录 `FlowPilot.exe`，切换到左侧 **代码工作台**。
2. 点击顶栏副栏的 **维护与诊断** 链接按钮。
3. 核对 **1. 版本与环境体检**（产品版本 `1.2.0`、API 版本 `0.4`、数据库 `ok`、磁盘空间与工具状态）。
4. 在 **2. 数据库备份与工作区安全清理** 中点击 **创建安全备份**，确认生成带 SHA-256 校验的备份并可展开查看回退命令。
5. 核对 **3. 权限与数据流透明说明** 的 6 类数据去向。
6. 在 **4. 可预览脱敏诊断包导出** 点击 **生成脱敏预览**，确认无本机敏感凭据与用户名明文，点击 **导出脱敏诊断包 (.json)** 验证下载。
7. 点击 **返回工作台**，确认原任务上下文与各 Tab 切换正常。
