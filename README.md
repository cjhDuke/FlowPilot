# FlowPilot

**把一份需求文档变成一条可检查、可复用的评审流程。**

FlowPilot 是 Windows 工作流桌面应用，也可以从源码启动一个小组共享服务。小组成员通过浏览器登录同一工作区，共享项目、文件、工作流和运行历史。共享服务直接使用 Python 运行。

[小组协作启动说明](#在局域网和同学协作) · [桌面版下载](https://github.com/cjhDuke/FlowPilot/releases/tag/v1.0.0) · [更新日志](CHANGELOG.md) · [界面设计标准](UI-STANDARD.md)

## 在局域网和同学协作

找一台可以一直运行的 Windows 或 Linux 电脑作为小组主机。其他成员用浏览器访问主机地址。

### Windows 主机

1. 安装 Python 3.10 或更新版本，在 GitHub 页面选择 **Code → Download ZIP** 解压，或运行 `git clone https://github.com/cjhDuke/FlowPilot.git`。
2. 在 PowerShell 中进入项目目录，创建环境并安装依赖：

   ```powershell
   py -3 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   Copy-Item .env.example .env
   ```

3. 打开 `.env`，用两次下面的命令生成不同的随机值，分别填入邀请码和会话密钥。邀请码发给需要加入的小组成员。

   ```powershell
   .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

   `FLOWPILOT_INVITE_CODE` 至少 16 个字符，`FLOWPILOT_SESSION_SECRET` 至少 32 个字符。不要把 `.env` 提交到 GitHub。

4. 启动共享服务：

   ```powershell
   .\.venv\Scripts\python.exe .\scripts\run_shared.py
   ```

5. 主机本机打开 `http://localhost:8000`。同一局域网的同学打开 `http://主机的局域网IP:8000`，用邀请码注册自己的账号。若 Windows 防火墙询问网络访问权限，只允许专用网络。

首次启动后数据库默认创建在 `app/data/flowpilot.sqlite3`。备份前先停止服务，再复制该文件。

### Linux 主机

安装 Python 3.10 或更新版本，在仓库根目录创建虚拟环境、安装依赖，并设置环境变量：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
```

在 `.env` 中填好两条随机值后启动：

```sh
.venv/bin/python scripts/run_shared.py
```

## 协作范围

- 登录成员共用一个工作区，可以读取、编辑和删除其中的所有项目、文件、流程和运行记录。当前没有项目级私密权限或成员管理功能，只邀请可信任的同学。
- 工作流保存带有版本校验；多人同时编辑时，旧版本保存会被拒绝并提示重新加载，减少覆盖他人修改的情况。
- 浏览器每 5 秒检查远端更新，不会自动覆盖当前编辑内容。
- 邀请码可供多位成员注册。更换邀请码不会注销现有账号。
- 每位成员自行输入 DeepSeek API Key；发送内容以界面确认信息为准，模型服务可能产生费用。
- 此版本提供源码，不托管在线服务器。局域网 HTTP 仅用于可信网络。若要从公网访问，请在应用前配置 HTTPS 反向代理；不要直接向互联网开放 HTTP 端口。

## 个人使用与本地评审

个人 Windows 版仍可从 [v1.0.0 Releases](https://github.com/cjhDuke/FlowPilot/releases/tag/v1.0.0) 下载。把 `FlowPilot-v1.0.0-windows-x64.zip` 解压后运行 `FlowPilot.exe`。

桌面版可离线执行「需求协作评审」示例。用自己的文档时，在工具栏上传 UTF-8 TXT 或带文字层的 PDF，再将读取节点连接到分析、评审和报告节点。DeepSeek 节点需要网络和你自己的密钥。

## 项目结构

| 路径 | 内容 |
| --- | --- |
| `app/main.py`、`app/collaboration.py` | FastAPI、SQLite 工作流接口、小组账号与共享会话 |
| `app/agents.py`、`app/engine.py` | 评审角色、流程校验与执行逻辑 |
| `app/frontend/dist/` | 随应用运行的网页界面、可读交互模块及样式 |
| `app/frontend/source/` | 从本机 Git 分支恢复的 React/Vite 早期前端源码 |
| `app/desktop/windows/` | Windows WebView2 桌面启动器源码 |
| `scripts/run_shared.py` | 跨平台协作服务启动脚本，读取 `.env` 并检查必需密钥 |
| `scripts/package_windows.py` | Windows 便携包构建与完整性检查 |
| `tests/` | 协作 API 回归测试 |

## 源码说明

仓库包含后端、协作账号、Windows 启动器、当前网页运行文件、界面交互模块和历史前端源码。检查桌面工程后找回的 React/Vite 源码早于当前界面，无法重建当前主画布。主画布最新 TSX 源文件未能从桌面工程恢复；当前运行 bundle 已包含在 `app/frontend/dist/assets/`。其他现行 shell、侧栏、工具栏、动效与液态玻璃模块保留为可读 JS/CSS。

前端页面调整前阅读 [UI-STANDARD.md](UI-STANDARD.md)。

## 开发与验证

```powershell
npm ci
npm test
```

协作 API 测试：

```powershell
.\app\runtime\python.exe -m unittest discover -s tests -v
```

从源码运行单机浏览器版时，可不设置协作密钥：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn main:app_factory --factory --app-dir app --host 127.0.0.1 --port 8000
```

本地模式不会要求账号登录。通过 `scripts/run_shared.py` 加载协作密钥并启动后，所有数据接口会要求成员登录。

第三方组件许可见 [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt)。版本号以 [VERSION](VERSION) 为准，发行记录见 [CHANGELOG.md](CHANGELOG.md)。

