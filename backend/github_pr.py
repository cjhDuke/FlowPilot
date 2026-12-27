"""GitHub Pull Request integration for local-first FlowPilot workspaces."""

from __future__ import annotations

import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

import git_proxy
import conflict_repo_lock
import git_tree
import key_store
import sqlite_runtime

API_ROOT = "https://api.github.com"
API_VERSION = "2022-11-28"
TOKEN_PURPOSE = "github-connection-token-v1"
USER_AGENT = "FlowPilot"
GITHUB_LOGIN_TIMEOUT = 300.0
GITHUB_LOGIN_RETENTION = 900.0
GCM_CREDENTIAL_TIMEOUT = 15.0
ANSI_PATTERN = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
SECRET_PATTERN = re.compile(r"(?i)\b(?:gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+)\b")
OWNER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,99}$")
REPO_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
MAX_PAGES = 100
MAX_COMMITS = 100
MAX_FILES = 100
PATCH_LIMIT = 12000
MAX_REVIEWS = 100
MAX_COMMENTS = 200
MAX_LIST_CHECKS = 20
FAILED_CHECKS = {"failure", "timed_out", "cancelled", "action_required",
                 "startup_failure", "stale"}
SUCCESS_CHECKS = {"success", "neutral", "skipped"}


class GitHubError(RuntimeError):
    def __init__(self, message, status_code=502, code="github_error"):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def is_issue_deleted_error(error) -> bool:
    return isinstance(error, GitHubError) and (
        error.status_code == 410 or error.code == "issue_deleted"
    )


class ConnectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=512)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    force: bool = False
    username: str = Field(default="", max_length=100)


class UpstreamConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo: str = Field(default="", max_length=4096)
    url: str = Field(min_length=1, max_length=2048)


class PullCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo: str = Field(default="", max_length=4096)
    base: str = Field(min_length=1, max_length=200)
    head: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=256)
    body: str = Field(default="", max_length=65536)
    draft: bool = False
    push: bool = False


class PullUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo: str = Field(default="", max_length=4096)
    title: str | None = Field(default=None, max_length=256)
    body: str | None = Field(default=None, max_length=65536)
    state: Literal["open", "closed"] | None = None


class PullCommentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo: str = Field(default="", max_length=4096)
    body: str = Field(min_length=1, max_length=65536)


class PullMergeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo: str = Field(default="", max_length=4096)
    method: Literal["merge", "squash", "rebase"] = "merge"
    commit_title: str = Field(default="", max_length=256)
    commit_message: str = Field(default="", max_length=65536)
    confirm: bool = False
    sync: bool = True
    expected_head: str = ""
    expected_base: str = ""
    expected_sha: str = ""


def init(conn):
    conn.execute(
        """CREATE TABLE IF NOT EXISTS github_connection (
            id INTEGER PRIMARY KEY CHECK(id=1),
            login TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            avatar_url TEXT NOT NULL DEFAULT '',
            ciphertext BLOB NOT NULL,
            updated TEXT NOT NULL
        )"""
    )


def _encrypt_token(token: str) -> bytes:
    return key_store.protect_secret(token, TOKEN_PURPOSE)


def _decrypt_token(ciphertext: bytes) -> str:
    return key_store.unprotect_secret(ciphertext, TOKEN_PURPOSE)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sanitize_text(value, token="", limit=240) -> str:
    text = str(value or "")
    if token:
        text = text.replace(token, "***")
    text = "".join(char for char in text if char in "\n\t" or ord(char) >= 32)
    return text.strip()[:limit]


def parse_github_remote(url):
    value = str(url or "").strip()
    if not value:
        return None
    if re.match(r"^[^/@:\s]+@github\.com:", value, re.IGNORECASE):
        path = value.split(":", 1)[1]
    else:
        try:
            parsed = urlsplit(value)
            port = parsed.port
        except ValueError:
            return None
        if parsed.scheme.lower() not in {"https", "http", "ssh", "git"}:
            return None
        if (parsed.hostname or "").lower() != "github.com":
            return None
        if port not in {None, 22, 80, 443}:
            return None
        path = parsed.path
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    parts = path.split("/")
    if len(parts) != 2:
        return None
    owner, name = parts
    if not OWNER_PATTERN.fullmatch(owner):
        return None
    if not REPO_PATTERN.fullmatch(name) or name in {".", ".."}:
        return None
    full_name = f"{owner}/{name}"
    return {
        "owner": owner,
        "name": name,
        "full_name": full_name,
        "html_url": f"https://github.com/{full_name}",
    }


def _parse_upstream_input(value):
    text = str(value or "").strip()
    if not text:
        return None
    text = re.sub(
        r"^(?:https?://)?(?:www\.)?github\.com/",
        "https://github.com/",
        text,
        flags=re.IGNORECASE,
    )
    return parse_github_remote(text)


def _full_name_info(value):
    text = str(value or "").strip()
    parts = text.split("/")
    if len(parts) != 2:
        return None
    owner, name = parts
    if not OWNER_PATTERN.fullmatch(owner):
        return None
    if not REPO_PATTERN.fullmatch(name) or name in {".", ".."}:
        return None
    full_name = f"{owner}/{name}"
    return {
        "owner": owner,
        "name": name,
        "full_name": full_name,
        "html_url": f"https://github.com/{full_name}",
    }


def _default_branch(base, remote):
    ref = git_tree._text(git_tree._run(
        base, ["symbolic-ref", "--short", f"refs/remotes/{remote}/HEAD"], check=False,
    )).strip()
    if ref.startswith(remote + "/"):
        return ref[len(remote) + 1:]
    for candidate in ("main", "master"):
        verified = git_tree._run(
            base,
            ["rev-parse", "--verify", f"refs/remotes/{remote}/{candidate}^{{commit}}"],
            check=False,
        )
        if verified.returncode == 0:
            return candidate
    return ""


def _workspace(repo=None, require_upstream=False):
    base = git_tree._repo(repo)
    remote_names = git_tree._remote_names(base)
    origin_url = git_tree._remote_url(base, "origin")
    origin = parse_github_remote(origin_url)
    if not origin:
        raise GitHubError(
            "当前仓库的 origin 不是 GitHub 地址，无法使用 Pull Request 功能。",
            422, "not_github",
        )
    origin = {
        **origin,
        "remote": "origin",
        "default_branch": _default_branch(base, "origin"),
    }
    upstream = None
    upstream_remote = ""
    upstream_url = git_tree._remote_url(base, "upstream") if "upstream" in remote_names else ""
    for remote in remote_names:
        if remote != "upstream":
            continue
        candidate = parse_github_remote(upstream_url)
        if candidate and candidate["full_name"].casefold() != origin["full_name"].casefold():
            upstream = {
                **candidate,
                "remote": remote,
                "default_branch": _default_branch(base, remote),
            }
            upstream_remote = remote
            break
    target_base = {**(upstream or origin), "git_url": upstream_url if upstream else origin_url}
    if require_upstream and not target_base:
        raise GitHubError(
            "尚未配置原始 GitHub 仓库（upstream）。"
            "请先添加指向原始 GitHub 仓库的 upstream 远端。",
            409, "upstream_required",
        )
    return {
        "path": base,
        "origin": origin,
        "origin_remote": "origin",
        "upstream": upstream,
        "upstream_remote": upstream_remote,
        "upstream_url": upstream_url,
        "base": target_base,
        "is_fork": bool(upstream),
    }


def _public_repo(info):
    return {key: value for key, value in info.items() if key != "git_url"}


def _workspace_public(workspace):
    return {
        "is_fork": workspace["is_fork"],
        "origin_remote": workspace["origin_remote"],
        "upstream_remote": workspace["upstream_remote"],
        "upstream_url": workspace["upstream_url"],
        "origin": workspace["origin"],
        "upstream": workspace["upstream"],
        "base": _public_repo(workspace["base"]),
        "head": workspace["origin"],
        "upstream_required": not bool(workspace["base"]),
    }
def _repo_path(info) -> str:
    return f"/repos/{quote(info['owner'], safe='')}/{quote(info['name'], safe='')}"


