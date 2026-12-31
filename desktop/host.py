import asyncio
import os
import secrets
import socket
import sys
import traceback
from pathlib import Path
from threading import Thread

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import process_tree
import runtime_instance
import runtime_isolation
from main import ROOT, app_factory


SHUTDOWN_GRACE_SECONDS = 6.0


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
    os.environ["FLOWPILOT_RUNTIME_JOB"] = "1"
    control_token = os.environ.get("FLOWPILOT_DESKTOP_CONTROL_TOKEN", "").strip()
    if not control_token:
        control_token = secrets.token_urlsafe(32)
        os.environ["FLOWPILOT_DESKTOP_CONTROL_TOKEN"] = control_token
    database = runtime_isolation.resolve_app_database()
    process_tree.install_process_job()
    runtime_instance.takeover_existing_instance(database, timeout=4.0)
    instance = runtime_instance.acquire_database_instance(
        database,
        control_token=control_token,
        timeout=4.0,
    )
    exit_started = {"done": False}
    server_holder = {"server": None}
    watchdog = {"started": False}
    failure = {"error": None}

    def force_exit():
        try:
            process_tree.terminate_all_children(timeout=1.5)
        finally:
            runtime_instance.release_database_instance(instance)
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        os._exit(0)

    def request_shutdown():
        server = server_holder["server"]
        if server is None:
            return
        server.should_exit = True
        if watchdog["started"]:
            return
        watchdog["started"] = True

        def wait_for_exit():
            if not exit_started["done"]:
                # Force exit only after the regular shutdown window elapses.
                import time
                deadline = time.monotonic() + SHUTDOWN_GRACE_SECONDS
                while time.monotonic() < deadline:
                    if exit_started["done"]:
                        return
                    time.sleep(0.1)
                force_exit()

        Thread(target=wait_for_exit, name="flowpilot-exit-watchdog", daemon=True).start()

    try:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            instance.update(port=port, control_token=control_token)
            app = app_factory()
            app.state.database_instance = instance
            server = DesktopServer(
                uvicorn.Config(app, log_level="warning", access_log=False)
            )
            server_holder["server"] = server
            app.state.request_desktop_shutdown = request_shutdown

            def wait_for_close():
                try:
                    sys.stdin.buffer.read()
                except Exception:
                    pass
                request_shutdown()

            Thread(target=wait_for_close, daemon=True).start()
            asyncio.run(server.serve(sockets=[listener]))
    except BaseException as exc:
        failure["error"] = exc
        try:
            traceback.print_exc()
        except Exception:
            pass
    finally:
        exit_started["done"] = True
        try:
            process_tree.terminate_all_children(timeout=1.5)
        finally:
            runtime_instance.release_database_instance(instance)
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        os._exit(1 if failure["error"] is not None else 0)


if __name__ == "__main__":
    main()
