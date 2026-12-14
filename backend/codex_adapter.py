"""Codex capability checks. Only synthetic content enters App Server."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
import codex_diagnostic
import codex_rpc


def executable():
    if os.name == "nt":
        shim = shutil.which("codex.cmd")
        if shim:
            vendor = Path(shim).parent / "node_modules/@openai/codex/node_modules/@openai"
            for binary in vendor.glob("codex-win32-*/vendor/*/bin/codex.exe"):
                if binary.is_file():
                    return str(binary)
        return shutil.which("codex.exe")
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
                result.update(auth="已登录 ChatGPT", isolation="沙箱受控只读", ready=True, reason="")
            elif b"Not logged in" in status:
                result.update(auth="未登录", reason="请在终端执行 codex login 后重新检测。")
            else:
                result.update(reason="无法确认订阅登录，禁止使用 API 密钥回退。")
    except (OSError, subprocess.TimeoutExpired):
        result.update(reason="工具检测失败或超时，请检查 Codex。")
    return result


def check_transport():
    return codex_diagnostic.check(executable())


def execute(prompt):
    state = probe()
    if not state["ready"]:
        raise RuntimeError(state["reason"] or "Codex 当前不可执行。")
    binary = executable()
    if not binary:
        raise RuntimeError("未找到 Codex，请检查本机安装。")
    with codex_rpc.subscription_session(binary, timeout=120) as (session, thread):
        return session.analyze(thread, prompt)

