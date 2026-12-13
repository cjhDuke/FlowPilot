# FlowPilot

**把一份需求文档变成一条可检查、可复用的评审流程。**

FlowPilot 是一款 Windows 桌面应用。把 TXT 或带文字层的 PDF 放进画布，连接读取、分析、评审和报告节点，就能逐步查看输入、输出和交接结果。用内置规则可以离线跑完需求评审。需要处理自由文本时，也可以选择 DeepSeek。

[下载 Windows x64 便携版](https://github.com/cjhDuke/FlowPilot/releases/latest) · [使用说明](使用说明.txt) · [更新日志](CHANGELOG.md) · [界面设计标准](UI-STANDARD.md)

![FlowPilot 的需求协作评审画布，需求分析之后分为风险评审和验收设计两条支线，核对后生成报告](preview/glisse/controls/graph.png)

## 一分钟跑完第一次评审

1. 从 [Releases](https://github.com/cjhDuke/FlowPilot/releases/latest) 下载文件名以 `windows-x64.zip` 结尾的附件。GitHub 自动生成的 Source code 压缩包只供开发使用。
2. 在 Windows 10 或 11 x64 上完整解压，打开 `FlowPilot` 文件夹，双击 `FlowPilot.exe`。请保留同级的 `app` 文件夹。运行包已包含 Python 和前端资源。
3. 打开「需求协作评审」，点击「使用此流程」创建可编辑副本。保留默认的本地规则，点击「运行」，核对后选择「确认并执行」。这条路径无需密钥。
4. 在「协作」里点击成员查看交付内容。在「结果」里切换执行日志和报告预览，下载 Markdown 报告。

桌面版优先使用 WebView2。缺少该组件时会打开原生工作台，使用列表与 JSON 编辑流程。下文的按钮名称和截图对应 WebView2 界面。

## 用自己的文档

在「新建流程」中打开空白画布，新建项目。点击「工具」上传一份不超过 **2 MiB** 的 UTF-8 TXT 或可提取文字的 PDF。进入「协作」→「配置协作」，选择文件和协作方式，载入后可回到「流程」调整节点。点击「保存」保留当前编排。

本地规则适合每行一条、有编号的需求。可以直接使用[校园器材借用样例](app/examples/样例/需求样例.txt)，也可以从这三行开始。

```text
R1 学生可以按器材类别查询库存。
R2 提交借用申请时必须校验可借数量。
R3 管理员可以按日期导出借用记录。
```

| 视图 | 可以做什么 |
| --- | --- |
| 流程 | 拖放节点、编辑连线、校验依赖、保存流程，导入或导出 JSON |
| 协作 | 逐个查看成员的任务、上游输入、下游交接和实际输出 |
| 结果 | 查看运行快照、耗时、失败步骤和报告，比较不同运行记录 |

| 协作团队 | 报告预览 |
| --- | --- |
| ![团队成员与交付情况](preview/glisse/controls/desk.png) | ![报告和运行记录](preview/glisse/controls/results.png) |

## 本地数据和模型调用

- **本地保存**。桌面版的项目、上传文件和运行记录位于 `%LOCALAPPDATA%\FlowPilot\flowpilot.sqlite3`。升级或迁移前请关闭应用，再备份数据目录。导出的流程 JSON 不包含项目文件和完整运行历史。
- **离线示例**。「需求协作评审」的本地模式和「分支汇合演示」可离线执行。内置历史回放可直接查看。重新执行含模型节点的流程需要网络和自己的密钥。
- **生成草稿**。在「密钥」中设置本次使用的 DeepSeek API Key。提交规划请求会发送任务描述、项目文件名、文件 ID 和工具清单。规划请求不带文件正文。草稿需要手动载入和确认执行。
- **执行模型节点**。模型可能收到原文、节选或上游输出，且可能产生费用。请先核对确认面板中的发送范围。密钥仅供当前页面使用，刷新或关闭后清空。请勿把密钥写入任务、文档或流程参数。

## 开发与测试

仓库包含现行 Python 服务、示例、WebView2 页面、前端定制模块和回归测试。**可以从仓库启动浏览器版**。桌面启动器、嵌入式 Python 和 WebView2 DLL 随 Release 分发。当前桌面启动器和画布核心缺少匹配的完整构建源文件，仓库保留了可运行的编译前端。

在仓库根目录打开 PowerShell，使用 Python 3.12 创建独立环境。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn main:app_factory --factory --app-dir app --host 127.0.0.1 --port 8000
```

访问 [本机工作台](http://127.0.0.1:8000/)。浏览器开发版默认使用 `app/data/flowpilot.sqlite3`，可通过 `FLOWPILOT_DB` 指定其他数据库。服务没有多用户登录机制，请只在本机使用。

前端验收需要 Windows、Microsoft Edge、Node.js 和 npm。在另一个 PowerShell 窗口中执行以下命令。测试使用临时数据库、真实本地流程和模拟的规划响应，无需真实密钥。

```powershell
npm ci
$env:FLOWPILOT_PYTHON = (Resolve-Path .venv/Scripts/python.exe).Path
npm test
```

修改界面前先读 [UI-STANDARD.md](UI-STANDARD.md)。页面入口在 [app/frontend/dist](app/frontend/dist)，更新 Glisse 后用 `npm run vendor:glisse` 重建离线组件。该命令只生成 Glisse 适配文件。

## 发布与目录

| 路径 | 内容 |
| --- | --- |
| [app](app) | FastAPI 服务、SQLite 存储、流程调度、文档与模型工具 |
| [app/examples](app/examples) | 四个示例的回放及公开输入文档 |
| [app/frontend](app/frontend) | 可运行页面、离线组件生成脚本与界面测试 |
| [scripts/package_windows.py](scripts/package_windows.py) | 便携版打包和校验脚本 |
| [docs/releases](docs/releases) | 各版本说明与发布清单 |

维护者可从已验证的桌面发行包补齐根目录的 `FlowPilot.exe`、`app/runtime/` 和 `app/desktop/lib/` 中的 DLL，然后运行 `python scripts/package_windows.py`。输出目录为 `release/`。版本以 [VERSION](VERSION) 为准。第三方组件许可见 [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt) 和发行包内随附文件。
