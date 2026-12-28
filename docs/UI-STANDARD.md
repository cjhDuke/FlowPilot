# FlowPilot 界面与动效标准

当前界面采用 设计参考文件 `DESIGN.md`（本地保留）中的浅蓝天空、细网格、液态玻璃与胶囊控件。工作台延续同一浅色体系，保留简约的三视图结构。实际界面见以下运行截图。

运行截图见 [任务首页](preview/s0/home-wide.png)、[任务详情](preview/s0/detail-wide.png)、[协作工作台](preview/s0/desktop-a.png) 与 [使用指南](preview/guided/guide-home.png)。

## S0 任务预览与协作开发界面规范

[任务首页](preview/s0/home-wide.png)和[任务详情](preview/s0/detail-wide.png)由 `frontend/workbench/app.jsx` 维护。独立页面只创建一个 React 渲染根和一个 Glisse 实例，直接加载原有 sky.js、press.js、motion.css、Glisse 和 Inter。页面之间共用天空画布。

左侧导航直接提供 **Git 树**、**需求看板**、**Agent 规则**、**主 Agent**、**冲突合并**（页面标题为「冲突合并 Agent」）与 **需求分析** 六项，其中 Git 树和需求看板各自独立成页，不再共用页内切换；桌面版「使用指南」常驻侧栏底部，移动顶栏保留六个主导航加「使用指南」共七个页签并支持横向滚动。Git 树用 `SegmentedControl` 在“开发拓扑 / 提交历史”之间切换。保持天空背景、胶囊切换、浅玻璃面板与白底阅读区，不新增第二套视觉语言。信息架构、文案、PR/CI反馈及异步保护严格遵循团队标准。

## 操作顺序

- [工作台上传](preview/guided/rail.png)位于任务输入框旁及工具栏顶部。[读取文档节点](preview/guided/node-upload.png)支持从项目文件选择，也可以直接上传并选用。普通上传不替换已有来源，直接上传只绑定当前读取节点。
- 首页和工作台的临时报错 5 秒后自动收起，重复触发重新计时。聊天中断原因可再次展开，运行详情保留失败记录，待确认的计划不自动关闭。

- [对话历史](preview/guided/history.png)与工作台共用主导航。点击首问可继续对话，关联项目另设打开按钮。输入框下方不常驻重复说明。
- [新建任务](preview/guided/home.png)默认进入对话，可以直接提问或添加文件。“需求评审”和“原文转报告”可离线使用。画布从“编辑工作流”或“高级编辑”进入。
- **协作开发**的需求看板固定四列，列头显示色点、数量与简短说明；卡片展示优先级、标题、说明、标签、负责人和左右移动按钮。拖动只改变列与顺序，不改标题或说明。Git 树顶部保留仓库名、HEAD、上游领先/落后、未提交文件与 worktree 数量；路径框允许打开任意本地仓库或链接 worktree，最近路径、集成分支和关注集合按仓库保存在浏览器本机。开发拓扑按真实父子关系从左到右绘制，主线与开发分支分色。工作树标在检出的提交上。顶栏只保留一个“视图设置”入口，不再并列“显示设置”“关注分支”“全部提交”三套控件；浮层内按“关注分支 / 提交范围 / 拓扑精简”三段组织：关注分支提供“单人开发 / 远端协作 / 全部分支”胶囊预设、本地/远端逐项复选和默认集合动态刷新，关注项始终优先保留，远端标签随关注项展示；提交范围在关注分支的祖先集合内选择“全部提交 / 仅未合并”；拓扑精简提供“隐藏未关注的已合并侧枝”和“折叠连续历史提交”，只影响显示，偏好保存在浏览器本机，“全部分支”模式下保留全部历史侧枝并禁用侧枝精简，“仅未合并”范围已移除已合并侧枝。浮层固定在顶栏入口下方并按视口约束，支持 Esc/点击外部关闭和“恢复默认”，不再与右下角设置面板重叠。同一提交上的多个引用聚合成一个 `main · origin/main · +N` 标签。右下角“分支与工作树”面板可定位分支和共同祖先，并在分支卡片上执行 Merge、Rebase、删除、Checkout、Push、Cherry-pick 和 Revert；提交详情提供“从此提交新建分支”。worktree 面板支持切换、同步、锁定、解锁和删除。冲突面板沿用玻璃弹窗，以 Agent 辅助为主操作区：模型选择直接复用“模型与密钥”，一次按钮完成分析、修改、校验、暂存和继续 Git 操作，展示真实执行阶段、修改摘要与测试状态，不展示内部 JSON；手动三方对比默认折叠，展开后按共同祖先、当前 HEAD 版本、待应用的原始提交和当前工作区四栏展示，文件级采用 HEAD/原始提交、标记解决与继续、中止放在同一弹窗，跳过收进“更多操作”。操作记录与批量操作使用同一套浅玻璃列表、绿色成功、暖色失败/阻塞的状态色，不引入新的视觉体系。提交历史左列是提交图与引用标签，右列固定显示提交详情、文件统计和 diff；窄屏改为上下排列。所有写操作必须经过确认弹窗或明确按钮。
- [连续对话](preview/guided/chat.png)和[窄屏布局](preview/guided/chat-phone.png)在同一页显示问答。回复按实际到达的增量显示，上滚阅读时暂停跟随。澄清、失败说明和[文件计划](preview/guided/chat-plan.png)都在消息内呈现，用户确认后才执行。
- [模型设置](preview/guided/provider.png)提供供应商预设和[自定义接口](preview/guided/provider-custom.png)。获取模型和测试连接分别由用户触发，后者提示可能产生费用。执行计划外发正文前展示模型、服务地址和内容范围。更改基础地址或协议会清空密钥和模型。已保存密钥仅显示占位提示，可替换或清除。
- [预览计划](preview/guided/guide-confirm.png)可以返回修改，执行成功后自动展示[报告及下载](preview/guided/guide-results.png)。没有报告时默认显示步骤日志。首页切换项目时提示处理未保存的画布改动。
- 当前首页已移除固定试跑入口。以下试跑说明仅供历史兼容回归。不得删除用户已创建的副本。
- 本地试跑在[核对计划](preview/onboarding/trial-plan.png)时只读取示例，取消不创建项目。确认后才建立独立副本并运行本地规则。严禁传入密钥或启用外发。重复确认和响应丢失时复用同一运行编号。
- [试跑结果](preview/onboarding/trial-phone.png)直接展示本次报告、来源、时间和下载入口。[运行失败](preview/onboarding/trial-failed.png)时给出原因及后续操作，隐藏报告下载。高级操作保留在工作台。
- 高级编辑默认展示流程。只常驻项目名称、视图切换、保存与运行等常用操作。工具按钮打开项目、文件与工具。点击节点时右栏显示节点参数。详情打开队列与连线编辑。校验、重载、导入导出和专注模式放入更多菜单。
- 协作按成员逐行排列，保留角色、状态和当前工作。点击行查看输入和输出。与流程共享同一份数据。
- 运行前在侧栏核对参数和外部发送范围。正常返回后进入结果，有报告时优先展示报告，否则显示日志。右侧提供历史、节点输出与下载。切回流程保留当前画布。结果对应所选运行，画布已更改时保留差异提示。
- 新功能先判断属于编辑、协作、结果中的哪一项。只在对应视图提供入口，低频操作放在更多菜单，避免把多项详情长期并排。

