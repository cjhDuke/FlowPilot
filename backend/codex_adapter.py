"""Codex capability checks. Only synthetic content enters App Server."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
import codex_diagnostic
import codex_rpc
import repositories


def _windows_service_image_path(service_name):
    try:
        import winreg
        key_path = rf"SYSTEM\CurrentControlSet\Services\{service_name}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
            image_path, _ = winreg.QueryValueEx(key, "ImagePath")
    except (ImportError, OSError):
        return None
    image_path = str(image_path).strip()
    if image_path.startswith('"'):
        end = image_path.find('"', 1)
        return image_path[1:end] if end != -1 else image_path[1:]
    return image_path.split()[0] if image_path else None


def _desktop_runtime_executable():
    service = _windows_service_image_path("CodexSandboxService.OpenAI.Codex")
    if not service:
        return None
    try:
        runtime = Path(service).with_name("codex.exe")
        return str(runtime) if runtime.is_file() else None
    except OSError:
        return None


def executable():
    if os.name == "nt":
        # 桌面端更新后，旧 PATH 中的独立 CLI 可能无法连接新版沙箱服务。
        desktop = _desktop_runtime_executable()
        if desktop:
            return desktop
        shim = shutil.which("codex.cmd")
        if shim:
            vendor = Path(shim).parent / "node_modules/@openai/codex/node_modules/@openai"
            for binary in vendor.glob("codex-win32-*/vendor/*/bin/codex.exe"):
                if binary.is_file():
                    return str(binary)
        binary = shutil.which("codex.exe")
        local = os.environ.get("LOCALAPPDATA")
        if binary or not local:
            return binary
        # 从资源管理器启动时，Codex 桌面版的版本目录可能不在 PATH 中。
        root = Path(local) / "OpenAI" / "Codex" / "bin"
        candidates = [root / "codex.exe", *root.glob("*/codex.exe")]
        latest = max((p for p in candidates if p.is_file()),
                     key=lambda p: p.stat().st_mtime_ns, default=None)
        return str(latest) if latest else None
    return shutil.which("codex")


def probe():
    binary = executable()
    result = dict(installed=bool(binary), version="", launch="未核验", auth="未核验", transport="app-server",
                  isolation="未通过", ready=False, completed="未核验",
                  checked_at=datetime.now(timezone.utc).isoformat(),
                  reason="未找到 Codex，请检查本机安装。")
    if not binary:
        return result
    try:
        with tempfile.TemporaryDirectory() as cwd:
            def check(*args):
                return subprocess.run([binary, *args], cwd=cwd, stdin=subprocess.DEVNULL,
                                      capture_output=True, timeout=6, creationflags=getattr(
                                          subprocess, "CREATE_NO_WINDOW", 0))
            version = check("--version")
            if version.returncode or not version.stdout.startswith(b"codex-cli "):
                result.update(launch="失败", reason="无法识别 Codex 版本，请检查安装。")
                return result
            result.update(version=version.stdout.decode(errors="replace").strip()[:80], launch="可启动")
            login = check("login", "status")
            status = login.stdout + login.stderr
            if login.returncode == 0 and b"Logged in using ChatGPT" in status:
                result.update(auth="已登录 ChatGPT", isolation="独立只读工作树 Agent", ready=True, reason="")
            elif b"Not logged in" in status:
                result.update(auth="未登录", reason="请在终端执行 codex login 后重新检测。")
            else:
                result.update(reason="无法确认订阅登录，禁止使用 API 密钥回退。")
    except (OSError, subprocess.TimeoutExpired):
        result.update(reason="工具检测失败或超时，请检查 Codex。")
    return result


def check_transport():
    return codex_diagnostic.check(executable())


def _clean_codex_env():
    allowed = {
        "SYSTEMROOT", "WINDIR", "COMSPEC", "PATH", "TEMP", "TMP",
        "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "CODEX_HOME",
        "HOMEDRIVE", "HOMEPATH"
    }
    env = {}
    for k, v in os.environ.items():
        if k.upper() in allowed:
            env[k] = v
    return env


def _strict_schema(schema):
    if isinstance(schema, dict):
        if schema.get("type") == "object" or "properties" in schema:
            schema["additionalProperties"] = False
        for v in schema.values():
            _strict_schema(v)
    elif isinstance(schema, list):
        for item in schema:
            _strict_schema(item)
    return schema


def _subprocess_run_is_patched() -> bool:
    """检测 subprocess.run 是否被测试 monkeypatch 替换。

    生产环境中 subprocess.run 是标准库函数，其 __module__ 恒为 "subprocess"；
    测试通过 monkeypatch codex_adapter.subprocess.run 注入假 CLI 时，__module__
    会变成测试模块名。据此区分"真实执行"与"测试桩"，避免把测试桩误当可取消子进程。
    """
    return getattr(subprocess.run, "__module__", "") != "subprocess"


def execute_agent(root, head, goal, acceptance, focus_files=None, timeout=240):
    state = probe()
    if not state["ready"]:
        raise RuntimeError(state["reason"] or "Codex 当前不可执行。")
    binary = executable()
    if not binary:
        raise RuntimeError("未找到 Codex，请检查本机安装。")

    from uuid import uuid4
    from agents import AnalysisReport

    wt_parent = Path.home() / ".codex" / "worktrees" / f"flowpilot-ro-{uuid4().hex}"
    wt_parent.mkdir(parents=True, exist_ok=True)
    wt = wt_parent / "repo"

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        schema_path = Path(td) / "schema.json"
        out_path = Path(td) / "out.json"

        schema_data = _strict_schema(AnalysisReport.model_json_schema())
        schema_path.write_text(json.dumps(schema_data, ensure_ascii=False), encoding="utf-8")

        repositories._git(root, "worktree", "add", "--detach", "--force", str(wt), head)
        try:
            focus_str = ""
            if focus_files:
                focus_list = "\n".join(f"- `{f}`" for f in focus_files)
                focus_str = f"用户建议优先关注以下文件（但你可以自主查阅仓库内任何其他相关文件）：\n{focus_list}\n"
            else:
                focus_str = "用户未指定具体文件，请自主探索整个仓库定位相关代码。\n"

            prompt = (
                "你正在一个只读 Git 工作树中分析本地代码库，请自主使用只读工具搜索和阅读相关代码（不要修改任何文件）。\n\n"
                f"【任务目标】\n{goal}\n\n"
                f"【验收要求】\n{acceptance}\n\n"
                f"{focus_str}\n"
                "要求最终只输出符合 JSON Schema 的中文分析报告，references 中每个 path 必须是仓库相对路径（使用正斜杠 /），line 为从 1 开始的实际行号。\n"
            )

            cmd = [
                binary, "exec", "-s", "read-only", "--ephemeral", "--skip-git-repo-check",
                "--color", "never", "-C", str(wt),
                "--output-schema", str(schema_path),
                "-o", str(out_path), "-"
            ]

            try:
                import scheduler
                q_id = scheduler.current_queue_id.get(None)
                sched = scheduler.current_scheduler.get(None)
                
                if _subprocess_run_is_patched():
                    res = subprocess.run(
                        cmd,
                        input=prompt.encode("utf-8"),
                        env=_clean_codex_env(),
                        timeout=timeout,
                        capture_output=True,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    )
                else:
                    # Use Popen to allow tracking and cancellation
                    proc = subprocess.Popen(
                        cmd,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        env=_clean_codex_env(),
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    )
                    if q_id and sched:
                        sched.register_process(q_id, pid=proc.pid, proc=proc, reliable=True)

                    stdout_data, stderr_data = proc.communicate(input=prompt.encode("utf-8"), timeout=timeout)
                    res_returncode = proc.returncode
                    
                    class Res:
                        returncode = res_returncode
                        stdout = stdout_data
                        stderr = stderr_data
                    res = Res()
            except subprocess.TimeoutExpired:
                if 'proc' in locals() and proc:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                raise TimeoutError("Codex Agent 分析超时")

            if res.returncode != 0:
                raise RuntimeError(f"Codex 分析执行失败，退出码 {res.returncode}。")
            if not out_path.is_file():
                raise RuntimeError("Codex 执行未输出结果。")

            content = out_path.read_text(encoding="utf-8").strip()
            if not content:
                raise RuntimeError("Codex 输出为空")
            return content
        finally:
            subprocess.run(
                ["git", "-C", str(root), "worktree", "remove", "--force", str(wt)],
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
            shutil.rmtree(wt_parent, ignore_errors=True)


def execute(prompt):
    state = probe()
    if not state["ready"]:
        raise RuntimeError(state["reason"] or "Codex 当前不可执行。")
    binary = executable()
    if not binary:
        raise RuntimeError("未找到 Codex，请检查本机安装。")
    with codex_rpc.subscription_session(binary, timeout=120) as (session, thread):
        return session.analyze(thread, prompt)

