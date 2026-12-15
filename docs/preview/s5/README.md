# S5 验收说明（跨 Agent 独立审查与可追踪交接）

2026-12-15 · Windows · 待用户实机验收

## 1. 在桌面版试用

1. 在仓库根目录双击 `FlowPilot.exe`，从左侧进入「代码工作台」。
2. 绑定本地 Git 仓库，发起一次「隔离修改」任务（如使用本机 Codex），等待产出候选版本（`已产出待审`）。
3. 在变更审阅页下方展开 **「独立审查与交接」** 区域：
   - 系统自动探测可用的独立审查器：
     - **阿里云模型（跨工具只读审查）**：复用本地已绑定密钥的 `aliyun` 配置，纯文本只读审查结构化 Diff 交接包，返回真实模型名与 Token 用量。
     - **Claude Code CLI（跨工具只读审查）**：基于独立只读 Git worktree 与 `--restricted --tools Read,Grep,Glob --strict-mcp-config --permission-prompts none --no-session-persistence --safe-mode` 强制只读执行。
     - **Codex 独立会话（同工具对照）**：一次性只读工作树，界面明确标注“同工具对照，不替代跨工具验收”。
   - 点击 **「预览交接包」**，核对发送去向、只读权限边界、绑定快照摘要、独立开发者说明（后置核对项）与完整 Diff，勾选外发授权后点击 **「确认发起独立审查」**。
   - 审查完成后，可查看结构化结论、疑似漏测需求与逐条审查意见（严重级别、文件行号、依据、影响、建议）。
   - 对每条意见可执行 **「采纳」**、**「拒绝（必填理由）」** 或 **「待确认（必填理由）」**，保留分歧依据；点击 **「汇总已采纳意见并退回修正」**（支持保持原执行器或切换至新执行器/新会话），退回生成新尝试并自动重入 S3 检查；旧审查意见保留可查，并自动标注 **「已过期 · 适用于旧快照」**。
   - 若审查结果已返回但转交失败，界面展示 **「仅重试转交（不重跑审查）」** 按钮，避免重复消耗模型调用。

## 2. 新增接口、数据迁移与开关

- **数据库迁移**：首次升级检测到 `wb_change` 且尚无 `wb_peer_review` 时，自动调用 SQLite `backup()` API 在原库旁生成 `<库名>.pre-s5-*.sqlite3` 备份并校验非空，随后新增 `wb_peer_review`、`wb_review_finding`、`wb_handoff_event` 三张表。服务重启时自动将未完成审查标记为 `interrupted` / `unknown`，绝不自动重跑。
- **新增路由**（统一挂载 `/api/workbench`，沿用同源 + `X-Workbench-Token` 鉴权）：
  - `GET /api/workbench/tools/reviewers`
  - `GET /api/workbench/changes/{id}/peer-reviews`
  - `POST /api/workbench/changes/{id}/peer-reviews/preview`
  - `POST /api/workbench/changes/{id}/peer-reviews/{review_id}/start`
  - `POST /api/workbench/changes/{id}/peer-reviews/{review_id}/redeliver`
  - `POST /api/workbench/changes/{id}/peer-reviews/{review_id}/findings/{finding_id}`
  - `POST /api/workbench/changes/{id}/peer-reviews/{review_id}/handoff-revise`
- **顺带修复**：细化 `backend/aliyun_adapter.py` 异常分类（超时 / HTTP 状态码 / 网络 / JSON 解析）并兼容 Markdown JSON 代码块围栏，同时保持零重试、零重定向、无工具调用与密钥零泄露。

## 3. 自动化与真实双工具验证证据

### 3.1 自动化回归与故障演练
- **后端 S1–S5 核心回归**（`pytest`）：**56/56 passed**（含 `test_s5_peer_review.py` 5 项全链路用例：升级前 `.pre-s5-*.sqlite3` 备份、漏测需求检出与逐条采纳/拒绝理由校验、退回修正后旧意见自动标记 `stale=True` 且原仓库零写入、模拟转交失败后 `/redeliver` 仅重试转交且外部执行器调用次数保持为 1、审查工具失效不伪造通过并完整保留候选变更与 S3 证据、以及 `FLOWPILOT_PEER_REVIEW=0` 只读降级；同时覆盖 S4 队列/取消/恢复 11 项、阿里云适配器 14 项、S3 清单/快照及 Codex 端到端回归）。
- **前端单元测试**（`npm test`）：**50/50 passed**（含新增 `frontend/peer-review.test.mjs`，零原生 `<select>`）。
- **Edge 宽/窄屏端到端回归**（`npm run preview:test`）：**PASS**（S1/S2/S3 完整闭环与 390px 窄屏零回归）。
- **桌面成品构建与冒烟**（`.\scripts\build.ps1` & `.\desktop\smoke.ps1`）：**PASS**（`FlowPilot.exe` 原生 WebView2 UI、本地 API、单实例与优雅退出均通过）。

### 3.2 真实双工具实测对照（Codex 开发 + 阿里云独立审查）
- **工具探测**：宿主机 `aliyun`（`deepseek-v4.1-flash-1214`，已绑定密钥）、`claude`（`2.1.347 (Claude Code)`，已登录）、`codex_independent`（`codex-cli 0.177.4`，已登录 ChatGPT）三路全部探测就绪。
- **真实双工具演练**（临时 Node `.mjs` 仓库，原仓库零改动）：
  - **开发阶段（Codex CLI）**：耗时 **57.91s**，在独立工作树修改 `discount.mjs` 与 `discount.test.mjs` 并产出候选 `6fb638c5ef31`（用量未知）。
  - **独立审查阶段（Aliyun `deepseek-v4.1-flash-1214`，`cross_tool=True`）**：耗时 **12.81s**，真实用量 **2961 tokens**（prompt 1747 / completion 1214），返回结论 `request_changes` 与 **3 条有代码位置依据的结构化意见**：
    1. `[blocker] discount.test.mjs:14`：指出舍入测试未覆盖浮点精度边界（如 `1.005` / `2.675`）——**负责人采纳**。
    2. `[minor] discount.test.mjs:38`：建议补充 `-Infinity`/布尔/数组测试——**负责人拒绝并保留理由**（次要范围暂不调整）。
    3. `[minor] discount.mjs:14`：指出 `-0` 行为未在自述中明确说明。
  - **结构化退回交接**：通过 `handoff-revise` 自动拼装来源审查编号、快照摘要、已采纳意见及保留的分歧理由，成功交回 Codex 发起第 2 次尝试（`attempt=2`）。
- **收益与代价对比（对照单 Agent 检查）**：
  - **新增有效发现**：相比单 Agent 自测通过，独立跨工具审查额外发现 1 项真实浮点舍入边界缺口与 2 项边界/说明提示。
  - **额外代价**：审查增加约 **12.8s** 与 **2961 tokens**（阿里云按量计费）；完整返工轮次会额外增加一次开发 Agent 执行耗时。因此默认维持 **按需开启**，不强制阻塞简单 S3 任务。

## 4. 回退方法

- 设置环境变量 `FLOWPILOT_PEER_REVIEW=0` 重启即可停用独立审查新发起入口，保留已有历史只读查看，不影响 S1–S4 功能。
- 如需回退数据库，先退出所有 `FlowPilot` 实例，另存当前库后用 `.pre-s5-*.sqlite3` 备份恢复。