## 先找到复用位置

桌面启动器通过 `desktop/host.py` 加载 `frontend/dist`。当前桌面版包含协作、进度和历史快照。早期的旧版前端已移除，请直接在 `frontend/dist` 对应模块中增量修改，避免用旧构建覆盖运行包。

| 要做的改动 | 先读的文件和选择器 |
| --- | --- |
| 导航、项目、密钥、文件与草稿 | [shell.js](../frontend/dist/shell.js) 中的 `createShell` 和 `Shell` |
| 首页、导航、弹窗 | [shell.css](../frontend/dist/shell.css) 中的 `.main-nav`、`.mobile-nav`、`.fp-prompt`、`.fp-dialog` |
| 公共控件、天空玻璃勾选框与滚动条 | [controls.css](../frontend/dist/controls.css)（`.fp-choice`、`.fp-options`、统一天空蓝玻璃圆角 checkbox/radio） |
| 需求看板、Git 树 | [shell.js](../frontend/dist/shell.js)、[kanban.js](../frontend/dist/kanban.js)、[git-tree.js](../frontend/dist/git-tree.js) 与 [collaboration.css](../frontend/dist/collaboration.css) |
| 节点、工具、协作、队列、日志 | [paper.css](../frontend/dist/paper.css) 中的 `.flow-node`、`.agent-card`、`.inspector`、`.log-panel` |
| 切换、果冻按压、喇叭形弹窗展开、减少动态效果 | [motion.css](../frontend/dist/motion.css)、[press.js](../frontend/dist/press.js) 与 [sheet-motion.js](../frontend/dist/sheet-motion.js) |

原工作台样式由 shell.css 引入并放在低优先级的 workbench 层。外壳样式依次加载 shell、usage-guide、panorama、panorama-canvas、motion、paper、rail、controls、collaboration、collab-flow、main-agents、main-agent-side-chat、conflict-chat、main-agent-rules（已移除旧 `unify.css` 全局覆写层）；Glisse 自动注入自己的样式。[toolbar.js](../frontend/dist/toolbar.js) 管理三视图、详情和更多操作。[sky.js](../frontend/dist/sky.js) 在外壳首次挂载时绘制一张固定天空，主 Agent、冲突合并、Agent 规则、协作工作台、Git 树、需求看板与需求分析均透出同一天空背景并叠加轻度磨砂玻璃表面。旧的 studio.css 不参与当前加载。新增页面使用 `fp-` 前缀，工作台样式限定在 `.app` 内，协作页样式限定在 `.collab-page`、`.kanban-*` 和 `.git-*`。新增动效集中放在 `motion.css`、`press.js` 与 `sheet-motion.js`。页面宽泛按钮/输入规则必须排除 `:not([class*="lg-"])` 与 `:not([type=checkbox]):not([type=radio])`，避免污染 Glisse 组件轨道、形成双框或拉宽勾选框。

当前运行包只有已编译的桌面 React 入口。在其挂载处通过 `createShell(React, Workspace, samples, request, upload, glass)` 接入外壳。更新运行包时需同时迁移以下接点。