def _make_client(token=None, transport=None):
    proxy, _ = git_proxy.proxy_settings()
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": API_VERSION,
        "User-Agent": USER_AGENT,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    options = {
        "base_url": API_ROOT,
        "headers": headers,
        "timeout": httpx.Timeout(25.0, connect=15.0),
        "follow_redirects": False,
        "trust_env": False,
    }
    if proxy:
        options["proxy"] = proxy
    if transport is not None:
        options["transport"] = transport
    return httpx.Client(**options)


def _response_detail(response, token="") -> str:
    try:
        data = response.json()
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    message = _sanitize_text(data.get("message"), token)
    extras = []
    errors = data.get("errors")
    if isinstance(errors, list):
        for item in errors[:3]:
            if isinstance(item, dict):
                value = item.get("message") or item.get("code")
            else:
                value = item
            if isinstance(value, str) and value.strip():
                extras.append(_sanitize_text(value, token, 120))
    if extras:
        message = f"{message}：{'；'.join(extras)}" if message else "；".join(extras)
    return message


def _response_error(response, token=""):
    status_code = response.status_code
    detail = _response_detail(response, token)
    lowered = detail.casefold()
    remaining = response.headers.get("x-ratelimit-remaining")
    if status_code == 301 or status_code in {302, 307, 308}:
        return GitHubError("GitHub 仓库地址可能已迁移，请更新 origin 后重试。", 409, "moved")
    if status_code == 401:
        return GitHubError("GitHub 登录凭据无效或已过期，请重新登录。", 401, "unauthorized")
    if status_code == 403:
        if remaining == "0" or "rate limit" in lowered:
            return GitHubError("GitHub API 访问频率已达到上限，请稍后再试。", 429, "rate_limit")
        if "protected branch" in lowered:
            return GitHubError("当前 Pull Request 受分支保护限制，暂时无法合并。", 409, "merge_blocked")
        return GitHubError("当前 GitHub 登录凭据没有执行此操作的权限。", 403, "forbidden")
    if status_code == 404:
        return GitHubError(
            "未找到 GitHub 仓库、分支或 Pull Request，请确认登录账号已获授权访问该仓库。",
            404, "not_found",
        )
    if status_code == 410:
        return GitHubError(
            "关联的 GitHub Issue 已删除，无法继续执行远端操作。",
            410, "issue_deleted",
        )
    if status_code in {405, 409}:
        message = detail or "可能存在冲突、分支保护或未满足的检查。"
        return GitHubError(f"Pull Request 当前无法合并：{message}", 409, "merge_blocked")
    if status_code == 422:
        message = detail or "请检查分支和提交内容。"
        return GitHubError(f"GitHub 拒绝了这次操作：{message}", 422, "validation")
    if status_code == 429:
        return GitHubError("GitHub API 请求过于频繁，请稍后再试。", 429, "rate_limit")
    if status_code >= 500:
        return GitHubError(f"GitHub 服务暂时不可用（HTTP {status_code}），请稍后重试。", 502, "upstream")
    return GitHubError(f"GitHub 返回 HTTP {status_code}。", 400, "request_failed")


def _request_json(client, method, path, token="", params=None, payload=None):
    try:
        response = client.request(method, path, params=params, json=payload)
    except httpx.TimeoutException:
        raise GitHubError("GitHub 响应超时，请检查网络或代理后重试。", 504, "timeout") from None
    except httpx.HTTPError:
        raise GitHubError("无法连接 GitHub，请检查网络或代理设置。", 502, "network") from None
    if 200 <= response.status_code < 300:
        if response.status_code == 204:
            return None
        try:
            return response.json()
        except ValueError:
            raise GitHubError("GitHub 返回了无法解析的响应。", 502, "invalid_response") from None
    raise _response_error(response, token)


def _optional_json(client, method, path, token, params=None, default=None):
    try:
        return _request_json(client, method, path, token, params=params), ""
    except GitHubError as error:
        if error.code in {"forbidden", "not_found"}:
            return default, str(error)
        raise


def _process_flags():
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    return {"creationflags": flags} if flags else {}


