"""Resolve the proxy used by FlowPilot's Git network operations."""

from __future__ import annotations

import os
from urllib.parse import urlsplit

try:
    import winreg
except ImportError:  # pragma: no cover - non-Windows platforms
    winreg = None

_DIRECT_VALUES = {"", "off", "none", "direct", "0", "false", "直连"}
_INTERNET_SETTINGS = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"


def _normalize(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip().strip('"')
    if not value or any(ord(char) < 32 for char in value):
        return None
    if "://" not in value:
        value = "http://" + value
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return None
    if parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
        return None
    return value.rstrip("/")


def _windows_server(value: str) -> str | None:
    mapped: dict[str, str] = {}
    plain: list[str] = []
    for entry in str(value or "").split(";"):
        entry = entry.strip()
        if not entry:
            continue
        if "=" in entry:
            name, _, address = entry.partition("=")
            mapped[name.strip().lower()] = address.strip()
        else:
            plain.append(entry)
    if mapped:
        return _normalize(mapped.get("https") or mapped.get("http") or mapped.get("all"))
    return _normalize(plain[-1]) if plain else None


def _windows_proxy() -> str | None:
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _INTERNET_SETTINGS) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if not enabled:
                return None
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
    except OSError:
        return None
    # ProxyOverride is intentionally ignored: when a proxy is enabled, Git
    # traffic must use it even for hosts listed as local/direct exceptions.
    return _windows_server(str(server or ""))


def proxy_settings(environ: dict[str, str] | None = None) -> tuple[str | None, bool]:
    env = os.environ if environ is None else environ
    override = env.get("FLOWPILOT_GIT_PROXY")
    if override is not None:
        raw = override.strip()
        if raw.lower() in _DIRECT_VALUES:
            return None, True
        return _normalize(raw), False
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy",
                 "ALL_PROXY", "all_proxy"):
        value = env.get(name)
        if value and value.strip():
            normalized = _normalize(value)
            if normalized:
                return normalized, False
    return _windows_proxy(), False


def proxy_url(environ: dict[str, str] | None = None) -> str | None:
    return proxy_settings(environ)[0]


def config_args(proxy: str | None, direct: bool = False) -> list[str]:
    if direct:
        return ["-c", "http.proxy=", "-c", "https.proxy="]
    if not proxy:
        return []
    return ["-c", f"http.proxy={proxy}", "-c", f"https.proxy={proxy}"]


def subprocess_environment(proxy: str | None,
                           environ: dict[str, str] | None = None,
                           direct: bool = False) -> dict[str, str] | None:
    if not proxy and not direct:
        return None
    env = dict(os.environ if environ is None else environ)
    if direct:
        for key in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy",
                    "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy"):
            env.pop(key, None)
        return env
    for key in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy",
                "ALL_PROXY", "all_proxy"):
        env[key] = proxy
    env.pop("NO_PROXY", None)
    env.pop("no_proxy", None)
    return env