1. 由外壳持有页面状态，将 `navigation.refresh` 与项目操作一起传入。只给 Workspace 设置项目 ID 作为 key。切换页面时保留工作台实例，隐藏层同时使用 inert、aria-hidden、透明度和不可交互样式，防止画布节点穿透。
2. 工作台接收 `initialTask` 和 `initialPlan`。首页生成草稿后进入工作台，用户仍要手动载入、保存和确认执行。项目创建成功后若规划失败，应允许在已创建的项目中重试。
3. 密钥输入只驻留在页面状态。选择保存后由后端通过 Windows DPAPI 加密，重启后通过本地引用恢复。密钥缺失时打开导航的 `.fp-key` 对话框。规划时说明任务、文件名、ID 与工具清单的发送范围。执行时保留原有正文发送提示和确认步骤。

## 液态玻璃组件

沿用 [Glisse 官方技能](https://github.com/0kzh/glisse/blob/main/skills/glisse/SKILL.md) 的组件和交互约定。桌面版离线运行。安装的 glisse 1.0.2 只含发布包，组件参数见 `node_modules/glisse/dist/index.d.ts`。依赖变更时先核对版本和入口，再用 `node frontend/vendor-glisse.cjs` 生成 `frontend/dist/vendor/glisse.js` 和 MIT 许可。保留生成脚本的版本校验，避免手改生成文件；禁止直接修改 `frontend/dist/vendor/glisse.js`。无需运行时 CDN 或额外导入 Glisse 样式。

桌面入口只创建一次 `createGlisse(React, jsxRuntime, ReactDOM)`，把同一实例传给 `createShell`、`createBar`、`createRail` 和 `createControls`。新组件也从该对象取用。不要捆入另一份 React。重新构建桌面入口时还应保留画布工具、节点外壳、协作列表、草稿输入、执行确认、日志切换和历史菜单的接点。

| 用途 | 复用方式 |
| --- | --- |
| 一级导航 | `SidebarProvider` 包含 `Sidebar` 和 `SidebarInset`。窄屏换为 `TabBar`，共用受控的页面值 |
| 视图切换 | 使用 `SegmentedControl` 的 `items`、`value` 和 `onValueChange`。允许按住滑动、点按、方向键选择。每项的 value 为稳定字符串。直接复用 Glisse 原生轨道、滑块与玻璃材质，页面样式只调整宽度、字号等尺寸变量，不覆盖 `--lg-segment-*` 或重绘轨道/滑块 |
| 搜索与输入 | 需求看板、Git 树等搜索框使用 `SearchField`（玻璃输入胶囊/玻璃输入框）；内层原生 `input`、`textarea` 必须保持透明、无边框、无背景和阴影，玻璃底与焦点环只由外层 `.lg-input.lg-glass` 提供 |
| 工具、保存、运行 | `Toolbar` 放置 `ToolbarTitle`、`Button` 和 `Menu`。画布工具用同组数组共享一块玻璃。主操作用 filled，异步操作用 loading，纯图标显式提供 aria-label |
| 项目和密钥 | `Modal` 受控开合，表单通过 `Input` 和底部提交按钮连接。搜索用 `SearchField`，选择框统一用 `Choice`，包括展开态 |
| 画布与输入 | 节点和团队列表各自用一层 `Glass`。保留 React Flow 的拖拽、连线和定位。多行任务输入保留原生 textarea，用同级 `.prompt-surface` 做背景 |
| 内容区 | 报告、长日志、表格和参数使用高对比度浅底。列表内部不逐项包玻璃，避免折射影响连续阅读 |

`sky.js` 在固定的同源 `canvas[data-glisse-backdrop]` 上一次绘制云、曲面和网格，供镜片采样。切换工作台时复用同一块画布。避免重复滤镜、用 overflow 裁掉镜片边缘或给已有玻璃的控件再加 Glass。通过组件的 size、tint、variant 和 `--lg-*` 变量调节。圆角交给玻璃本身。移动导航保留玻璃轨道与白色玻璃选中滑块（`--lg-tab-selection` 为半透明白，选中文字由 `--lg-tab-selected` #2453b8 呈现）；不要隐藏 `.lg-tab-bar-glass` 或 `.lg-tab-lens`，也不要隐藏 `.lg-drawn`。

例如在已有外壳中增加可拖动的子视图时，共享父级状态即可。

```js
h(glass.SegmentedControl, {
  'aria-label': '运行内容',
  items: [{value:'log', label:'执行日志'}, {value:'report', label:'报告预览'}],
  value: view,
  onValueChange: setView,
  size: 'lg'
})
```

## 选择框与信息精简

- 配置页、首页和工作台共用 `Choice`。箭头右侧留 14px。[长模型列表](preview/guided/models.png)中的完整名称可换行，列表最高 260px，超过后在列表内滚动。窗口较小时按可用空间调整高度和展开方向。
- 弹窗内的列表挂在最近的 `dialog` 下，与滚动卡片分开，避免被遮挡或裁切。按 Esc 先收起列表，保留表单。桌面回归开启滚动条显示，检查滚轮、End 和 Enter 选取末项。

- [controls.js](../frontend/dist/controls.js) 导出的工厂返回 `Choice`、`NodeEditor` 和 `Wire`。[controls.css](../frontend/dist/controls.css) 定义它们的尺寸、配色和动效。项目工具栏由 [rail.js](../frontend/dist/rail.js) 和 [rail.css](../frontend/dist/rail.css) 管理。
- `Choice` 接收 `items: [{value,label}]`、`value`、`onValueChange`、`aria-label`、`disabled` 和 `placeholder`。value 沿用业务值，label 使用面向用户的名称。使用 Glisse Button 触发，列表通过 portal 展示在独立的 Glass 上，避开侧栏滚动裁切。Glisse Select 展开时使用系统菜单，项目选择框统一使用 Choice。
- 新页面和独立工作台也必须复用 `frontend/dist/controls.js` 的 `createControls(...).Choice`，并加载配套 `controls.css`。禁止新增原生 `<select>` 或复制 Choice 实现及样式。迁移时保留业务值和切换回调。验收要展开列表检查浮层、选中标记、键盘操作及窄屏显示。[工作台回归测试](../frontend/workbench-s1.test.mjs) 检查原生选择框回退。
- 方向键移动高亮，Home、End 跳转首尾，回车或空格确认。Esc、Tab、点击外部关闭。焦点保留在触发按钮，当前选项有勾选标记。面板翻转和滚动时检查浮层位置。
- 任务输入框聚焦时，焦点高亮沿玻璃容器的圆角显示。全局焦点规则排除内部 textarea，避免出现双框。Tab 移至附件或发送按钮时，由该按钮单独显示焦点。强制颜色模式下保留系统高亮轮廓。
- 首页对话使用向上箭头发送，生成时可停止。Enter 发送，Shift + Enter 换行，输入法选词时忽略回车。离线模式使用“预览计划”文字按钮。高级工作台草稿输入框使用 `DraftButton`。使用 `filled` 蓝底白箭头，底色沿用 `--send`，保留“生成草稿”的悬停说明、无障碍名称、禁用与加载反馈。
- 工具栏展开状态由当前窗口的 Shell 持有。切换项目或示例、添加节点时保留展开状态与滚动位置，用户点「工具」手动收起。结果页和专注模式暂时隐藏工具栏，返回编辑时恢复之前的状态。新窗口默认收起。
- 工作流节点 ID 只用于状态关联、接口与导出。连线使用节点名，仅重名时加序号。卡片只保留名称、状态和有区分意义的参数。耗时放在队列与日志，重复的本地模式、工具说明、示例标记和成功提示不常驻。
- 文件名、当前项目、异常、只读限制、外部调用和费用确认必须保留。不要对所有 small、code 或用户文件正文做批量隐藏。
- 主导航文字 14px，品牌 16px，图标与名称单行排列。工具栏分组标题 14px。移动页签标签不小于 11px，不截断。导航固定名称不截断，超长的用户项目名和文件名可省略并提供完整标题。

## 视觉与布局

| 元素 | 实现 |
| --- | --- |
| 底色 | --paper #f9f8f8，天空参考 #becfea，64px 细网格。天空画布按 1440 × 900 设计，节点与面板使用浅玻璃，报告阅读区保持高对比浅底，分隔线 --line #e0e7f080 |
| 动作与文字 | --action #17181c 用于主要操作，--send #4176e6 用于发送、品牌和选中提示，--navy #152443 用于标题，--muted #546177 用于次要内容。运行状态需配文字或图标 |
| 导航 | 桌面侧栏宽 148px，六项主导航单行排列，底部为账号、使用指南与设置三个文字按钮；1000px 及以下收窄到 140px。740px 及以下切到 76px 顶栏：七个页签（六个主导航 + 使用指南）横向滚动不重叠，标签 `clamp(60px,17vw,80px)` 且字号不小于 11px、不截断；选中态为浅蓝玻璃（`rgba(232,240,253,.65)` + 白色高光内缘）+ 深蓝字 #2453b8；355px 及以下隐藏品牌图标 |
| 工作区 | 宽屏两侧等宽，视图居中。930px 及以下切换器独占第二行，500px 及以下工具和详情收为图标。详情宽 288px，工具栏宽 224px，默认均收起。885px 及以下详情移至画布下方 |
| 排版 | 标题优先 Montserrat，正文优先 DM Sans，缺失时回退到随包 Inter 和系统中文字体。新建标题 27–50px、字重 400，项目标题 17px，操作与正文 13–15px，辅助内容 11–12px |
| 间距与圆角 | 间距优先 4、8、12、16、24、32px。主要按钮与视图切换使用胶囊形，表单与列表项 8–12px、节点 18px、协作列表 24px、任务框 30px 圆角。列表项用细线分隔 |

视图单选组用 aria-checked，侧栏用 aria-current，窄屏标签用 aria-selected。保留键盘焦点提示、Esc 关闭以及按钮禁用反馈。结果和流程共享项目状态，切换时不要重新挂载整个工作台。

## 第二轮统一设计约定（第三轮已恢复液态玻璃）

> 第三轮（见下节）已取代本轮的纯白表面、扁平按钮与 `backdrop-filter:none` 规则；本节的字体、字重、圆角层级、间距、文案、交互与测试选择器约定继续有效。

第二轮以 DeepSeek 式克制界面为目标：减少玻璃叠玻璃、彩色渐变和重阴影，统一页头、面板、按钮、表单与弹窗层级，同时保留既有功能、接口、文案、测试选择器与 aria 属性。全局兜底集中在 `frontend/dist/unify.css`，在 `index.html` 中最后加载（位于 `main-agent-rules.css` 之后），只写低特异性规则，不覆盖 `.collab-page`、`.mar-page`、`.ma-page`、`.pna`、`.fp-guide-page` 等页面自身布局。

- **页头**：每页只保留一个清晰标题，`h1` 使用 Montserrat 400、28px、行高 1.2（移动 24px），可配 13–14px 副标题；右侧最多一个黑色主按钮、一个次级按钮和图标/更多按钮，不再并列一排等权胶囊，不重复品牌、入口、装饰标签或常驻说明。
- **表面令牌**：在 `.fp-shell` 上定义 `--ui-surface: rgba(255,255,255,.88)`、`--ui-border: rgba(23,24,28,.08)`、`--ui-shadow: 0 8px 24px rgba(21,36,67,.06)`、`--ui-radius: 18px`、`--ui-radius-sm: 12px`、`--ui-ink: #1e232c`、`--ui-muted: #546177`、`--ui-soft: #7b879c`、`--ui-danger: #c4453d`，并映射旧 `--line`、`--muted` 等变量。内容面板使用 .88 白面、1px 细边、轻阴影与 18px 圆角；内部卡片和输入框 12px；按钮与标签使用 9999px 胶囊；列表行以细线分隔，不给每行套白卡。
- **颜色与层级**：墨色 #1e232c、次要 #546177、弱化 #7b879c；主按钮用黑色 `--action #17181c`；品牌蓝 #4176e6 只用于品牌、发送、选中、焦点与链接；危险色只用低饱和 #c4453d，实心红仅用于确认弹窗的危险确认按钮。禁止渐变按钮和装饰性彩色徽标，状态可用色点配文字。
- **排版与尺寸**：标题与展示字体 Montserrat 400，正文 DM Sans；`strong/b/th` 与标题字重不超过 500，禁止 600/650/700。正文 14px/1.55，辅助 12px 且最小 11px（不出现 10px），按钮 13px/500。桌面内容内边距 24px，≤1024px 为 16px，≤740px 为 12px；面板间距 16px。按钮高 34–36px，纯图标按钮 34px 方形；390/360px 无横向溢出，操作区可换行或收起。
- **控件与弹窗**：统一设置弹窗（`app-settings.js` + `model-settings.js`）保留 `fp-dialog model-settings unified-settings-dialog` 类，标题「设置」，顶部提供「内置模型与密钥」与「高级设置」两个分类，单一滚动区域和底部粘性操作栏；「高级设置」集中提供全局调度并发、子任务执行并发与单会话未完成子任务上限。表单行标签与字段对齐，模型多选默认收起为单行摘要，点击「管理模型」后再展开列表并随弹窗统一滚动，行内操作按钮 30–32px，页脚按钮 36px。项目设置弹窗与「最近项目」菜单使用白色 18px 圆角，行高 40px，路径操作按钮 30px，Esc 只关闭菜单。确认弹窗由 `confirm-dialog.js` 统一渲染：标题 18px/500，正文 14px/1.6 且使用 `--ui-muted`，取消为次级按钮、确认为黑色主按钮，`danger` 时确认按钮为 #c4453d；保留 `fp-confirm-message`、`fp-confirm-actions`、`fp-btn-danger-fill` 与 `createConfirmDialog`/`createConfirmController` API。所有下拉继续使用 `controls.js` 的 `Choice`，弹窗内选项挂在最近 dialog，选中态浅蓝底 #e8f0fd + 深蓝字 #2453b8 + 勾选图标，列表最高 260px。
- **焦点与滚动条**：全局 `:focus-visible` 使用 2px `rgba(65,118,230,.45)`，继续排除输入框内部 textarea 以免双框；滚动条统一 8px 细条。优先通过提升选择器特异性覆盖 Glisse 注入样式，不新增 `!important`；已确认零引用的旧首页/聊天死样式应清理。

## 第三轮：恢复 Glisse 液态玻璃（覆盖第二轮纯白/扁平规则）

第三轮恢复项目原本的 Glisse 液态玻璃视觉语言：页面、面板、卡片、弹窗、抽屉、菜单、侧栏、移动顶栏、Tab、分段控件、所有按钮、下拉框（Choice 与原生 select）、复选框、单选框、开关、滑块与输入框均使用半透明玻璃 + `backdrop-filter` + 高光内缘 + 柔和阴影，让天空、云层与点格透出；页面减少大片纯白背景，内容面板即使保持高对比阅读底也使用半透明玻璃而不是不透明白块。第二轮的纯白 `.88/.96/.98` 表面、`#f2f4f7` 扁平按钮、`background-image:none`、`backdrop-filter:none` 与隐藏 `.lg-drawn` 的规则全部废弃；保留第二轮的字体（标题 Montserrat 400、正文 DM Sans 14px/1.55、辅助 ≥11px、字重 ≤500）、圆角层级、间距、布局尺寸、功能、可访问性与测试选择器。

### 全局玻璃令牌（`.fp-shell`，`frontend/dist/unify.css`）

- 表面：`--ui-glass-strong: rgba(249,252,255,.72)`（侧栏、弹窗、浮层）、`--ui-glass: rgba(250,252,255,.62)`（卡片/面板）、`--ui-glass-soft: rgba(255,255,255,.44)`（轻玻璃）、`--ui-glass-input: rgba(255,255,255,.58)`（输入与 Choice）、`--ui-glass-rim/hairline/border/hover/selected` 与 `--ui-glass-selected-ink: #2453b8`。
- 模糊与光影：`--ui-blur: blur(24px) saturate(1.6)`、`--ui-blur-sm: blur(14px) saturate(1.5)`、`--ui-blur-xs: blur(10px) saturate(1.4)`、`--ui-glass-shadow: 0 10px 30px rgba(21,36,67,.10), 0 1px 2px rgba(21,36,67,.05)`、`--ui-glass-shadow-lg: 0 24px 60px rgba(21,36,67,.18), 0 2px 6px rgba(21,36,67,.06)`、`--ui-glass-inset: inset 0 1px 0 rgba(255,255,255,.82), inset 0 0 0 .5px rgba(255,255,255,.5)`、`--ui-focus-ring: 0 0 0 3px rgba(65,118,230,.16)`。
- Glisse 映射：`--lg-glass`、`--lg-blur`、`--lg-field-glass`、`--lg-field-shine: .8`、`--lg-rim-shine: .78`、`--lg-saturate`、`--lg-gain`、`--lg-sidebar-glass`、`--lg-selection`、`--lg-highlight`、`--lg-tab-selection: rgba(255,255,255,.72)`、`--lg-tab-selected: #2453b8`、`--lg-on/off/track/rail`、`--lg-destructive`、`--lg-surface`、`--lg-shadow` 等；分段控件沿用 Glisse 原生 `--lg-segment-*`，不在 `unify.css` 或页面样式中重新定义。禁止改写或删除 `--lg-rim`，不要隐藏 `.lg-drawn`，不要把 `.lg-glass` 的 `background-image` 覆盖为 `none`。
- 使用原则：优先复用 Glisse 组件与 `.fp-glass-panel` / `.fp-glass-card` / `.fp-glass-soft` 或上述令牌，保持 `rgba` 透明度，禁止整块 `#fff` / 近白不透明底；页面样式只负责布局、尺寸与位置，不复制或重绘 Glisse 控件的轨道、滑块、输入内层或玻璃材质；不要给已有玻璃的控件再套第二层玻璃，也不要通过 `!important` 写回纯色表面。需要调色时使用 `--ui-btn-*` 或 `--ui-glass-*` 变量。

### 按钮、弹窗与公共控件

- **所有按钮**：`.fp-shell .lg-button.lg-glass`（除 `.fp-choice` 专用触发器）统一为白色半透明玻璃胶囊（`rgba(255,255,255,.56)` + 14px blur + 高光内缘 + 轻投影）；尺寸保持 34px 默认、30px 紧凑、38px 大号、图标按钮 34/30px 方形、9999px 圆角。`data-variant="filled"` 为深色玻璃（`color-mix(..., 88%, transparent)` + 顶部高光）；`.fp-btn-danger` / `.fp-btn-danger-fill` 为红色玻璃（约 `rgba(196,69,61,.86/.88)`，白字）；悬停/按压只改变透明度与高光，不回到纯色。页面需要自定义按钮底色时使用 `--ui-btn-bg` / `--ui-btn-bg-hover` / `--ui-btn-bg-active` / `--ui-btn-blur` / `--ui-btn-shadow`，不要写扁平纯色。
- **弹窗**：`.fp-dialog .lg-modal-card.lg-dialog-card.lg-glass` 为约 `rgba(250,252,255,.74)` + `blur(28px) saturate(1.6)` + 白色高光内缘 + `0 24px 60px rgba(21,36,67,.18)`，保留 Glisse 折射边；标题栏与底栏为更轻的 `rgba(255,255,255,.32/.28)` 玻璃条并带 blur 与白色分隔内缘；关闭按钮玻璃圆形。弹窗内按钮、输入框、textarea、Choice、状态/错误提示、模型多选区域、粘性底栏、最近项目菜单与初始化确认面板全部为玻璃材质。覆盖 `collaboration.css` 中第二轮遗留的 `!important` 纯白弹窗/输入/Choice/危险按钮时，在 `unify.css` 用更高特异性并保留 `!important`，同时恢复 `background-image: var(--lg-rim, none)` 与 `.lg-drawn`、`.lg-sheet-close>.lg-drawn`。弹窗打开后自动聚焦的 `.lg-modal-body`（`tabindex=-1`）不得显示浏览器默认黑色焦点框，统一 `.lg-modal-body:focus,.lg-modal-body:focus-visible{outline:0}`。
- **Choice 与下拉**：`controls.css` 中触发器为 38px / 12px 圆角的半透明白玻璃（`rgba(255,255,255,.58)` + 14px blur + 高光内缘），展开/聚焦为品牌蓝描边 + 3px 焦点环；`.fp-options` 浮层为 `rgba(249,252,255,.74)` + 24px blur + 高光内缘 + 18px 阴影，`16px` 内边距 6px；选项圆角 8px、14px/400，悬停白色玻璃，选中/键盘高亮为 `rgba(232,240,253,.72)` + `#2453b8` 文字 + 勾选图标（字重保持 400，不用 500）。统一复用 `frontend/dist/controls.js` 的 `Choice`，禁止新增原生 `<select>` 或复制样式。
- **搜索框与 Glisse 输入框**：需求看板与 Git 树搜索复用 Glisse `SearchField`：需求看板 `kanban-search` 为 38px 半透明玻璃胶囊（999px 圆角），Git 树 `git-filter` 为 36px / 12px 圆角玻璃输入；外层使用 `rgba(255,255,255,.58)` + `blur(14px) saturate(1.5)` + 高光内缘，聚焦为品牌蓝描边与 3px 焦点环。内层原生 `input`、`textarea` 必须透明、无边框、无背景和阴影（`unify.css` 的 `.fp-shell .lg-input input/textarea` 统一处理并排除焦点双框），不要给内层再加白底或描边。
- **分段控件**：主 Agent、Agent 规则、需求分析、Git 树、GitHub PR、工作台等页面的切换直接复用 Glisse 原生 `SegmentedControl`，保留其液态玻璃轨道、滑块和键盘/拖动交互；页面 class 只允许调整宽度、字号与 `--lg-control-*` 尺寸变量，不再自定义覆盖轨道、滑块或 `--lg-segment-*` 变量。
- **全局原生控件**：原生 checkbox/radio 为玻璃井（半透明白 + 8px blur + 内高光），选中为品牌蓝玻璃 + 白色勾/圆点；原生 range 为玻璃轨道 + 蓝色进度 + 玻璃滑块；Glisse `.lg-checkbox/.lg-radio/.lg-switch/.lg-slider` 与页面 `role="switch"`（如 `.mar-enable i` / `.mar-module-toggle`）同样补齐玻璃轨道、填充与滑块。原生 input/textarea/select 在无其他皮肤时使用 `--ui-glass-input` 玻璃兜底。
- **侧栏与移动导航**：`.main-nav` 面板为 `rgba(249,252,255,.72)` + 24px blur + 白色高光内缘 + 0 14px 36px 阴影。左侧所有导航按钮（品牌、项目、六项主导航、账号、「使用指南」与设置）统一为透明液态玻璃：未选中态使用 `--fp-nav-glass: rgba(255,255,255,.10)` + 12px blur + 顶部高光与细描边，悬停/按压分别提升到 `rgba(255,255,255,.16/.20)`，不再铺成白色不透明卡片；选中行与激活的「使用指南」为浅蓝玻璃 `rgba(232,240,253,.65)` + 白色内缘 + 左侧 3px #2453b8 指示条 + #2453b8 文字图标。项目按钮显示「项目」标签与截断的项目名，账号按钮显示在线/异常状态色点与截断的账号文本。移动顶栏为 `rgba(249,252,255,.7)` + 24px blur 玻璃条；页签轨道 `.lg-tab-bar-glass` 与选中白色玻璃滑块 `.lg-tab-lens` 必须显示，选中文字 #2453b8，不再用扁平 `#e8f0fd` 药丸替代。移动端七个页签（六个主导航 + 使用指南）在 `.mobile-pages` 内横向滚动：左右 12px 内边距与 `scroll-padding-inline`、两端 16px 渐隐遮罩、`scroll-snap-type:x mandatory` 且 `.lg-tab{scroll-snap-align:center}`，页签宽度 `clamp(60px,17vw,80px)`；停止滚动时只露出相邻页签的玻璃边缘，不把标签裁成单字碎片。`.mobile-pages .lg-tab-bar` 使用 `touch-action:pan-x pan-y`，触屏横向滑动交给滚动条而不是 Glisse 镜片拖拽。
- **点格画布**：协作工作台（`collab-flow`）与工作流工作台（`flow-workbench`）画布使用与需求分析（`panorama`）一致的液态玻璃点格底：内嵌 10px（窄屏 8px）圆角容器，`rgba(250,252,255,.5)` 至 `rgba(250,252,255,.58)` 浅玻璃底 + 22px 点格 + `blur(22px) saturate(1.5)` + 高光内缘，隐藏 React Flow 自带的背景层。窄屏采用紧凑单列布局：协作工作台在 740px 及以下将总览/聚焦/展开图改为单列并按接近 1:1 的可读比例定位；工作流工作台在 1024px 及以下使用纵向单列布局（分配 → 执行 → 验收）与上下连线手柄。
- **对齐、溢出与换行**：新增/修复玻璃样式时同时检查按钮图标与文字不溢出、按钮组基线对齐、窄屏操作区可换行或收起、标题/标签单行省略而非过度换行、相邻元素不重叠；导航固定名称、按钮文字与 Choice 触发器使用单行省略或 `white-space:nowrap`，长路径/长选项通过 `overflow-wrap:anywhere` 换行，项目名与账号名在侧栏内截断。不得改变既有 1440/390/360px 响应式断点与布局尺寸。验收用 Playwright（Edge headless）在 1440 与 390px 检查主界面、设置/项目/确认弹窗、Choice 展开、侧栏与移动导航的计算样式、截图、零 console error 与无横向溢出；并运行 `frontend/navigation-settings.test.mjs`、`project-settings.test.mjs`、`git-tree-sync.test.mjs`、`model-profiles.test.mjs` 等既有回归。



## 弹性动效

按下时短促压缩，释放时回弹，末段快速稳定。只让用户正在操作的对象产生明显形变。阅读区域的尺寸变化使用平稳曲线，避免文字反复重排。

| 场景 | 复用方式 | 时间与幅度 |
| --- | --- | --- |
| 玻璃控件 | 由 Glisse 接管镜片拖动与菜单变形，press.js 通过 `transform` 通道叠加果冻 Q 弹按压/回弹 | 不叠加 `scale` 或 `fp-press`，不破坏 `.lg-drawn` / `--lg-rim` |
| 其他按钮 | 原生 button、.file-action 和 .report-link 自动接入 press.js（`scale` 通道） | 按下 85ms，宽高压至 91% × 84%。松开后用 460ms 依次回到高度 110.5%、96%、101.6%、100% |
| 整行操作 | 长行选择器见 press.js 的 longRow | 宽高压至 98.6% × 94%，回弹峰值高度 102.4%，390ms 回稳 |
| 页面、画布和协作清单 | fp-fade | 180ms 淡入。整页不缩放、不位移，局部元素单独弹出 |
| 首页、报告和日志 | fp-enter | 由下方 22px、97.5% 进入。首页标题、输入框和示例间隔 35ms |
| 协作行与项目行 | fp-row-in | 由下方 13px 弹入，相邻间隔 28ms，延迟最多 140ms，不随列表无限增长 |
| 弹窗、浮层与抽屉 | `sheet-motion.js`（`wrapAnimatedModal`、`useAnimatedPresence`、`animateClothOpen` / `animateClothClose`） | 自动追踪触发源并播放类 macOS 原地布料展开/收回，支持 `cloth` / `popover` / `drawer-right` 三种模式；在 `prefers-reduced-motion: reduce` 下降级，关闭期间保留上次快照且禁用指针交互 |
| 左侧工具与右侧详情 | fp-left、fp-slide | 500ms，从对应边缘偏移 32px 进入 |
| 侧栏与图标 | Sidebar 自带选中效果，局部图标复用 fp-icon | 490ms，轻微转动、伸展、回稳 |
| 遮罩、退出、布局 | fp-fade 或 --settle | 工作区淡入 180ms，分栏变化 320ms |

共享曲线 --spring 在 32% 时间点首次越过终点，超调量为移动距离的 15.5%，再轻微回摆两次。旧浏览器回退到 cubic-bezier。改变弹性幅度时先调位移距离。非 Glisse 按钮的 scale 由 press.js 单独管理，悬停使用 translate。短按和键盘激活都要走完整释放曲线，连续点击要取消上一次动画，不得排队或延迟业务动作。拖动、失焦或指针取消时解除压缩。

新增一个右侧详情时，沿用以下写法。

```css
.app .result-detail {
  color: var(--text);
  background: white;
  border-top: 1px solid var(--line);
  padding: 16px;
  animation: fp-slide var(--panel) var(--spring);
}
```

在详情第一次挂载或切换对象时触发。避免用每次输入或轮询结果作为组件 key。图节点动效加在内部 `.flow-node`，不要覆盖 React Flow 外层的定位 transform。系统设置减少动态效果时，遵循 motion.css 中的统一禁用规则，新效果也应立即到达最终状态。

## 验收

按 [README 的开发步骤](../README.md#开发与验证) 安装依赖后，在根目录执行 `npm test`。验收使用 Windows、Edge、临时数据库和模拟规划响应。Python 可通过 `FLOWPILOT_PYTHON` 指定。设置 `FLOWPILOT_SHOTS` 为已存在的目录即可留图，提交截图前检查是否包含用户数据。

回归测试从新建页点击侧栏工作台，连续采样 620ms。协作列表和流程节点的横纵坐标、宽高各自波动须小于 0.5 CSS 像素。整页过渡不可影响 React Flow 测量。

按住 Glisse 按钮时检查没有叠加 fp-press。拖动视图镜片并用方向键切回。成员行用 Enter 激活后，在释放进度 8%、31%、54%、100% 处读取实际缩放。系统开启减少动态效果时，CSS 和脚本动画均应停止。

每次新增效果都要检查以下情况。

- 1440、1280、1024、932、820、390、360px 宽度下视图切换器和工作台顶栏中心偏差小于 1px，页面无横向溢出，节点完整落入画布。
- 首页、项目列表、工作台往返后，当前项目未保存的节点仍在，背景层无节点穿透。
- 连续切换、键盘操作、禁用态、长名称和减少动态效果均可使用。手动检查弹性是否影响阅读或拖动。
- 从更多菜单导出示例 JSON，检查节点和连线。复制示例后缩放、适应画布、拖动节点，确认玻璃没有拦截指针。取消一次运行，再确认执行并查看报告和日志。
- 上传文件与载入草稿均能完成。更新样式后检查默认、悬停、失败、空状态和加载中的文字对比度。

### 后台任务与重试

从对话确认运行后，切换页面仍能查看状态。完成时保留用户所在页面。运行失败原因与操作入口随记录保留，临时提示仍自动收起。工作台结果页在日志上方展示失败节点及重试按钮。重试前说明会从头执行，并在涉及外发时列出服务地址、模型和费用提示。

[查看失败记录与重新执行入口](preview/guided/retry.png)
