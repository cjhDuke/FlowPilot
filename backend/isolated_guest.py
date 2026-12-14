"""Runs inside the disposable synthetic root only, without a network route."""
import errno
import json
import os
from pathlib import Path
import socket
import subprocess
import sys


def readonly(path):
    try:
        with path.open("ab") as out:
            out.write(b"write test")
    except OSError as error:
        return error.errno == errno.EROFS
    return False


def main():
    nonce, mode = sys.argv[1:]
    os.chdir("/work")
    approved = Path("/input/example.py")
    status = Path("/proc/self/status").read_text().splitlines()
    checks = {
        "input_read": approved.read_bytes() == b'print("approved fixture")\n',
        "input_readonly": readonly(approved) and readonly(Path("/input/new.txt")),
        "outside_hidden": not any(Path(path).exists() for path in (
            "/tmp/repository/outside.txt", "/input/outside.txt", "/mnt/c", "/home", "/root",
            "/run", "/var/run/docker.sock", "/proc/1/root/tmp/repository")),
        "network_off": [name for _, name in socket.if_nameindex()] == ["lo"]
                       and len(Path("/proc/net/route").read_text().splitlines()) == 1,
        "no_privileges": all(int(line.split()[1], 16) == 0 for line in status if line.startswith("Cap"))
                         and "NoNewPrivs:\t1" in status,
        "no_interop": not any(key.startswith("WSL") for key in os.environ)
                      and not Path("/init").exists() and not Path("/mnt/wslg").exists(),
    }
    if not all(checks.values()):
        raise SystemExit("Failed: " + ", ".join(k for k, v in checks.items() if not v))
    if mode == "abort":
        Path("interrupted").write_text(nonce)
        os._exit(42)
    if Path("interrupted").exists():
        raise SystemExit("Workspace was reused")
    if Path("/bin/codex").exists() != Path("/capture.py").exists():
        raise SystemExit("Incomplete fixture")
    cli = dict(version=None, tools=[], context="unknown")
    if Path("/bin/codex").is_file():
        from runpy import run_path
        binary = "/bin/codex"
        version = subprocess.check_output([binary, "--version"], stderr=subprocess.DEVNULL, timeout=4)
        if version.strip() != b"codex-cli 0.177.3":
            raise SystemExit("Unexpected fixture binary")
        capture = run_path("/capture.py")["capture"]
        tools, context = capture(binary, approved.read_bytes())
        cli = dict(version="0.177.3", tools=tools, context=context)
    print(json.dumps(dict(version=1, nonce=nonce, checks=checks, cli=cli)))


if __name__ == "__main__":
    main()
