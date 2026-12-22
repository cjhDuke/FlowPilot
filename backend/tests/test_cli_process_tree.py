import sys

import pytest

import cli_agents


@pytest.mark.parametrize("mode", ["success", "failure", "cancel", "timeout"])
def test_cli_reaps_descendants_before_draining_pipes(tmp_path, monkeypatch, mode):
    # Both descendants inherit stdout. A leak keeps the pipe open and emits a late line.
    grandchild = "import time; time.sleep(2); print('leaked')"
    child = f"""
import subprocess, sys, time
subprocess.Popen([sys.executable, '-c', {grandchild!r}])
print('ready', flush=True)
open('ready', 'xb').close()
time.sleep(2)
print('leaked')
"""
    launcher = f"""
import os, subprocess, sys, time
subprocess.Popen([sys.executable, '-c', {child!r}])
while not os.path.exists('ready'):
    time.sleep(0.01)
time.sleep({5 if mode in ("cancel", "timeout") else 0})
sys.exit({1 if mode == "failure" else 0})
"""
    monkeypatch.setattr(cli_agents, "BUILTIN_AGENTS", [{
        "id": "fixture", "name": "fixture", "binary": sys.executable,
        "exec_args": ["-c", launcher],
    }])
    processes, lines = [], []

    def receive(stream, line):
        lines.append(line)
        if mode == "cancel" and line == "ready":
            processes[0].terminate()

    def run():
        return cli_agents.execute_cli_agent(
            "fixture", "", str(tmp_path), timeout=1 if mode == "timeout" else 5,
            on_output=receive, on_process=processes.append,
        )

    if mode == "success":
        assert run()["ok"]
    else:
        with pytest.raises(ValueError, match="执行超时" if mode == "timeout" else "执行失败"):
            run()
    assert processes[0].stdout.read() == b""
    assert lines == ["ready"]
