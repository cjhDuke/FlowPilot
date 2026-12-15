# S7 验收说明：跨项目复用开发规范与调度策略

> **交付日期**：2026-12-15  
> **入口**：双击仓库根目录 `FlowPilot.exe` → 左侧「代码工作台」→ 顶部「模板」

---

## 1. 本阶段交付内容

1. **四套内置可复用工作流模板**（[backend/workflow_templates.py](../../backend/workflow_templates.py)）：
   - `small-fix`（小修复标准流）：默认单执行者（不启动第二个 Agent）→ 隔离修改 → 项目检查 → 人工验收。
   - `cross-module-feature`（跨模块功能并行流）：按需评估复杂度并给出中文调度理由（`dispatch_rationale`），复杂跨模块任务桥接 S6 并行方案，简单需求建议回退单人。
   - `diff-review`（现有差异只读审查流）：强制只读（`write_scope.mode="readonly"`），严禁写入工作区。
   - `release-prep`（发布准备检查流）：强制只读盘点与验证，生成发布检查单与更新说明草案，**默认 `auto_push=false` 绝不推送远程**。
2. **四层策略解析与来源追踪**（[backend/policy_resolver.py](../../backend/policy_resolver.py)）：
   - 优先级：`系统默认 < 模板默认 < 模板版本 < 项目覆盖 (wb_repo_policy) < 本次运行覆写`，逐项标注来源。
   - 实时探测执行器并诚实标注外部工具额度为 `unknown`、外部 CLI 模型核验为 `unverified`。
   - 硬约束护栏：工具不可用、禁止外发、禁止自动升级（`forbid_upgrade=true`）或要求可核验模型却不可核验时，自动停在 `paused_policy` 并阻断 `/start`，绝不静默升配更昂贵工具。
3. **版本冻结、模板净化与原权限重试**：
   - 编辑模板仅追加新版本（`wb_workflow_template_ver`），旧运行回看始终保持当时的 `template_version`、`resolved_policy` 与事件图；`/retry` 默认严格复用冻结权限，不静默套用新版新权限。
   - 模板保存与导入导出强制扫描拦截绝对路径、密钥/Token 与私人会话 ID。
4. **前端「模板」页与左侧栏防卡顿优化**：
   - [frontend/workbench/templates.jsx](../../frontend/workbench/templates.jsx)：浅色液态玻璃 Glisse 风格，零原生 `<select>`，无画布极简一键开跑、生效策略来源透明面板、项目策略配置、模板脱敏导入导出、真实事件运行图。
   - [frontend/dist/shell.js](../../frontend/dist/shell.js) + [frontend/workbench/workbench-s1.jsx](../../frontend/workbench/workbench-s1.jsx)：代码工作台 iframe 改为 keep-alive 保活，且首屏异步加载外部工具探测，消除从左侧栏切回代码工作台时的重新加载卡顿。

---

## 2. 自动化与实机回归证据

| 验证项 | 命令 | 结果 |
|---|---|---|
| S7 后端专项（双项目复用、改版不改历史、原权限重试、4 类硬约束暂停、按需调度、净化拦截、降级开关与 `.pre-s7` 备份） | `.\.venv\Scripts\python.exe -m pytest backend/tests/test_s7_templates.py -q` | **6/6 PASS** |
| S6/S1 后端核心回归 | `.\.venv\Scripts\python.exe -m pytest backend/tests/test_s6_core.py backend/tests/test_workbench.py -q` | **28/28 PASS** |
| 前端构建与单测（含 `frontend/templates.test.mjs`） | `npm run build && npm test` | **54/54 PASS** |
| 真实 Edge 浏览器宽/窄屏 E2E（含 S1–S7 全链路、S7 模板预览启动与左侧栏 iframe keep-alive 验证） | `npm run preview:test` | **PASS** |
| 桌面端构建与原生 WebView2 冒烟 | `.\scripts\build.ps1 && .\desktop\smoke.ps1` | **PASS** |

---

## 3. 实机快速验收步骤

1. 双击 `FlowPilot.exe`，在左侧栏点击「代码工作台」，确认首屏流畅且无中间蓝线；再切到「新建任务」后切回「代码工作台」，确认瞬间切换无卡顿重载。
2. 进入顶部「模板」，确认展示「自动推荐模板」+ 4 套内置模板卡片。
3. 选中「发布准备检查流」，输入一句目标点击「预览策略与方案」，查看生效策略来源明细、额度未知说明与工具探测摘要；勾选确认后点击「确认并启动工作流」，查看真实事件运行图与生成的发布检查单草案。
4. 展开「项目策略配置」，为当前项目自定义验证命令或开启「要求可核验模型 / 禁止自动升级」，再次预览验证来源显示为「项目覆盖」及硬约束暂停保护。

---

## 4. 降级与回退

- **只读降级开关**：设置环境变量 `FLOWPILOT_TEMPLATES=0` 启动服务，模板与历史运行自动降级为只读查询，禁止新建/修改/启动。
- **数据库备份**：首次升级 S7 前自动生成 `<db_stem>.pre-s7-<UTC时间戳>.sqlite3` 备份，不影响已有 S1–S6 数据与本地 Git 分支。