def _gcm_executable():
    for name in ("git-credential-manager.exe", "git-credential-manager"):
        found = shutil.which(name)
        if found:
            return found
    try:
        result = subprocess.run(
            ["git", "--exec-path"],
            stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10, **_process_flags(),
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return ""
    if result.returncode or not result.stdout.strip():
        return ""
    exec_path = Path(result.stdout.strip())
    directories = [
        exec_path,
        exec_path.parent,
        exec_path.parent / "bin",
        exec_path.parent.parent / "bin",
    ]
    names = (("git-credential-manager.exe", "git-credential-manager")
             if os.name == "nt" else ("git-credential-manager",))
    seen = set()
    for directory in directories:
        for name in names:
            candidate = directory / name
            key = str(candidate).casefold()
            if key in seen:
                continue
            seen.add(key)
            if candidate.is_file():
                return str(candidate)
    return ""


def _gcm_available():
    return bool(_gcm_executable())


def _gcm_environment(non_interactive=False):
    proxy, direct = git_proxy.proxy_settings()
    env = git_proxy.subprocess_environment(proxy, direct=direct)
    env = dict(env if env is not None else os.environ)
    if proxy and not direct:
        env["GCM_HTTP_PROXY"] = proxy
    else:
        env.pop("GCM_HTTP_PROXY", None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    if non_interactive:
        env["GCM_INTERACTIVE"] = "never"
    return env


def _gcm_error_text(stdout, stderr):
    text = ANSI_PATTERN.sub("", "\n".join(
        part for part in (str(stderr or ""), str(stdout or "")) if part
    ))
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in reversed(lines):
        cleaned = _sanitize_text(SECRET_PATTERN.sub("***", line), limit=220)
        if not cleaned:
            continue
        if cleaned.casefold().startswith("fatal:"):
            cleaned = cleaned[6:].strip()
        return f"GitHub 浏览器登录未完成：{cleaned}"
    return "GitHub 浏览器登录未完成，请重试。"


def _read_gcm_credential(username=""):
    proxy, direct = git_proxy.proxy_settings()
    fields = ["protocol=https", "host=github.com"]
    if username:
        fields.append(f"username={username}")
    payload = "\n".join(fields) + "\n\n"
    try:
        result = subprocess.run(
            [
                "git", *git_proxy.config_args(proxy, direct),
                "-c", "credential.helper=",
                "-c", "credential.helper=manager",
                "-c", "credential.https://github.com.helper=",
                "-c", "credential.https://github.com.helper=manager",
                "credential", "fill",
            ],
            input=payload, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            timeout=GCM_CREDENTIAL_TIMEOUT,
            env=_gcm_environment(non_interactive=True),
            **_process_flags(),
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    values = {}
    for line in result.stdout.splitlines():
        key, separator, value = line.partition("=")
        if separator and key in {"username", "password"}:
            values[key] = value
    token = values.get("password", "").strip()
    if not token:
        return None
    return {
        "username": values.get("username", "").strip(),
        "token": token,
    }


class _LoginCancelled(Exception):
    pass


def _terminate_process(process):
    if process.poll() is not None:
        return
    try:
        process.terminate()
    except OSError:
        return
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
        except OSError:
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass


def _launch_gcm_login(cancel_event, username=""):
    executable = _gcm_executable()
    if not executable:
        raise GitHubError(
            "未检测到 Git Credential Manager。请安装或更新 Git for Windows 后重试。",
            503, "login_unavailable",
        )
    args = [executable, "github", "login", "--web", "--force", "--no-ui"]
    if username:
        args.extend(["--username", username])
    try:
        process = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            env=_gcm_environment(non_interactive=False),
            **_process_flags(),
        )
    except FileNotFoundError:
        raise GitHubError(
            "未检测到 Git Credential Manager。请安装或更新 Git for Windows 后重试。",
            503, "login_unavailable",
        ) from None
    except OSError:
        raise GitHubError("无法启动 Git Credential Manager 登录。", 503, "login_unavailable") from None
    deadline = time.monotonic() + GITHUB_LOGIN_TIMEOUT
    while process.poll() is None:
        if cancel_event.is_set():
            _terminate_process(process)
            raise _LoginCancelled()
        if time.monotonic() >= deadline:
            _terminate_process(process)
            raise GitHubError("GitHub 登录等待超时，请重试。", 504, "login_timeout")
        time.sleep(0.2)
    stdout, stderr = process.communicate()
    if cancel_event.is_set():
        raise _LoginCancelled()
    if process.returncode:
        raise GitHubError(_gcm_error_text(stdout, stderr), 422, "login_failed")


def _validate_token(value) -> str:
    token = str(value or "").strip()
    if (len(token) < 10 or len(token) > 512 or not token.isascii()
            or any(char.isspace() or not char.isprintable() for char in token)):
        raise GitHubError("GitHub 登录凭据格式无效，请重新登录。", 422, "invalid_token")
    return token


def _read_connection(conn):
    row = conn.execute("SELECT ciphertext FROM github_connection WHERE id=1").fetchone()
    if not row:
        raise GitHubError("请先连接 GitHub。", 409, "not_connected")
    try:
        return _decrypt_token(bytes(row[0]))
    except key_store.KeyStoreError:
        raise GitHubError("本机保存的 GitHub 登录凭据不可用，请重新登录。", 409, "reconnect") from None


def connection_status(conn, repo=None):
    row = conn.execute(
        "SELECT login,name,avatar_url,ciphertext FROM github_connection WHERE id=1"
    ).fetchone()
    configured = bool(row)
    connected = False
    account = None
    if row:
        account = {
            "login": str(row[0] or ""),
            "name": str(row[1] or ""),
            "avatar_url": str(row[2] or ""),
        }
        try:
            _decrypt_token(bytes(row[3]))
            connected = True
        except key_store.KeyStoreError:
            connected = False
    workspace = None
    repository_error = ""
    if repo is not None:
        try:
            workspace = _workspace(repo)
        except (GitHubError, git_tree.GitError) as error:
            repository_error = str(error)
    proxy, _ = git_proxy.proxy_settings()
    return {
        "configured": configured,
        "connected": connected,
        "needs_reconnect": configured and not connected,
        "account": account,
        "repository": _public_repo(workspace["base"]) if workspace else None,
        "origin_repository": workspace["origin"] if workspace else None,
        "upstream_repository": workspace["upstream"] if workspace else None,
        "fork": _workspace_public(workspace) if workspace else None,
        "upstream_url": workspace["upstream_url"] if workspace else "",
        "upstream_required": bool(workspace and not workspace["base"]),
        "repository_error": repository_error,
        "proxy_enabled": bool(proxy),
        "storage": "windows-dpapi",
    }


def connect_account(conn, raw_token):
    token = _validate_token(raw_token)
    sqlite_runtime.release_write_transaction(conn, "连接 GitHub 账号")
    with _make_client(token) as client:
        user = _request_json(client, "GET", "/user", token)
    if not isinstance(user, dict) or not str(user.get("login") or "").strip():
        raise GitHubError("GitHub 返回的账号信息不完整。", 502, "invalid_response")
    login = _sanitize_text(user.get("login"), token, 100)
    name = _sanitize_text(user.get("name"), token, 160)
    avatar_url = _sanitize_text(user.get("avatar_url"), token, 500)
    ciphertext = _encrypt_token(token)
    conn.execute(
        """INSERT INTO github_connection(id,login,name,avatar_url,ciphertext,updated)
           VALUES(1,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET
             login=excluded.login,name=excluded.name,avatar_url=excluded.avatar_url,
             ciphertext=excluded.ciphertext,updated=excluded.updated""",
        (login, name, avatar_url, ciphertext, _now()),
    )
    return connection_status(conn)


def _normalize_login_username(value):
    username = str(value or "").strip()
    if not username:
        return ""
    if not OWNER_PATTERN.fullmatch(username):
        raise GitHubError("GitHub 用户名格式无效。", 422, "invalid_username")
    return username


class GitHubLoginManager:
    def __init__(self, connect):
        self._connect = connect
        self._lock = threading.Lock()
        self._sessions = {}

    def start(self, force=False, username=""):
        hint = _normalize_login_username(username)
        if not _gcm_available():
            raise GitHubError(
                "未检测到 Git Credential Manager。请安装或更新 Git for Windows 后重试。",
                503, "login_unavailable",
            )
        if not force:
            credential = _read_gcm_credential(hint)
            if credential:
                try:
                    with self._connect() as conn:
                        status = connect_account(conn, credential["token"])
                    return {
                        "status": "connected", "login_id": "",
                        "message": "GitHub 登录成功。", "connection": status,
                    }
                except GitHubError as error:
                    if error.code not in {"unauthorized", "invalid_token", "reconnect"}:
                        raise
        login_id = secrets.token_urlsafe(18)
        cancel = threading.Event()
        now = time.monotonic()
        message = "已打开浏览器，请在 GitHub 页面完成授权，完成后会自动返回。"
        with self._lock:
            self._prune_locked(now)
            self._sessions[login_id] = {
                "id": login_id,
                "status": "pending",
                "message": message,
                "error": "",
                "connection": None,
                "created": now,
                "cancel": cancel,
            }
        threading.Thread(
            target=self._run_login,
            args=(login_id, cancel, hint),
            daemon=True,
        ).start()
        return {
            "status": "pending", "login_id": login_id,
            "message": message, "connection": None,
        }

    def _run_login(self, login_id, cancel, username):
        try:
            _launch_gcm_login(cancel, username)
            if cancel.is_set():
                raise _LoginCancelled()
            credential = None
            for attempt in range(5):
                credential = _read_gcm_credential(username)
                if credential:
                    break
                if attempt < 4:
                    time.sleep(0.35)
            if cancel.is_set():
                raise _LoginCancelled()
            if not credential:
                raise GitHubError(
                    "GitHub 登录已完成，但未能读取本机登录凭据，请重试。",
                    409, "credential_missing",
                )
            with self._connect() as conn:
                status = connect_account(conn, credential["token"])
            self._finish(login_id, "connected", "GitHub 登录成功。", connection=status)
        except _LoginCancelled:
            self._finish(login_id, "cancelled", "已取消 GitHub 登录。")
        except GitHubError as error:
            self._finish(login_id, "error", str(error))
        except Exception:
            self._finish(login_id, "error", "GitHub 登录失败，请重试。")

    def _finish(self, login_id, state, message, connection=None):
        with self._lock:
            item = self._sessions.get(login_id)
            if not item:
                return
            if item["status"] == "cancelled" and state != "cancelled":
                return
            item["status"] = state
            item["message"] = message
            item["error"] = message if state == "error" else ""
            item["connection"] = connection

    def get(self, login_id):
        with self._lock:
            self._prune_locked(time.monotonic())
            item = self._sessions.get(login_id)
            return self._public(item) if item else None

    def cancel(self, login_id):
        with self._lock:
            item = self._sessions.get(login_id)
            if not item:
                return False
            item["cancel"].set()
            if item["status"] == "pending":
                item["status"] = "cancelled"
                item["message"] = "已取消 GitHub 登录。"
                item["error"] = ""
            return True

    def close(self):
        with self._lock:
            items = list(self._sessions.values())
        for item in items:
            item["cancel"].set()

    def _prune_locked(self, now):
        stale = [
            key for key, item in self._sessions.items()
            if item["status"] != "pending" and now - item["created"] > GITHUB_LOGIN_RETENTION
        ]
        for key in stale:
            self._sessions.pop(key, None)

    @staticmethod
    def _public(item):
        return {
            "id": item["id"],
            "status": item["status"],
            "message": item["message"],
            "error": item["error"],
            "connection": item["connection"],
        }


def configure_upstream(conn, repo, url):
    base = git_tree._repo(repo)
    parsed = _parse_upstream_input(url)
    if not parsed:
        raise GitHubError(
            "请输入有效的 GitHub 仓库地址，例如 https://github.com/owner/repo。",
            422, "invalid_upstream",
        )
    origin = parse_github_remote(git_tree._remote_url(base, "origin"))
    if not origin:
        raise GitHubError(
            "当前仓库的 origin 不是 GitHub 地址，无法配置原始仓库。",
            422, "not_github",
        )
    if parsed["full_name"].casefold() == origin["full_name"].casefold():
        raise GitHubError(
            "原始 GitHub 仓库不能与个人远端 origin 相同，请填写上游原始仓库地址。",
            422, "same_upstream",
        )
    normalized = f"https://github.com/{parsed['full_name']}.git"
    sqlite_runtime.release_write_transaction(conn, "配置 GitHub upstream 远端")
    with git_tree._repo_lock(git_tree._repo_key(base)):
        exists = "upstream" in git_tree._remote_names(base)
        result = git_tree._run(
            base, ["remote", "set-url" if exists else "add", "upstream", normalized],
            check=False, timeout=60,
        )
        if result.returncode:
            raise GitHubError(
                f"配置 upstream 远端失败：{git_tree._failure_text(result)}",
                422, "upstream_config_failed",
            )
    _record_pr(
        conn, base, "github-upstream-configure", "upstream", parsed["full_name"],
        message=f"配置原始仓库 upstream → {parsed['full_name']}",
    )
    return connection_status(conn, base)


def disconnect_account(conn):
    conn.execute("DELETE FROM github_connection WHERE id=1")


def _user(raw):
    raw = raw if isinstance(raw, dict) else {}
    return {
        "login": str(raw.get("login") or ""),
        "avatar_url": str(raw.get("avatar_url") or ""),
    }


def _ref(raw, include_repo=False):
    raw = raw if isinstance(raw, dict) else {}
    result = {
        "ref": str(raw.get("ref") or ""),
        "sha": str(raw.get("sha") or ""),
        "label": str(raw.get("label") or ""),
    }
    if include_repo:
        repo = raw.get("repo") if isinstance(raw.get("repo"), dict) else {}
        result["repo"] = str(repo.get("full_name") or "")
    return result


def _normalize_pull(raw, include_body=False):
    raw = raw if isinstance(raw, dict) else {}
    labels = []
    for item in raw.get("labels") or []:
        if isinstance(item, dict) and item.get("name"):
            labels.append({
                "name": str(item.get("name") or ""),
                "color": str(item.get("color") or ""),
            })
    result = {
        "number": int(raw.get("number") or 0),
        "title": str(raw.get("title") or ""),
        "state": str(raw.get("state") or ""),
        "draft": bool(raw.get("draft")),
        "merged": bool(raw.get("merged")),
        "merged_at": raw.get("merged_at") or "",
        "closed_at": raw.get("closed_at") or "",
        "created_at": raw.get("created_at") or "",
        "updated_at": raw.get("updated_at") or "",
        "html_url": str(raw.get("html_url") or ""),
        "user": _user(raw.get("user")),
        "base": _ref(raw.get("base"), include_repo=True),
        "head": _ref(raw.get("head"), include_repo=True),
        "mergeable": raw.get("mergeable"),
        "rebaseable": raw.get("rebaseable"),
        "mergeable_state": str(raw.get("mergeable_state") or ""),
        "merge_commit_sha": str(raw.get("merge_commit_sha") or ""),
        "commits": int(raw.get("commits") or 0),
        "changed_files": int(raw.get("changed_files") or 0),
        "additions": int(raw.get("additions") or 0),
        "deletions": int(raw.get("deletions") or 0),
        "comments": int(raw.get("comments") or 0),
        "review_comments": int(raw.get("review_comments") or 0),
        "labels": labels,
    }
    if include_body:
        result["body"] = str(raw.get("body") or "")
    return result


def _normalize_commit(raw):
    raw = raw if isinstance(raw, dict) else {}
    commit = raw.get("commit") if isinstance(raw.get("commit"), dict) else {}
    author = commit.get("author") if isinstance(commit.get("author"), dict) else {}
    committer = commit.get("committer") if isinstance(commit.get("committer"), dict) else {}
    sha = str(raw.get("sha") or "")
    return {
        "sha": sha,
        "short": sha[:7],
        "message": str(commit.get("message") or ""),
        "author": {
            "name": str(author.get("name") or ""),
            "email": str(author.get("email") or ""),
            "date": author.get("date") or "",
            "login": str((raw.get("author") or {}).get("login") or "")
            if isinstance(raw.get("author"), dict) else "",
        },
        "committer": {
            "name": str(committer.get("name") or ""),
            "date": committer.get("date") or "",
        },
        "html_url": str(raw.get("html_url") or ""),
        "parents": [
            str(parent.get("sha") or "")
            for parent in raw.get("parents") or []
            if isinstance(parent, dict) and parent.get("sha")
        ],
    }


def _normalize_file(raw):
    raw = raw if isinstance(raw, dict) else {}
    patch = str(raw.get("patch") or "")
    return {
        "filename": str(raw.get("filename") or ""),
        "previous_filename": str(raw.get("previous_filename") or ""),
        "status": str(raw.get("status") or ""),
        "additions": int(raw.get("additions") or 0),
        "deletions": int(raw.get("deletions") or 0),
        "changes": int(raw.get("changes") or 0),
        "blob_url": str(raw.get("blob_url") or ""),
        "patch": patch[:PATCH_LIMIT],
        "patch_truncated": len(patch) > PATCH_LIMIT,
    }


def _normalize_review(raw):
    raw = raw if isinstance(raw, dict) else {}
    return {
        "id": int(raw.get("id") or 0),
        "user": _user(raw.get("user")),
        "state": str(raw.get("state") or ""),
        "body": str(raw.get("body") or ""),
        "submitted_at": raw.get("submitted_at") or "",
        "html_url": str(raw.get("html_url") or ""),
    }


def _normalize_comment(raw, kind="issue"):
    raw = raw if isinstance(raw, dict) else {}
    result = {
        "id": int(raw.get("id") or 0),
        "kind": kind,
        "user": _user(raw.get("user")),
        "body": str(raw.get("body") or ""),
        "created_at": raw.get("created_at") or "",
        "updated_at": raw.get("updated_at") or "",
        "html_url": str(raw.get("html_url") or ""),
    }
    if kind == "review":
        result["path"] = str(raw.get("path") or "")
        result["line"] = raw.get("line") or raw.get("original_line") or 0
    return result


def _normalize_checks(run_data, status_data):
    run_data = run_data if isinstance(run_data, dict) else {}
    status_data = status_data if isinstance(status_data, dict) else {}
    runs = []
    for raw in run_data.get("check_runs") or []:
        if not isinstance(raw, dict):
            continue
        app = raw.get("app") if isinstance(raw.get("app"), dict) else {}
        runs.append({
            "name": str(raw.get("name") or ""),
            "status": str(raw.get("status") or ""),
            "conclusion": str(raw.get("conclusion") or ""),
            "html_url": str(raw.get("html_url") or ""),
            "details_url": str(raw.get("details_url") or ""),
            "started_at": raw.get("started_at") or "",
            "completed_at": raw.get("completed_at") or "",
            "app": str(app.get("name") or app.get("slug") or ""),
            "state": _check_run_state(raw),
        })
    statuses = []
    for raw in status_data.get("statuses") or []:
        if not isinstance(raw, dict):
            continue
        statuses.append({
            "context": str(raw.get("context") or ""),
            "description": str(raw.get("description") or ""),
            "target_url": str(raw.get("target_url") or ""),
            "creator": str((raw.get("creator") or {}).get("login") or "")
            if isinstance(raw.get("creator"), dict) else "",
            "state": _status_state(raw.get("state")),
        })
    combined = str(status_data.get("state") or "")
    states = [run["state"] for run in runs] + [item["state"] for item in statuses]
    state = _aggregate_check_state(states, combined)
    return {
        "state": state,
        "combined_state": combined,
        "summary": _check_summary(states),
        "runs": runs,
        "statuses": statuses,
    }


def _check_run_state(run):
    raw = run if isinstance(run, dict) else {}
    status = str(raw.get("status") or "").strip().lower()
    conclusion = str(raw.get("conclusion") or "").strip().lower()
    if status and status != "completed":
        return "pending"
    if conclusion in FAILED_CHECKS:
        return "failure"
    if conclusion in SUCCESS_CHECKS:
        return conclusion
    return "unknown"


def _status_state(state):
    value = str(state or "").strip().lower()
    if value == "success":
        return "success"
    if value in {"failure", "error"}:
        return "failure"
    if value == "pending":
        return "pending"
    return "unknown"


def _check_summary(states):
    summary = {
        "total": len(states), "success": 0, "failure": 0,
        "pending": 0, "skipped": 0, "neutral": 0, "unknown": 0,
    }
    for state in states:
        key = state if state in summary and state != "total" else "unknown"
        summary[key] += 1
    return summary


def _aggregate_check_state(states, combined=""):
    if states:
        if "failure" in states:
            return "failure"
        if "pending" in states:
            return "pending"
        if "unknown" in states:
            return "unknown"
        if all(state in SUCCESS_CHECKS for state in states):
            return "success"
        return "unknown"
    value = str(combined or "").strip().lower()
    if value in {"success", "failure", "error", "pending"}:
        return "failure" if value == "error" else value
    return "none"


def _fetch_checks(client, token, pull, info):
    head = pull.get("head") if isinstance(pull.get("head"), dict) else {}
    head_sha = str(head.get("sha") or "")
    if not head_sha:
        return _normalize_checks({}, {}), []
    check_repo = _full_name_info(head.get("repo")) or info
    commit_path = f"{_repo_path(check_repo)}/commits/{quote(head_sha, safe='')}"
    jobs = [
        ("runs", lambda: _optional_json(
            client, "GET", f"{commit_path}/check-runs", token,
            params={"per_page": 100}, default={"check_runs": []})),
        ("status", lambda: _optional_json(
            client, "GET", f"{commit_path}/status", token,
            default={"state": "", "statuses": []})),
    ]
    results = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {pool.submit(call): key for key, call in jobs}
        for future, key in futures.items():
            results[key] = future.result()
    warnings = []
    for _, warning in results.values():
        if warning and warning not in warnings:
            warnings.append(warning)
    checks = _normalize_checks(results["runs"][0], results["status"][0])
    return checks, warnings


def _checks_brief(checks, warnings=None):
    state = checks.get("state") or "unknown"
    if warnings and state == "none":
        state = "unknown"
    return {
        "state": state,
        "summary": checks.get("summary") or _check_summary([]),
    }


def list_pulls(conn, repo=None, state="open", page=1, per_page=50, include_checks=False):
    if state not in {"open", "closed", "all"}:
        raise GitHubError("Pull Request 状态筛选不合法。", 422, "invalid_state")
    page = max(1, min(int(page), MAX_PAGES))
    per_page = max(1, min(int(per_page), 100))
    token = _read_connection(conn)
    workspace = _workspace(repo, require_upstream=True)
    info = workspace["base"]
    sqlite_runtime.release_write_transaction(conn, "读取 GitHub Pull Request 列表")
    with _make_client(token) as client:
        raw = _request_json(
            client, "GET", f"{_repo_path(info)}/pulls", token,
            params={
                "state": state, "page": page, "per_page": per_page,
                "sort": "updated", "direction": "desc",
            },
        )
        pulls = [_normalize_pull(item, include_body=True) for item in raw if isinstance(item, dict)] \
            if isinstance(raw, list) else []
        if include_checks and token:
            targets = [
                pull for pull in pulls
                if pull["state"] == "open" and not pull["merged"]
                and pull["head"].get("sha")
            ][:MAX_LIST_CHECKS]
            summaries = {}
            if targets:
                with ThreadPoolExecutor(max_workers=min(6, len(targets))) as pool:
                    futures = {
                        pool.submit(_fetch_checks, client, token, pull, info): pull["number"]
                        for pull in targets
                    }
                    for future, number in futures.items():
                        try:
                            checks, warnings = future.result()
                            summaries[number] = _checks_brief(checks, warnings)
                        except GitHubError:
                            summaries[number] = {
                                "state": "unknown",
                                "summary": _check_summary([]),
                                "error": "CI 状态暂时不可用。",
                            }
                for pull in pulls:
                    if pull["number"] in summaries:
                        pull["checks"] = summaries[pull["number"]]
    return {
        "repository": _public_repo(info),
        "state": state,
        "page": page,
        "per_page": per_page,
        "origin": workspace["origin"]["full_name"],
        "pulls": pulls,
    }


def find_branch_pull(conn, repo, branch, base="main"):
    """Match the fork as well as the branch when several contributors reuse a name."""
    for page in range(1, MAX_PAGES + 1):
        result = list_pulls(conn, repo=repo, state="open", page=page, per_page=100)
        pulls = result["pulls"]
        origin = result.get("origin", "").casefold()
        for pull in pulls:
            head = pull.get("head") or {}
            if (head.get("ref") == branch and (pull.get("base") or {}).get("ref") == base
                    and (not origin or (head.get("repo") or "").casefold() == origin)):
                return pull
        if len(pulls) < 100:
            break
    return None


def sync_requirement_pr_states(connect) -> dict:
    """Backfill merged/closed PR state for requirements linked to GitHub PRs."""
    with connect() as conn:
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='requirement'",
        ).fetchone():
            return {"checked": 0, "updated": 0, "errors": []}
        rows = conn.execute(
            """
            SELECT id, pr_number,
                   COALESCE(NULLIF(repo, ''), project_repo) AS repo_root
            FROM requirement
            WHERE pr_number IS NOT NULL AND pr_number > 0
              AND COALESCE(deleted_at, '') = ''
              AND COALESCE(pr_state, '') NOT IN ('merged', 'closed')
            """,
        ).fetchall()
    grouped = {}
    for row in rows:
        repo = str(row[2] or "").strip()
        if repo:
            grouped.setdefault(repo, []).append(row)
    checked = 0
    updated = 0
    errors = []
    for repo, targets in grouped.items():
        wanted = {int(row[1]): str(row[0]) for row in targets}
        found = {}
        try:
            with connect() as conn:
                for page in range(1, MAX_PAGES + 1):
                    result = list_pulls(
                        conn, repo=repo, state="all", page=page, per_page=100,
                    )
                    pulls = result.get("pulls") or []
                    for pull in pulls:
                        number = int(pull.get("number") or 0)
                        if number not in wanted:
                            continue
                        merged = bool(pull.get("merged") or pull.get("merged_at"))
                        state = "merged" if merged else (
                            "closed" if pull.get("state") == "closed" else "open"
                        )
                        if state in ("merged", "closed"):
                            found[number] = (
                                state,
                                str(pull.get("merged_at") or pull.get("updated_at") or ""),
                            )
                    if len(pulls) < 100 or len(found) == len(wanted):
                        break
        except (GitHubError, git_tree.GitError, OSError) as error:
            errors.append({"repo": repo, "error": str(error)})
            continue
        if not found:
            continue
        with connect() as conn:
            for number, (state, stamp) in found.items():
                cursor = conn.execute(
                    """
                    UPDATE requirement
                    SET pr_state=?, pr_updated_at=?
                    WHERE id=? AND COALESCE(pr_state, '') NOT IN ('merged', 'closed')
                    """,
                    (state, stamp or _now(), wanted[number]),
                )
                updated += cursor.rowcount
            conn.commit()
        checked += len(found)
    return {"checked": checked, "updated": updated, "errors": errors}


def upstream_branch_status(conn, repo=None, branch="main"):
    name = git_tree._normalize_ref(branch, "upstream 分支")
    workspace = _workspace(repo, require_upstream=True)
    base_path, info = workspace["path"], workspace["base"]
    remote = workspace["upstream_remote"] or "upstream"
    tracking_sha = git_tree._text(git_tree._run(
        base_path,
        ["rev-parse", "--verify", f"refs/remotes/{remote}/{name}^{{commit}}"],
        check=False,
    )).strip()
    origin_sha = git_tree._text(git_tree._run(
        base_path,
        ["rev-parse", "--verify", f"refs/remotes/origin/{name}^{{commit}}"],
        check=False,
    )).strip()
    local_sha = git_tree._text(git_tree._run(
        base_path,
        ["rev-parse", "--verify", f"refs/heads/{name}^{{commit}}"],
        check=False,
    )).strip()
    token = _read_connection(conn)
    sqlite_runtime.release_write_transaction(conn, "查询 GitHub 分支 Pull Request")
    with _make_client(token) as client:
        raw = _request_json(
            client, "GET",
            f"{_repo_path(info)}/branches/{quote(name, safe='')}", token,
        )
    commit = raw.get("commit") if isinstance(raw, dict) else {}
    remote_sha = str(commit.get("sha") or "") if isinstance(commit, dict) else ""
    if not remote_sha:
        raise GitHubError("GitHub 没有返回 upstream 分支的最新提交。", 502, "invalid_response")
    remote_changed = tracking_sha != remote_sha
    origin_differs = bool(origin_sha and origin_sha != remote_sha)
    local_differs = bool(local_sha and local_sha != remote_sha)
    return {
        "repository": _public_repo(info),
        "remote": remote,
        "branch": name,
        "sha": remote_sha,
        "short": remote_sha[:7],
        "upstream_sha": tracking_sha,
        "upstream_short": tracking_sha[:7],
        "origin_sha": origin_sha,
        "origin_short": origin_sha[:7],
        "local_sha": local_sha,
        "local_short": local_sha[:7],
        "remote_changed": remote_changed,
        "origin_differs": origin_differs,
        "local_differs": local_differs,
        "updated": remote_changed or origin_differs or local_differs,
    }


def get_pull(conn, number, repo=None):
    if not isinstance(number, int) or number < 1:
        raise GitHubError("Pull Request 编号不合法。", 422, "invalid_number")
    token = _read_connection(conn)
    workspace = _workspace(repo, require_upstream=True)
    info = workspace["base"]
    root = _repo_path(info)
    path = f"{root}/pulls/{number}"
    sqlite_runtime.release_write_transaction(conn, "读取 GitHub Pull Request 状态")
    with _make_client(token) as client:
        raw = _request_json(client, "GET", path, token)
        pull = _normalize_pull(raw, include_body=True)
        head_sha = pull["head"]["sha"]
        check_repo = _full_name_info(pull["head"].get("repo")) or info
        jobs = [
            ("commits", lambda: _optional_json(
                client, "GET", f"{path}/commits", token,
                params={"per_page": MAX_COMMITS}, default=[])),
            ("files", lambda: _optional_json(
                client, "GET", f"{path}/files", token,
                params={"per_page": MAX_FILES}, default=[])),
            ("reviews", lambda: _optional_json(
                client, "GET", f"{path}/reviews", token,
                params={"per_page": MAX_REVIEWS}, default=[])),
            ("issue_comments", lambda: _optional_json(
                client, "GET", f"{root}/issues/{number}/comments", token,
                params={"per_page": MAX_COMMENTS}, default=[])),
            ("review_comments", lambda: _optional_json(
                client, "GET", f"{path}/comments", token,
                params={"per_page": MAX_COMMENTS}, default=[])),
        ]
        if head_sha:
            commit_path = f"{_repo_path(check_repo)}/commits/{quote(head_sha, safe='')}"
            jobs.extend([
                ("checks_runs", lambda: _optional_json(
                    client, "GET", f"{commit_path}/check-runs", token,
                    params={"per_page": 100}, default={"check_runs": []})),
                ("combined_status", lambda: _optional_json(
                    client, "GET", f"{commit_path}/status", token,
                    default={"state": "", "statuses": []})),
            ])
        results = {}
        with ThreadPoolExecutor(max_workers=min(7, len(jobs))) as pool:
            futures = {pool.submit(call): key for key, call in jobs}
            for future, key in futures.items():
                results[key] = future.result()
    warnings = []
    for _, warning in results.values():
        if warning and warning not in warnings:
            warnings.append(warning)
    commits = [_normalize_commit(item) for item in (results["commits"][0] or [])
               if isinstance(item, dict)]
    files = [_normalize_file(item) for item in (results["files"][0] or [])
             if isinstance(item, dict)]
    reviews = [_normalize_review(item) for item in (results["reviews"][0] or [])
               if isinstance(item, dict)]
    comments = [
        _normalize_comment(item, "issue")
        for item in (results["issue_comments"][0] or []) if isinstance(item, dict)
    ] + [
        _normalize_comment(item, "review")
        for item in (results["review_comments"][0] or []) if isinstance(item, dict)
    ]
    comments.sort(key=lambda item: item.get("created_at") or "")
    checks = _normalize_checks(
        results.get("checks_runs", ({"check_runs": []}, ""))[0],
        results.get("combined_status", ({"state": "", "statuses": []}, ""))[0],
    )
    return {
        "repository": _public_repo(info),
        "pull": pull,
        "commits": commits,
        "files": files,
        "files_truncated": len(files) >= MAX_FILES,
        "reviews": reviews,
        "comments": comments,
        "checks": checks,
        "warnings": warnings,
    }


def get_pull_checks(conn, number, repo=None):
    if not isinstance(number, int) or number < 1:
        raise GitHubError("Pull Request 编号不合法。", 422, "invalid_number")
    token = _read_connection(conn)
    workspace = _workspace(repo, require_upstream=True)
    info = workspace["base"]
    path = f"{_repo_path(info)}/pulls/{number}"
    sqlite_runtime.release_write_transaction(conn, "读取 GitHub Pull Request 检查")
    with _make_client(token) as client:
        raw = _request_json(client, "GET", path, token)
        pull = _normalize_pull(raw)
        checks, warnings = _fetch_checks(client, token, pull, info)
    return {
        "repository": _public_repo(info),
        "number": pull["number"],
        "pull": {
            "number": pull["number"],
            "state": pull["state"],
            "draft": pull["draft"],
            "merged": pull["merged"],
            "head": pull["head"],
            "html_url": pull["html_url"],
        },
        "checks": checks,
        "warnings": warnings,
    }


def _require_local_branch(base, name):
    label = git_tree._branch_name(base, name)
    result = git_tree._run(
        base, ["rev-parse", "--verify", f"refs/heads/{label}^{{commit}}"], check=False,
    )
    if result.returncode:
        raise GitHubError(f"找不到本地分支 {label}。", 422, "branch_missing")
    return label


def _record_pr(conn, base, action, branch, target, before="", after="", message="", *, strict=False):
    if not base:
        return
    try:
        git_tree._record(
            conn, git_tree._repo_key(base), action, "success",
            branch or "", target or "", before or "", after or "", "",
            (message or "")[:2000],
        )
    except sqlite3.Error:
        if strict:
            raise
    except (git_tree.GitError, OSError):
        return


def create_pull(conn, body, *, workspace=None, conflict_guard=None):
    workspace = workspace or _workspace(body.repo, require_upstream=True)
    base_path = workspace["path"]
    info = workspace["base"]
    try:
        base_branch = git_tree._branch_name(base_path, body.base)
    except git_tree.GitError as error:
        raise GitHubError(str(error), 422, "invalid_branch") from None
    head_branch, head_sha = git_tree._branch_tip(base_path, _require_local_branch(base_path, body.head))
    if base_branch == head_branch:
        raise GitHubError("Pull Request 的源分支和目标分支不能相同。", 422, "same_branch")
    title = _sanitize_text(body.title, "", 256).replace("\n", " ").strip()
    if not title:
        raise GitHubError("请输入 Pull Request 标题。", 422, "empty_title")
    token = _read_connection(conn)
    sqlite_runtime.release_write_transaction(conn, "创建 GitHub Pull Request")
    pushed = False
    if body.push:
        with git_tree._repo_lock(git_tree._repo_key(base_path)):
            try:
                if conflict_guard:
                    conflict_guard()
                git_tree.push_branch(
                    repo=str(base_path), branch=head_branch,
                    remote=workspace["origin_remote"],
                    set_upstream=True, force=False,
                )
            except git_tree.GitError as error:
                raise GitHubError(f"推送分支失败：{error}", 422, "push_failed") from None
        pushed = True
    payload = {
        "title": title,
        "body": body.body.rstrip(),
        "base": base_branch,
        "draft": bool(body.draft),
    }
    if workspace["is_fork"]:
        payload["head"] = f"{workspace['origin']['owner']}:{head_branch}"
        payload["head_repo"] = workspace["origin"]["full_name"]
    else:
        payload["head"] = head_branch
    try:
        with _make_client(token) as client:
            if conflict_guard:
                conflict_guard()
            raw = _request_json(
                client, "POST", f"{_repo_path(info)}/pulls", token, payload=payload,
            )
    except GitHubError as error:
        if pushed:
            raise GitHubError(
                f"分支 {head_branch} 已推送到 {workspace['origin_remote']}，但创建 PR 失败：{error}",
                error.status_code, error.code,
            ) from None
        raise
    result = _normalize_pull(raw, include_body=True)
    _record_pr(
        conn, base_path, "github-pr-create", head_branch, base_branch,
        head_sha, result["head"]["sha"] or head_sha,
        f"PR #{result['number']} {result['title']}",
    )
    conn.commit()
    return result


def update_pull(conn, number, body):
    if not isinstance(number, int) or number < 1:
        raise GitHubError("Pull Request 编号不合法。", 422, "invalid_number")
    changes = {}
    if body.title is not None:
        title = _sanitize_text(body.title, "", 256).replace("\n", " ").strip()
        if not title:
            raise GitHubError("Pull Request 标题不能为空。", 422, "empty_title")
        changes["title"] = title
    if body.body is not None:
        changes["body"] = body.body.rstrip()
    if body.state is not None:
        changes["state"] = body.state
    if not changes:
        raise GitHubError("没有需要更新的 Pull Request 字段。", 422, "empty_update")
    workspace = _workspace(body.repo, require_upstream=True)
    base_path, info = workspace["path"], workspace["base"]
    token = _read_connection(conn)
    sqlite_runtime.release_write_transaction(conn, "更新 GitHub Pull Request")
    with _make_client(token) as client:
        raw = _request_json(
            client, "PATCH", f"{_repo_path(info)}/pulls/{number}", token, payload=changes,
        )
    result = _normalize_pull(raw, include_body=True)
    action = "github-pr-update"
    if body.state == "closed":
        action = "github-pr-close"
    elif body.state == "open":
        action = "github-pr-reopen"
    _record_pr(
        conn, base_path, action, result["head"]["ref"], result["base"]["ref"],
        result["head"]["sha"], result["merge_commit_sha"],
        f"PR #{number} {result['title']}",
    )
    conn.commit()
    return result


def comment_pull(conn, number, body):
    if not isinstance(number, int) or number < 1:
        raise GitHubError("Pull Request 编号不合法。", 422, "invalid_number")
    text = body.body.strip()
    if not text:
        raise GitHubError("评论内容不能为空。", 422, "empty_comment")
    workspace = _workspace(body.repo, require_upstream=True)
    base_path, info = workspace["path"], workspace["base"]
    token = _read_connection(conn)
    sqlite_runtime.release_write_transaction(conn, "评论 GitHub Pull Request")
    with _make_client(token) as client:
        raw = _request_json(
            client, "POST", f"{_repo_path(info)}/issues/{number}/comments", token,
            payload={"body": text},
        )
    comment = _normalize_comment(raw, "issue")
    _record_pr(
        conn, base_path, "github-pr-comment", "", f"#{number}", "", "",
        _sanitize_text(text, token, 120),
    )
    conn.commit()
    return {"number": number, "comment": comment}


def _base_remote(base):
    remotes = git_tree._remote_names(base)
    if "upstream" in remotes:
        upstream_url = git_tree._remote_url(base, "upstream")
        origin_url = git_tree._remote_url(base, "origin")
        if upstream_url and upstream_url != origin_url:
            return "upstream"
    return "origin"


def _sync_after_merge(repo, branch):
    if not isinstance(branch, str) or not git_tree.REF_PATTERN.fullmatch(branch):
        return {"status": "skipped", "message": "PR 目标分支名不合法，未执行本地同步。"}
    try:
        base = git_tree._repo(repo)
        branch = git_tree._branch_name(base, branch)
    except git_tree.GitError as error:
        return {"status": "skipped", "branch": branch, "message": str(error)}
    base_remote = _base_remote(base)
    fork_note = "；个人 Fork 可在 Fork 同步中更新。" if base_remote == "upstream" else ""
    with git_tree._repo_lock(git_tree._repo_key(base)):
        try:
            git_tree.fetch_remote(repo=str(base), remote=base_remote, prune=False)
        except git_tree.GitError as error:
            return {
                "status": "fetch_failed", "branch": branch,
                "message": f"PR 已合并，但本地 Fetch 失败：{error}",
            }
        target = git_tree._worktree_for(base, branch)
        if not target:
            return {
                "status": "skipped", "branch": branch,
                "message": f"未发现检出 {branch} 的本地工作树，仅更新了远端跟踪引用。",
            }
        path = Path(target["path"])
        if target.get("locked"):
            return {
                "status": "skipped", "branch": branch, "path": str(path),
                "message": f"{target.get('label') or branch} 已锁定，未自动同步本地分支。",
            }
        dirty = git_tree._status(base, str(path))
        if dirty is None:
            return {
                "status": "skipped", "branch": branch, "path": str(path),
                "message": "目标工作树不可用，未自动同步本地分支。",
            }
        if dirty:
            return {
                "status": "skipped", "branch": branch, "path": str(path),
                "message": f"目标工作树有 {dirty} 个未提交改动，未自动同步本地分支。",
            }
        blocker = git_tree._operation_blocker(path)
        if blocker:
            return {
                "status": "skipped", "branch": branch, "path": str(path),
                "message": f"目标工作树正在 {blocker}，未自动同步本地分支。",
            }
        local_result = git_tree._run(
            path, ["rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}"], check=False,
        )
        remote_result = git_tree._run(
            path,
            ["rev-parse", "--verify", f"refs/remotes/{base_remote}/{branch}^{{commit}}"],
            check=False,
        )
        if local_result.returncode or remote_result.returncode:
            return {
                "status": "skipped", "branch": branch, "path": str(path),
                "message": f"找不到本地或远端跟踪分支 {branch}，未自动同步。",
            }
        local_sha = git_tree._text(local_result).strip()
        remote_sha = git_tree._text(remote_result).strip()
        if git_tree._run(
            path, ["merge-base", "--is-ancestor", remote_sha, local_sha], check=False,
        ).returncode == 0:
            message = ("本地集成分支已是最新。" if local_sha == remote_sha
                       else "本地集成分支包含尚未推送的提交，未自动改写。") + fork_note
            return {
                "status": "up_to_date", "branch": branch, "path": str(path),
                "before": local_sha, "after": local_sha, "message": message,
            }
        if git_tree._run(
            path, ["merge-base", "--is-ancestor", local_sha, remote_sha], check=False,
        ).returncode != 0:
            return {
                "status": "skipped", "branch": branch, "path": str(path),
                "before": local_sha, "after": local_sha,
                "message": "本地集成分支与远端已分叉，未自动覆盖。",
            }
        merged = git_tree._run(
            path, ["merge", "--ff-only", f"{base_remote}/{branch}"],
            check=False, timeout=120,
        )
        if merged.returncode:
            return {
                "status": "failed", "branch": branch, "path": str(path),
                "message": f"PR 已合并，但本地快进失败：{git_tree._failure_text(merged)}",
            }
        after = git_tree._head(path)
        return {
            "status": "synced", "branch": branch, "path": str(path),
            "before": local_sha, "after": after["sha"],
            "message": f"已快进本地 {branch} 到 {after['short']}。" + fork_note,
        }


def merge_pull(conn, number, body, *, conflict_guard=None, conflict_repo=''):
    if not isinstance(number, int) or number < 1:
        raise GitHubError("Pull Request 编号不合法。", 422, "invalid_number")
    if not body.confirm:
        raise GitHubError("请先确认合并 Pull Request。", 409, "confirmation_required")
    workspace = _workspace(body.repo, require_upstream=True)
    base_path, info = workspace["path"], workspace["base"]
    if conflict_guard and conflict_repo != info["full_name"].casefold():
        raise GitHubError("目标仓库已变化，请恢复持锁时的 GitHub 远端。", 409, "conflict_lock_repo")
    token = _read_connection(conn)
    path = f"{_repo_path(info)}/pulls/{number}"
    sqlite_runtime.release_write_transaction(conn, "查询 GitHub Pull Request 合并状态")
    with _make_client(token) as client:
        raw = _request_json(client, "GET", path, token)
        if not isinstance(raw, dict):
            raise GitHubError("GitHub 返回的 Pull Request 信息不完整。", 502, "invalid_response")
        already_merged = bool(raw.get("merged"))
        if not already_merged and raw.get("state") != "open":
            raise GitHubError("只有打开的 Pull Request 可以合并。", 409, "not_open")
        if not already_merged and raw.get("draft"):
            raise GitHubError("草稿 Pull Request 需先标记为可评审后才能合并。", 409, "draft")
        merge_payload = {"merge_method": body.method}
        if body.expected_head:
            head = raw.get("head") or {}
            if (head.get("ref") != body.expected_head or (raw.get("base") or {}).get("ref") != body.expected_base
                    or (head.get("repo") or {}).get("full_name", "").casefold() != workspace["origin"]["full_name"].casefold()):
                raise GitHubError("PR 来源、分支或目标与当前需求不一致。", 409, "branch_mismatch")
            if body.expected_sha and head.get("sha") != body.expected_sha:
                raise GitHubError("远端 PR 与本地验证的提交不一致，请重新检查。", 409, "head_changed")
            merge_payload["sha"] = head["sha"]
        if body.commit_title.strip():
            merge_payload["commit_title"] = _sanitize_text(body.commit_title, token, 256)
        if body.commit_message.strip():
            merge_payload["commit_message"] = body.commit_message.rstrip()
        try:
            if conflict_guard and (
                (raw.get("base") or {}).get("ref") != "main" or not body.expected_head
            ):
                raise GitHubError("持锁会话必须验收合并到目标仓库的 main。", 409, "conflict_lock_base")
            if already_merged:
                result = {"merged": True, "sha": raw.get("merge_commit_sha")}
            else:
                if conflict_guard:
                    conflict_guard()
                else:
                    ref = conflict_repo_lock.REF.removeprefix("refs/")
                    refs = _request_json(client, "GET", f"{_repo_path(info)}/git/matching-refs/{ref}", token)
                    if not isinstance(refs, list):
                        raise GitHubError("无法确认远端仓库锁状态。", 502, "conflict_lock")
                    if any(entry.get("ref") == conflict_repo_lock.REF for entry in refs):
                        raise GitHubError(
                            "该仓库的冲突处理会话正在持锁，请在持锁会话中验收合并。",
                            409, "conflict_lock_held",
                        )
                result = _request_json(client, "PUT", f"{path}/merge", token, payload=merge_payload)
            if not isinstance(result, dict) or not result.get("merged"):
                raise GitHubError("GitHub 没有确认这次 Pull Request 合并。", 502, "merge_unconfirmed")
        except (conflict_repo_lock.LockError, git_tree.GitError) as exc:
            raise GitHubError(f"远端仓库锁操作失败：{exc}", getattr(exc, "status_code", 502), "conflict_lock") from exc
    base_ref = str((raw.get("base") or {}).get("ref") or "")
    head_ref = str((raw.get("head") or {}).get("ref") or "")
    head_sha = str((raw.get("head") or {}).get("sha") or "")
    merged_sha = str(result.get("sha") or raw.get("merge_commit_sha") or "")
    local_sync = {"status": "not_requested", "message": "未请求同步本地集成分支。"}
    if body.sync:
        try:
            local_sync = _sync_after_merge(str(base_path), base_ref)
        except Exception as error:
            local_sync = {
                "status": "failed", "branch": base_ref,
                "message": f"PR 已合并，但本地同步失败：{_sanitize_text(error, token, 200)}",
            }
    pull = _normalize_pull(raw, include_body=True)
    pull["state"] = "closed"
    pull["merged"] = True
    pull["merge_commit_sha"] = merged_sha
    method_label = {"merge": "Merge", "squash": "Squash", "rebase": "Rebase"}.get(
        body.method, body.method,
    )
    sqlite_runtime.release_write_transaction(conn, "保存 GitHub PR 合并结果")
    with sqlite_runtime.short_transaction(conn, "保存 GitHub PR 合并结果"):
        _record_pr(
            conn, base_path, "github-pr-merge", head_ref, base_ref,
            head_sha, merged_sha,
            f"PR #{number} 已合并（{method_label}） · {local_sync.get('message', '')}",
            strict=True,
        )
        # Only the conflict session may opt into cleanup. Branch names alone are not unique.
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='requirement'").fetchone():
            conn.execute("""
                UPDATE requirement SET status='done', pr_state='merged', updated=?
                WHERE pr_number=? AND pr_head=? AND pr_base=?
                  AND COALESCE(NULLIF(repo,''),project_repo)=?
            """, (datetime.now(timezone.utc).isoformat(), number, head_ref, base_ref, str(base_path)))
    worktree_cleanup = {"deleted": False, "reason": "not_requested"}
    return {
        "merged": True,
        "number": number,
        "method": body.method,
        "sha": merged_sha,
        "base": base_ref,
        "head": head_ref,
        "message": f"Pull Request #{number} 已合并。",
        "local_sync": local_sync,
        "worktree_cleanup": worktree_cleanup,
        "pull": pull,
        "recovered": already_merged,
    }


def _guard(call):
    try:
        return call()
    except GitHubError as error:
        raise HTTPException(error.status_code, str(error)) from None
    except git_tree.GitError as error:
        message = str(error)
        status = 503 if "未找到 Git" in message or "超时" in message else 422
        raise HTTPException(status, message) from None
    except key_store.KeyStoreError:
        raise HTTPException(500, "Windows 无法加密保存 GitHub 登录凭据，请重试。") from None


def register(app, connect):
    router = APIRouter(prefix="/api/github")
    login_manager = GitHubLoginManager(connect)

    @router.get("/status")
    def api_status(repo: str = Query("", max_length=4096)):
        with connect() as conn:
            return _guard(lambda: connection_status(conn, repo))

    @router.put("/connection")
    def api_connect(body: ConnectionRequest):
        with connect() as conn:
            return _guard(lambda: connect_account(conn, body.token))

    @router.post("/login")
    def api_login(body: LoginRequest | None = None):
        payload = body or LoginRequest()
        return _guard(lambda: login_manager.start(
            force=payload.force, username=payload.username,
        ))

    @router.get("/login/{login_id}")
    def api_login_status(login_id: str):
        if not login_id or len(login_id) > 128:
            raise HTTPException(404, "GitHub 登录会话不存在或已过期。")
        session = login_manager.get(login_id)
        if session is None:
            raise HTTPException(404, "GitHub 登录会话不存在或已过期。")
        return session

    @router.delete("/login/{login_id}", status_code=204)
    def api_login_cancel(login_id: str):
        if not login_id or len(login_id) > 128 or not login_manager.cancel(login_id):
            raise HTTPException(404, "GitHub 登录会话不存在或已过期。")
        return Response(status_code=204)

    @router.put("/upstream")
    def api_upstream(body: UpstreamConfig):
        with connect() as conn:
            return _guard(lambda: configure_upstream(conn, body.repo, body.url))

    @router.delete("/connection", status_code=204)
    def api_disconnect():
        with connect() as conn:
            _guard(lambda: disconnect_account(conn))
        return Response(status_code=204)

    @router.get("/upstream-branch")
    def api_upstream_branch(
        repo: str = Query("", max_length=4096),
        branch: str = Query("main", max_length=200),
    ):
        with connect() as conn:
            return _guard(lambda: upstream_branch_status(
                conn, repo=repo, branch=branch,
            ))

    @router.get("/pulls")
    def api_pulls(
        repo: str = Query("", max_length=4096),
        state: Literal["open", "closed", "all"] = "open",
        page: int = Query(1, ge=1, le=MAX_PAGES),
        per_page: int = Query(50, ge=1, le=100),
        include_checks: bool = Query(False),
    ):
        with connect() as conn:
            return _guard(lambda: list_pulls(
                conn, repo=repo, state=state, page=page, per_page=per_page,
                include_checks=include_checks,
            ))

    @router.get("/pulls/{number}")
    def api_pull(number: int, repo: str = Query("", max_length=4096)):
        with connect() as conn:
            return _guard(lambda: get_pull(conn, number, repo=repo))

    @router.get("/pulls/{number}/checks")
    def api_pull_checks(number: int, repo: str = Query("", max_length=4096)):
        with connect() as conn:
            return _guard(lambda: get_pull_checks(conn, number, repo=repo))

    @router.post("/pulls", status_code=201)
    def api_create_pull(body: PullCreate):
        with connect() as conn:
            return _guard(lambda: create_pull(conn, body))

    @router.patch("/pulls/{number}")
    def api_update_pull(number: int, body: PullUpdate):
        with connect() as conn:
            return _guard(lambda: update_pull(conn, number, body))

    @router.post("/pulls/{number}/comments")
    def api_comment(number: int, body: PullCommentRequest):
        with connect() as conn:
            return _guard(lambda: comment_pull(conn, number, body))

    @router.post("/pulls/{number}/merge")
    def api_merge(number: int, body: PullMergeRequest):
        with connect() as conn:
            return _guard(lambda: merge_pull(conn, number, body))

    app.include_router(router)
