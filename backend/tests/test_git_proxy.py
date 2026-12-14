import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import git_proxy
import git_tree


@pytest.mark.parametrize("raw,expected", [
    ("127.0.0.1:10808", "http://127.0.0.1:10808"),
    (" 127.0.0.1:7890 ", "http://127.0.0.1:7890"),
    ("http=127.0.0.1:8080;https=127.0.0.1:8443", "http://127.0.0.1:8443"),
    ("", None),
    ("127.0.0.1:bad", None),
    ("socks5://127.0.0.1:10808", None),
    ("http://127.0.0.1:10808/path", None),
])
def test_windows_proxy_server_is_normalized(raw, expected):
    assert git_proxy._windows_server(raw) == expected


def test_proxy_precedence_and_direct_override(monkeypatch):
    env = {
        "FLOWPILOT_GIT_PROXY": "127.0.0.1:7890",
        "HTTPS_PROXY": "http://127.0.0.1:8888",
    }
    assert git_proxy.proxy_settings(env) == ("http://127.0.0.1:7890", False)

    env = {"HTTP_PROXY": "http://127.0.0.1:8080"}
    assert git_proxy.proxy_settings(env) == ("http://127.0.0.1:8080", False)

    env = {"FLOWPILOT_GIT_PROXY": "direct", "HTTPS_PROXY": "http://127.0.0.1:8888"}
    assert git_proxy.proxy_settings(env) == (None, True)
    cleaned = git_proxy.subprocess_environment(None, env, direct=True)
    assert not any(name in cleaned for name in (
        "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy",
        "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy",
    ))


def test_windows_system_proxy_ignores_proxy_override(monkeypatch):
    class FakeKey:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class FakeWinreg:
        HKEY_CURRENT_USER = object()

        @staticmethod
        def OpenKey(root, path):
            assert root is FakeWinreg.HKEY_CURRENT_USER
            assert path.endswith("Internet Settings")
            return FakeKey()

        @staticmethod
        def QueryValueEx(key, name):
            values = {
                "ProxyEnable": 1,
                "ProxyServer": "127.0.0.1:10808",
                "ProxyOverride": "<local>;localhost;127.*;github.com",
            }
            if name == "ProxyOverride":
                raise AssertionError("ProxyOverride must not bypass the proxy")
            return values[name], 1

    monkeypatch.setattr(git_proxy, "winreg", FakeWinreg)
    assert git_proxy.proxy_url({}) == "http://127.0.0.1:10808"


def test_proxy_env_clears_bypass_rules():
    env = {
        "PATH": "C:/Git/cmd",
        "NO_PROXY": "*",
        "no_proxy": "github.com,localhost",
    }
    result = git_proxy.subprocess_environment("http://127.0.0.1:10808", env)
    assert result["PATH"] == env["PATH"]
    for name in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy",
                 "ALL_PROXY", "all_proxy"):
        assert result[name] == "http://127.0.0.1:10808"
    assert "NO_PROXY" not in result and "no_proxy" not in result


def test_real_git_uses_proxy_even_for_loopback_remote(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"],
                   check=True, capture_output=True)

    class ProbeHandler(BaseHTTPRequestHandler):
        seen = []
        tunnels = []

        def do_GET(self):
            type(self).seen.append(self.path)
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_CONNECT(self):
            type(self).tunnels.append(self.path)
            self.send_response(502)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), ProbeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        remote = f"http://127.0.0.1:{port}/demo.git"
        monkeypatch.setenv("FLOWPILOT_GIT_PROXY", f"http://127.0.0.1:{port}")
        monkeypatch.setenv("NO_PROXY", "*")
        monkeypatch.setenv("no_proxy", "*")
        result = git_tree._run(repo, ["ls-remote", remote], check=False, timeout=8)
        assert result.returncode != 0
        assert ProbeHandler.seen, "Git should send the request through the proxy"
        assert ProbeHandler.seen[0].startswith(f"http://127.0.0.1:{port}/demo.git/")

        result = git_tree._run(
            repo, ["ls-remote", "https://example.invalid/demo.git"],
            check=False, timeout=8,
        )
        assert result.returncode != 0
        assert ProbeHandler.tunnels == ["example.invalid:443"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
