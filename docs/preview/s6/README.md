# S6 交付与验收说明：同一需求并行开发、集成与有限返工

> 交付日期：2026-12-15 · 状态：**已交付，待用户实机验收**

## 1. 交付能力总览

- **方案拆分与人工调整（`backend/parallel_planner.py`）**：
  - 支持基于需求生成结构化并行拆分方案（工作流、共享接口约定 `interface_contract`、文件范围 `scope_files`、依赖图 `depends_on`、并行/串行模式 `mode` 与不可并行说明 `serial_notes`），支持 `offline` / `codex` / `aliyun` 规划器；
  - 静态 DAG 环检测、并行文件范围重叠预警；简单任务提示可一键转入单人 S2 修改路径；
  - 用户可在前端编辑需求/接口/范围、合并或移除工作流、切换并行/串行；**中途改需求或扩大范围自动撤销旧批准（`approval_revoked`），保留已完成分支的候选提交**。
- **多 Agent 独立工作区并行开发（`backend/parallel_git.py` + `backend/parallel.py`）**：
  - 每个工作流在相互独立的 Git worktree 中从同一冻结 `base_commit` 检出并执行，支持 `codex`、`claude`、`aliyun` 与 `offline` 执行器；
  - 接入 S4 `WorkbenchScheduler`（`kind="workstream"`, `exclusive_write=False`）按依赖拓扑与 `max_parallel` 并发调度，同时保持 S2 普通单写任务的仓库级串行互斥锁不变；
  - 提交前强制范围越界校验（修改 `scope_files` 外文件时拒绝提交）；消除并行 worktree 对共享 `.git/config` 的写锁竞争。
- **独立集成区与 S3/S5 无缝桥接**：
  - 在独立集成 worktree 中按拓扑顺序三路合入选定分支，**任何文件冲突立即中止、清理集成区并返回逐文件与来源工作流归因（绝不静默覆盖）**；
  - 无冲突集成后将组合树收口为以 `base_commit` 为唯一父提交的候选提交并桥接为标准 `wb_change`（`status="produced"`, `source="parallel_integration"`），直接复用 S2 多文件 Diff、S3 独立基准/候选检查清单、S5 独立只读审查。
- **有限返工与停机保护**：
  - 支持基于 S3 测试失败、S5 审查意见或集成冲突发起定向返工（可指定归因工作流或标为 `pending_diagnosis`），自动附带失败/审查依据与重验条件；
  - 强制执行返工轮次上限（`max_rework_rounds`）、总时长上限（`max_duration_sec`）及连续无进展检测，触及阈值自动停机为 `paused_limit` 请求人工决策。
- **部分接受、全部放弃与本地恢复**：
  - 排除分支时自动检测并提示下游依赖（支持级联排除）；支持仅接受独立且已通过集成验证的子集（`mode="partial"`）或交付全部（`mode="all"`）；
  - 复用 S2 带旧值条件引用更新交付本地目标分支，接受前绝不改写原工作目录，接受后返回 `recovery_hint`（如 `git branch -D <target>`）；放弃时安全清理全部受管 worktree。
- **前端工作台（`frontend/workbench/parallel.jsx`）**：
  - 代码工作台顶层新增「并行开发」入口，遵循 Glisse 玻璃面板风格与 `controls.js` `Choice` 组件（零原生 `<select>`），支持桌面宽屏与 `390px` 窄屏。

## 2. 自动化测试与双仓库真实演练证据

| 验证项 | 命令 / 场景 | 结果 |
|---|---|---|
| S6 后端核心与端到端测试 | `pytest backend/tests/test_s6_core.py backend/tests/test_s6_parallel.py` | **8/8 PASS**（含完整闭环、冲突归因、单分支失败与部分接受、中途改需求撤销批准、返工上限停机、`FLOWPILOT_PARALLEL=0` 与 `.pre-s6-*.sqlite3` 备份） |
| S4–S6 联合回归 | `pytest test_s6_* test_s5_* test_s4_*` | **24/24 PASS**（零回归） |
| 前端构建与单元测试 | `npm run build` & `npm test`（含 `frontend/parallel.test.mjs`） | **52/52 PASS**（零原生 `<select>`） |
| Edge 宽/窄屏 E2E 回归 | `npm run preview:test` | **PASS** |
| 桌面构建与原生 WebView2 冒烟 | `.\scripts\build.ps1` & `.\desktop\smoke.ps1` | **PASS**（已重建 `FlowPilot.exe`） |
| **真实演练 1（FlowPilot 克隆库跨模块功能）** | 双独立本机 `codex` 同时在独立 worktree 修改 `backend/scheduler.py`（`d7b145e5`）与 `frontend/workbench/overview.jsx`（`52a228e6`），并行耗时 `255.7s` → 独立集成 → S3 校验 `passed` → 交付本地分支 `feat/s6-overview-filter`（`b8ad36a3`） | **PASS**（原工作目录未跟踪文件 `untracked_keep.txt` 完好无损） |
| **真实演练 2（第二结构不同纯 Python 库 `src/pricing/` + `tests/`）** | 双独立本机 `codex` 并行修改 `src/pricing/core.py`（`4318b6a3`）与 `src/pricing/fmt.py`（`f4897c50`），并行耗时 `24.61s` → 独立集成 → S3 `python -B` 集成测试 `passed` → 交付 `feat/s6-second-repo`（`e999153a`） | **PASS**（验证无 FlowPilot 目录或测试命令硬编码假设） |

### 第二仓库迁移需手工配置的环节记录
1. 绑定新仓库本地路径（代码工作台 → 添加项目）；
2. 在该仓库的「项目检查清单」中配置本仓库专属验收命令（例如 Python 仓库建议加 `-B` 参数避免 `__pycache__` 污染严格工作区校验）；
3. 无任何代码级目录名（`backend/`、`frontend/`）或测试框架硬编码依赖。

## 3. 实机验收操作步骤

1. 双击项目根目录 `FlowPilot.exe`，进入左侧导航 **「代码工作台」** → 顶部切换至 **「并行开发」**；
2. 点击 **「＋ 新建并行需求」**，填写目标与验收要求，生成拆分方案并可调整子任务范围、模式（并行/串行）与执行器；
3. 勾选确认并 **「批准方案」** → **「启动并行执行」**，观察多个独立工作流并行运行；
4. 完成后点击 **「汇总到独立集成区」**，查看组合结果并点击跳转至集成变更的 S3 独立验收与 S5 独立审查页；
5. 若遇失败或意见，在并行页填写原因发起 **「定向返工」**；复验通过后二次确认 **「确认交付本地分支」**（支持全部或部分接受），核对返回的目标分支名与恢复命令。

## 4. 升级备份与回退办法

- 首次启用 S6 时自动在数据库同目录生成 `<stem>.pre-s6-<timestamp>.sqlite3` 备份；
- 需紧急停用时可设置环境变量 `FLOWPILOT_PARALLEL=0` 启动，将禁止新建与执行并行方案，同时保留所有历史方案只读查询与清理能力；
- 恢复数据库不会撤销已交付的本地 Git 分支，可使用交付记录中的 `recovery_hint`（`git branch -D <target>` 或 `git branch -f <target> <before_ref>`）在本地恢复。
