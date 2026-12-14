"""Offline synthetic Codex CLI probe. Never accepts user files, prompts or credentials."""
import json
import os
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

DISABLE = """shell_tool unified_exec apps plugins hooks multi_agent multi_agent_v2
memories in_app_browser code_mode_host sleep_tool shell_snapshot incremental_tools
incremental_tools_legacy incremental_tools_legacy_gcp""".split()


class Capture(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/v1/responses":
            return self.send_error(404)
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size < 2_000_000:
            return self.send_error(413)
        request = json.loads(self.rfile.read(size))
        self.server.extra = bool(request.get("instructions")) or any(
            item.get("role") not in ("user", None) for item in request.get("input", []))
        tools = list(request.get("tools", []))
        for item in request.get("input", []):
            tools.extend(item.get("tools", []))
        self.server.names = [t.get("name", t.get("type")) for group in tools
                             for t in group.get("tools", [group])]
        # End the exchange before any model response or tool call.
        self.send_error(400, "End of local fixture")

    def log_message(self, *args):
        pass


def capture(binary, sample):
    with HTTPServer(("127.0.0.1", 0), Capture) as server, tempfile.TemporaryDirectory() as td:
        server.names = None
        Thread(target=server.serve_forever, daemon=True).start()
        env = {k: v for k, v in os.environ.items()
               if k.upper() in {"SYSTEMROOT", "TEMP", "TMP", "PATH", "WINDIR", "COMSPEC"}}
        env.update(CODEX_HOME=td, USERPROFILE=td, HOME=td)
        args = [binary, "exec", "--ignore-user-config", "--ignore-rules", "--ephemeral",
                "--skip-git-repo-check", "--sandbox", "read-only", "--json",
                "-c", 'model_provider="fixture"', "-c",
                'model_providers.fixture={name="fixture",base_url="http://127.0.0.1:%d/v1",wire_api="responses"}'
                % server.server_port, "-c", 'web_search="disabled"', "-c", "project_doc_max_bytes=0",
                "-c", 'approval_policy="never"']
        for feature in DISABLE:
            args.extend(["--disable", feature])
        try:
            subprocess.run([*args, "-"], input=sample, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=20, env=env, cwd=td)
        finally:
            server.shutdown()
        if server.names is None:
            raise SystemExit("No parseable local request. Isolation unknown.")
        return server.names, "extra" if server.extra else "unknown"


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    from codex_adapter import executable
    binary = executable()
    if not binary:
        raise SystemExit("Codex CLI unavailable")
    names, context = capture(binary, b"synthetic fixture")
    print(json.dumps({"advertised_tools": names, "context": context, "approved": False}))
    return 2 if names else 0


if __name__ == "__main__":
    sys.exit(main())

