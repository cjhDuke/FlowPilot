import asyncio
import os
import socket
import sys
from pathlib import Path
from threading import Thread

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from main import ROOT, app_factory


def startup_path():
    if os.environ.get("FLOWPILOT_PREVIEW") == "1":
        preview = ROOT / "frontend" / "dist" / "workbench"
        if all((preview / name).is_file() for name in ("index.html", "app.js", "style.css")):
            return "/workbench/"
    return "/"


class DesktopServer(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            print(f"http://127.0.0.1:{sockets[0].getsockname()[1]}{startup_path()}", flush=True)


def main():
    if not (ROOT / "frontend" / "dist" / "index.html").is_file():
        raise FileNotFoundError("缺少工作台页面，请先按 README 构建 frontend。")
    os.environ.setdefault("FLOWPILOT_DESKTOP_BRIDGE", "1")
    if not os.environ.get("FLOWPILOT_DB") and (ROOT / ".git").is_file():
        os.environ.setdefault("FLOWPILOT_DEV_SAMPLES", "1")
    server = DesktopServer(uvicorn.Config(app_factory(), log_level="warning", access_log=False))
    def wait_for_close():
        sys.stdin.buffer.read()
        server.should_exit = True

    Thread(target=wait_for_close, daemon=True).start()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        asyncio.run(server.serve(sockets=[listener]))


if __name__ == "__main__":
    main()
