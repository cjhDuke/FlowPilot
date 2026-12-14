"""Manual, offline WSL2 smoke test. Only sends test code, never project files."""
import json
import secrets
from pathlib import Path
import subprocess
from threading import Lock

from isolation_result import parse_evidence

HERE = Path(__file__).resolve().parent
_busy = Lock()


def run(mode, *, cli=False):
    nonce = secrets.token_hex(16)
    guest = (HERE / "isolated_guest.py").read_text(encoding="utf-8-sig")
    script = (HERE / "isolated-fixture.sh").read_text(encoding="utf-8-sig")
    script = script.replace("# GUEST_CODE", """cat > "$root/fixture.py" <<'PYTHON'
""" + guest + "\nPYTHON")
    cwd = "/"
    if cli:
        cwd = str(HERE.parent / ".s1-linux-check")
        capture = (HERE.parent / "scripts/check-codex-isolation.py").read_text(encoding="utf-8-sig")
        script = script.replace("# CAPTURE_CODE", """cat > "$root/capture.py" <<'CAPTURE'
""" + capture + "\nCAPTURE")
    command = ["wsl.exe", "-d", "Ubuntu-24.04", "--cd", cwd, "--exec", "/usr/bin/env", "-i",
               "PATH=/usr/sbin:/usr/bin:/sbin:/bin", "HOME=/work", "LANG=C.UTF-8",
               "GIT_CONFIG_NOSYSTEM=1", "GIT_CONFIG_GLOBAL=/dev/null",
               "/usr/bin/timeout", "-k", "2", "30", "/usr/bin/unshare", "--user", "--map-root-user",
               "--mount", "--pid", "--net", "--ipc", "--uts", "--fork", "--kill-child",
               "/bin/bash", "-s", "--", nonce, mode, "cli" if cli else "sample"]
    result = subprocess.run(command, input=script.encode(), capture_output=True, timeout=40,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    expected = 42 if mode == "abort" else 0
    if result.returncode != expected or (mode == "abort" and result.stdout):
        raise RuntimeError(f"WSL test failed ({result.returncode})")
    if mode == "normal":
        return parse_evidence(result.stdout, nonce)


def verify():
    if not _busy.acquire(blocking=False):
        raise RuntimeError("检测正在运行")
    try:
        run("abort")
        result = run("normal")
        return {"fresh_after_abort": True, "checks": result["checks"],
                "cli": result["cli"], "approved": False}
    finally:
        _busy.release()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--linux-cli", action="store_true")
    if parser.parse_args().linux_cli:
        print(json.dumps({"cli": run("normal", cli=True)["cli"], "approved": False}))
    else:
        print(json.dumps(verify()))
