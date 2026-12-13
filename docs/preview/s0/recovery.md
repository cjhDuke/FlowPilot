# S0 C：SQLite 恢复演练

## CLI 与安全边界

`scripts/recovery.py` 提供 `backup`、`verify`、`restore`。备份使用 SQLite 在线 backup API；源库只读打开并设置 `query_only`。使用前校验 SQLite 完整性、FlowPilot 必要表和外键。备份及恢复先在目标目录内生成临时库，显式关闭连接并复验；再用同目录硬链接原子发布。硬链接创建具备独占语义，已存在或并发出现的目标都会拒绝覆盖。失败时清理临时文件，目标不会暴露半成品。SQLite 与文件系统错误均输出简洁错误且无 traceback。终端显示文件路径、完整性、SHA-256 和逐表数量，不输出记录正文。

```powershell
.venv\Scripts\python.exe scripts\recovery.py backup C:\path\source.sqlite3 C:\path\snapshot.sqlite3
.venv\Scripts\python.exe scripts\recovery.py verify C:\path\snapshot.sqlite3
.venv\Scripts\python.exe scripts\recovery.py restore C:\path\snapshot.sqlite3 C:\path\restored.sqlite3
$env:FLOWPILOT_DB = 'C:\path\restored.sqlite3'
.venv\Scripts\python.exe -m uvicorn main:app_factory --factory --app-dir backend --host 127.0.0.1 --port 8765
```

请使用支持硬链接的目标文件系统（如 NTFS）。恢复目标必须是新路径。仅在停止写入的快照上核对文件哈希，活跃 WAL 库的主文件哈希不包含日志。正常启动会运行既有数据库迁移。桌面验收把 `FLOWPILOT_DB` 指向恢复库，并使用独立 WebView2 用户资料目录。

## 创建桌面样本库

共用造数入口只创建虚构数据，不读取默认 `data/` 数据库；目标必须尚不存在。报告通过本地工作流 API 实际运行生成，不调用模型：

```powershell
.venv\Scripts\python.exe -c "import sys; sys.path[:0]=['backend','scripts']; from recovery import create_sample_database; print(create_sample_database(r'C:\FlowPilot-S0\sample.sqlite3'))"
$env:FLOWPILOT_DB = 'C:\FlowPilot-S0\sample.sqlite3'
.venv\Scripts\python.exe -m uvicorn main:app_factory --factory --app-dir backend --host 127.0.0.1 --port 8765
```

函数返回样本库路径、项目 ID 和实际生成的 run ID。样本含项目、Markdown 资产、可运行流程、成功运行与报告、含失败上下文的对话及无凭据模型配置。旧前端对话 API 契约经回归核对：SQLite `conversation` 列为 `id,title,updated,project_id,turns`；列表响应为 `id,title,updated,project_id`，详情在此基础上返回解码后的 `turns` 数组。默认不保存密钥。Windows 可用 DPAPI 时可显式调用 `create_sample_database(path, dpapi_available=True)` 写入仅供测试的虚构密钥；无法解密时 API 返回本机密钥不可用提示。跨 Windows 账户迁移密钥不作保证。

## 脱敏验证证据

测试用同一个 `create_sample_database(path)` 构造源库，验证备份、恢复、API 读取项目/流程/资产/报告/对话/配置、源字节不变、覆盖拒绝、损坏拒绝及 DPAPI 可解密和不可解密时的 TestClient HTTP 行为。Windows 实测路径使用系统 DPAPI 加密并恢复合成密钥，再模拟密钥不可解密；非 Windows 使用测试替身。损坏 SQLite 文件经 CLI 入口也捕获为简洁错误。所有数据均为合成值，不发出网络请求。

```powershell
.venv\Scripts\python.exe -m pytest
```

首次集成全量结果：**115 passed，1 warning，19.15 秒**（Windows / Python 3.12.14 / pytest 9.2.0）。唯一既有 warning 是 Starlette 对 `httpx` TestClient 集成的弃用提示，不影响结果。另验证损坏文件 CLI 返回码为 2、错误输出不含 traceback；模拟原子发布中途失败后目标和临时库均不存在。证据不包含数据库文件、对话正文或凭据。
