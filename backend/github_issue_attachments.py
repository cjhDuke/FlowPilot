"""Synchronize requirement attachments with GitHub issues and release assets."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import httpx

import attachments
import git_tree
import github_pr
import requirement_attachments
import sqlite_runtime


RELEASE_TAG = "flowpilot-requirement-attachments"
RELEASE_NAME = "FlowPilot 需求附件"
RELEASE_BODY = "FlowPilot 自动同步的需求附件。"
BLOCK_START = "<!-- flowpilot-attachments:start -->"
BLOCK_END = "<!-- flowpilot-attachments:end -->"
MAX_RELEASE_PAGES = 20

_BLOCK_RE = re.compile(
    r"\n*<!--\s*flowpilot-attachments:start\s*-->.*?"
    r"<!--\s*flowpilot-attachments:end\s*-->\n*",
    re.DOTALL,
)
_MARKDOWN_LINK_RE = re.compile(r"(!?)\[((?:\\.|[^\]])*)\]\(([^)\s]+)\)")
_LABEL_ESCAPE_RE = re.compile(r"([\\\[\]])")
_LABEL_UNESCAPE_RE = re.compile(r"\\([\\\[\]])")
_CONTENT_TYPE_EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "application/pdf": ".pdf",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
    "application/json": ".json",
    "application/zip": ".zip",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
}
_GITHUB_DOWNLOAD_HOSTS = {
    "api.github.com",
    "github.com",
    "github-cloud.s3.amazonaws.com",
}
_GITHUB_RELEASE_ASSET_S3_RE = re.compile(
    r"github-production-release-asset-[a-z0-9-]+"
    r"\.s3(?:[.-][a-z0-9-]+)?\.amazonaws\.com"
)


class InlineAttachmentError(ValueError):
    """Raised when a caller tries to delete an attachment owned by issue body."""


def _escape_label(value: str) -> str:
    text = re.sub(r"[\r\n]+", " ", str(value or "")).strip() or "附件"
    return _LABEL_ESCAPE_RE.sub(r"\\\1", text)


def _unescape_label(value: str) -> str:
    return _LABEL_UNESCAPE_RE.sub(r"\1", str(value or "")).strip()


def _split_repo(repo: str) -> tuple[str, str]:
    parts = str(repo or "").strip().split("/")
    if len(parts) != 2 or not all(part.strip() for part in parts):
        raise ValueError("GitHub 仓库地址无效。")
    return parts[0].strip(), parts[1].strip()


def _release_url(repo: str, asset_name: str) -> str:
    owner, name = _split_repo(repo)
    return (
        f"https://github.com/{quote(owner, safe='')}/{quote(name, safe='')}"
        f"/releases/download/{quote(RELEASE_TAG, safe='')}/"
        f"{quote(asset_name, safe='')}"
    )


def _parse_release_url(url: str, repo: str) -> str | None:
    try:
        parsed = urlsplit(str(url or ""))
    except ValueError:
        return None
    if parsed.scheme != "https" or parsed.netloc.casefold() != "github.com":
        return None
    segments = [unquote(part) for part in parsed.path.split("/") if part]
    if len(segments) != 6:
        return None
    owner, name, resource, action, tag, asset_name = segments
    if resource != "releases" or action != "download" or tag != RELEASE_TAG:
        return None
    if f"{owner}/{name}".casefold() != str(repo or "").casefold():
        return None
    return asset_name or None


def _is_github_inline_image(url: str) -> bool:
    try:
        parsed = urlsplit(str(url or ""))
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme != "https" or port not in {None, 443}:
        return False
    host = (parsed.hostname or "").casefold()
    if host == "github.com":
        return parsed.path.startswith("/user-attachments/assets/")
    if host in {
        "private-user-images.githubusercontent.com",
        "user-images.githubusercontent.com",
    }:
        return bool(parsed.path.strip("/"))
    return False


def strip_managed_block(body: str) -> str:
    """Remove FlowPilot's managed attachment section from an issue body."""
    text = str(body or "")
    while True:
        match = _BLOCK_RE.search(text)
        if match is None:
            return text
        before = text[:match.start()].rstrip("\n")
        after = text[match.end():].lstrip("\n")
        if before and after:
            text = f"{before}\n\n{after}"
        else:
            text = before or after


def _render_item_lines(
    items: list[dict],
    *,
    repo: str,
    extra_refs: list[dict] | None = None,
) -> list[str]:
    lines: list[str] = []
    rendered_names: set[str] = set()
    for item in items:
        if item.get("remote_kind") != "release-asset" or not item.get("remote_url"):
            continue
        remote_name = str(item.get("remote_name") or "")
        if remote_name:
            rendered_names.add(remote_name)
        label = _escape_label(str(item.get("filename") or item.get("safe_name") or "附件"))
        url = str(item["remote_url"])
        if item.get("kind") == "image":
            lines.extend([f"![{label}]({url})", ""])
        else:
            lines.append(f"- [{label}]({url})")
    for ref in extra_refs or []:
        if ref.get("source") != "managed":
            continue
        remote_name = str(ref.get("remote_name") or "")
        if not remote_name or remote_name in rendered_names:
            continue
        rendered_names.add(remote_name)
        label = _escape_label(str(ref.get("filename") or remote_name))
        url = str(ref.get("url") or _release_url(repo, remote_name))
        if ref.get("kind") == "image":
            lines.extend([f"![{label}]({url})", ""])
        else:
            lines.append(f"- [{label}]({url})")
    while lines and not lines[-1]:
        lines.pop()
    return lines


def render_issue_body(
    detail: str,
    items: list[dict],
    *,
    repo: str,
    extra_refs: list[dict] | None = None,
) -> str:
    """Rebuild the issue body with a managed attachment section."""
    clean = strip_managed_block(detail)
    item_lines = _render_item_lines(items, repo=repo, extra_refs=extra_refs)
    if not item_lines:
        return clean
    block = "\n".join([BLOCK_START, "", "## 附件", "", *item_lines, "", BLOCK_END])
    if clean.strip():
        return f"{clean.rstrip()}\n\n{block}"
    return block


def extract_attachment_refs(body: str, repo: str) -> list[dict]:
    """Find FlowPilot-managed release links and GitHub inline images in a body."""
    text = str(body or "")
    refs: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for block in _BLOCK_RE.finditer(text):
        for match in _MARKDOWN_LINK_RE.finditer(block.group(0)):
            image_marker, raw_label, url = match.groups()
            asset_name = _parse_release_url(url, repo)
            if not asset_name:
                continue
            key = ("managed", url)
            if key in seen:
                continue
            seen.add(key)
            refs.append({
                "source": "managed",
                "url": url,
                "remote_name": asset_name,
                "filename": _unescape_label(raw_label) or asset_name,
                "kind": "image" if image_marker == "!" else "file",
            })

    outside_blocks = _BLOCK_RE.sub("", text)
    for match in _MARKDOWN_LINK_RE.finditer(outside_blocks):
        image_marker, raw_label, url = match.groups()
        if image_marker != "!" or not _is_github_inline_image(url):
            continue
        key = ("inline", url)
        if key in seen:
            continue
        seen.add(key)
        refs.append({
            "source": "inline",
            "url": url,
            "remote_name": "",
            "filename": _unescape_label(raw_label),
            "kind": "image",
        })
    return refs


def _asset_name(issue_number: int, attachment_id: str, safe_name: str) -> str:
    suffix = Path(safe_name).suffix.lower()
    if suffix not in attachments.SUPPORTED_EXTENSIONS:
        suffix = ""
    safe_id = re.sub(r"[^A-Za-z0-9_-]+", "", str(attachment_id or ""))[:80]
    return f"fp-{int(issue_number)}-{safe_id or 'asset'}{suffix}"


def _filename_with_extension(
    filename: str,
    fallback: str,
    content_type: str,
) -> str:
    raw = str(filename or fallback or "github-image").replace("\\", "/").split("/")[-1]
    raw = raw.strip() or "github-image"
    extension = Path(raw).suffix.lower()
    if extension not in attachments.SUPPORTED_EXTENSIONS:
        fallback_extension = Path(str(fallback or "")).suffix.lower()
        if fallback_extension in attachments.SUPPORTED_EXTENSIONS:
            extension = fallback_extension
        else:
            media_type = str(content_type or "").split(";", 1)[0].strip().lower()
            extension = _CONTENT_TYPE_EXTENSIONS.get(media_type, "")
        if extension:
            raw = f"{raw}{extension}"
    return attachments.sanitize_filename(raw)


def _validate_download_host(url: str) -> None:
    try:
        parsed = urlsplit(str(url or ""))
        port = parsed.port
    except ValueError:
        parsed = None
        port = None
    host = (parsed.hostname or "").casefold() if parsed is not None else ""
    allowed = (
        host in _GITHUB_DOWNLOAD_HOSTS
        or host.endswith(".githubusercontent.com")
        or _GITHUB_RELEASE_ASSET_S3_RE.fullmatch(host) is not None
    )
    if (
        parsed is None
        or parsed.scheme != "https"
        or port not in {None, 443}
        or not allowed
    ):
        raise github_pr.GitHubError("GitHub 附件下载地址无效。", 502, "invalid_response")


class _GitHubReleaseAssets:
    def __init__(self, repo: str, token: str, client=None):
        owner, name = _split_repo(repo)
        self.info = {"owner": owner, "name": name, "full_name": f"{owner}/{name}"}
        self.path = github_pr._repo_path(self.info)
        self.token = token
        self._owns_client = client is None
        self.client = client or github_pr._make_client(token)
        self._release: dict | None = None
        self._assets: dict[str, dict] | None = None

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        params=None,
        payload=None,
        content=None,
        headers=None,
        follow_redirects=None,
    ):
        options: dict = {}
        if params is not None:
            options["params"] = params
        if payload is not None:
            options["json"] = payload
        if content is not None:
            options["content"] = content
        if headers is not None:
            options["headers"] = headers
        if follow_redirects is not None:
            options["follow_redirects"] = follow_redirects
        try:
            response = self.client.request(method, path, **options)
        except httpx.TimeoutException:
            raise github_pr.GitHubError(
                "GitHub 响应超时，请检查网络或代理后重试。", 504, "timeout",
            ) from None
        except httpx.HTTPError:
            raise github_pr.GitHubError(
                "无法连接 GitHub，请检查网络或代理设置。", 502, "network",
            ) from None
        if response.status_code >= 400:
            raise github_pr._response_error(response, self.token)
        if response.status_code == 204:
            return None
        try:
            return response.json()
        except ValueError:
            raise github_pr.GitHubError(
                "GitHub 返回了无法解析的响应。", 502, "invalid_response",
            ) from None

    def _request_bytes(self, method: str, path: str, *, headers=None):
        try:
            response = self.client.request(
                method,
                path,
                headers=headers,
                follow_redirects=True,
            )
        except httpx.TimeoutException:
            raise github_pr.GitHubError(
                "GitHub 响应超时，请检查网络或代理后重试。", 504, "timeout",
            ) from None
        except httpx.HTTPError:
            raise github_pr.GitHubError(
                "无法连接 GitHub，请检查网络或代理设置。", 502, "network",
            ) from None
        if response.status_code >= 400:
            raise github_pr._response_error(response, self.token)
        _validate_download_host(str(response.url))
        if len(response.content) > attachments.MAX_FILE_SIZE_BYTES:
            raise ValueError("GitHub 附件超过单文件大小上限，已跳过同步。")
        return response.content, str(response.headers.get("content-type") or "")

    def _ensure_release(self, *, create: bool = False) -> dict:
        if self._release is not None:
            return self._release
        tag_path = (
            f"{self.path}/releases/tags/{quote(RELEASE_TAG, safe='')}"
        )
        try:
            raw = self._request("GET", tag_path)
        except github_pr.GitHubError as error:
            if error.status_code != 404 or not create:
                raise
            payload = {
                "tag_name": RELEASE_TAG,
                "name": RELEASE_NAME,
                "body": RELEASE_BODY,
                "draft": False,
                "prerelease": False,
            }
            try:
                raw = self._request("POST", f"{self.path}/releases", payload=payload)
            except github_pr.GitHubError as create_error:
                if create_error.status_code in {409, 422}:
                    try:
                        raw = self._request("GET", tag_path)
                    except github_pr.GitHubError:
                        raise create_error
                else:
                    raise
        if not isinstance(raw, dict) or not raw.get("id"):
            raise github_pr.GitHubError(
                "GitHub 返回的附件 Release 信息无效。", 502, "invalid_response",
            )
        self._release = raw
        return raw

    def list_assets(
        self,
        *,
        refresh: bool = False,
        create: bool = False,
    ) -> dict[str, dict]:
        if self._assets is not None and not refresh:
            return self._assets
        release = self._ensure_release(create=create)
        release_id = release["id"]
        assets: dict[str, dict] = {}
        for page in range(1, MAX_RELEASE_PAGES + 1):
            batch = self._request(
                "GET",
                f"{self.path}/releases/{release_id}/assets",
                params={"per_page": 100, "page": page},
            )
            if not isinstance(batch, list):
                raise github_pr.GitHubError(
                    "GitHub 返回的附件列表无效。", 502, "invalid_response",
                )
            for item in batch:
                if isinstance(item, dict) and item.get("name"):
                    assets[str(item["name"])] = item
            if len(batch) < 100:
                break
        self._assets = assets
        return assets

    def find_asset_by_name(self, name: str, *, create: bool = False) -> dict | None:
        assets = self.list_assets(create=create)
        asset = assets.get(name)
        if asset is not None:
            return asset
        assets = self.list_assets(refresh=True, create=create)
        return assets.get(name)

    def upload_asset(self, name: str, content: bytes, mime_type: str) -> dict:
        release = self._ensure_release(create=True)
        release_id = release["id"]
        path = (
            f"https://uploads.github.com{self.path}/releases/{release_id}/assets"
        )
        try:
            raw = self._request(
                "POST",
                path,
                params={"name": name},
                content=content,
                headers={"Content-Type": mime_type or "application/octet-stream"},
            )
        except github_pr.GitHubError as error:
            if error.status_code == 422:
                existing = self.find_asset_by_name(name, create=True)
                if existing is not None:
                    return existing
            raise
        if not isinstance(raw, dict) or not raw.get("id"):
            raise github_pr.GitHubError(
                "GitHub 返回的附件上传结果无效。", 502, "invalid_response",
            )
        if self._assets is not None:
            self._assets[str(raw.get("name") or name)] = raw
        return raw

    def delete_asset(self, asset_id: str) -> None:
        if not asset_id:
            return
        try:
            self._request(
                "DELETE",
                f"{self.path}/releases/assets/{quote(str(asset_id), safe='')}",
            )
        except github_pr.GitHubError as error:
            if error.status_code != 404:
                raise
        if self._assets is not None:
            self._assets = {
                name: item
                for name, item in self._assets.items()
                if str(item.get("id") or "") != str(asset_id)
            }

    def download_asset(self, asset_id: str) -> tuple[bytes, str]:
        return self._request_bytes(
            "GET",
            f"{self.path}/releases/assets/{quote(str(asset_id), safe='')}",
            headers={"Accept": "application/octet-stream"},
        )

    def download_inline_image(self, url: str) -> tuple[bytes, str]:
        if not _is_github_inline_image(url):
            raise ValueError("不支持的 GitHub 图片地址。")
        return self._request_bytes("GET", url, headers={"Accept": "*/*"})

    def fetch_issue_body(self, number: int) -> str:
        raw = self._request("GET", f"{self.path}/issues/{int(number)}")
        if not isinstance(raw, dict):
            raise github_pr.GitHubError(
                "GitHub 返回的 Issue 信息无效。", 502, "invalid_response",
            )
        return raw.get("body") if isinstance(raw.get("body"), str) else ""

    def patch_issue_body(self, number: int, body: str) -> dict:
        raw = self._request(
            "PATCH",
            f"{self.path}/issues/{int(number)}",
            payload={"body": body},
        )
        if not isinstance(raw, dict):
            raise github_pr.GitHubError(
                "GitHub 返回的 Issue 信息无效。", 502, "invalid_response",
            )
        return raw


def fetch_issue_attachment_context(
    full_name: str,
    number: int,
    *,
    token: str,
    client=None,
) -> tuple[str, list[dict]]:
    """Read the current issue detail and attachment references without writing."""
    with _GitHubReleaseAssets(full_name, token, client=client) as assets:
        raw_body = assets.fetch_issue_body(number)
    return strip_managed_block(raw_body), extract_attachment_refs(raw_body, full_name)


def _card_identity(
    conn: sqlite3.Connection,
    repo_path: str,
    card: dict,
    remote: str,
) -> tuple[str, str, int, str]:
    requirement_id = str(card.get("id") or "").strip()
    full_name = str(card.get("github_repo") or "").strip()
    number = int(card.get("github_number") or 0)
    detail = str(card.get("detail") or "")
    if requirement_id:
        row = conn.execute(
            "SELECT detail,github_repo,github_number FROM requirement WHERE id=?",
            (requirement_id,),
        ).fetchone()
        if row is not None:
            if not detail:
                detail = str(row["detail"] or "")
            if not full_name:
                full_name = str(row["github_repo"] or "")
            if number <= 0:
                number = int(row["github_number"] or 0)
    if not full_name and repo_path:
        try:
            base = git_tree._repo(repo_path)
            parsed = github_pr.parse_github_remote(
                git_tree._remote_url(base, remote or "upstream")
            )
            if parsed:
                full_name = parsed["full_name"]
        except (github_pr.GitHubError, git_tree.GitError):
            pass
    return requirement_id, full_name, number, detail


def _mark_error(
    conn: sqlite3.Connection,
    requirement_id: str,
    attachment_id: str,
    message: str,
) -> None:
    if requirement_id and attachment_id:
        requirement_attachments.update_remote_state(
            conn,
            requirement_id,
            attachment_id,
            sync_status="error",
            sync_error=message,
        )


def _download_ref(
    assets: _GitHubReleaseAssets,
    ref: dict,
) -> dict:
    if ref.get("source") == "managed":
        asset = assets.find_asset_by_name(str(ref.get("remote_name") or ""))
        if asset is None:
            raise github_pr.GitHubError(
                f"GitHub 附件「{ref.get('filename') or ref.get('remote_name')}」不存在。",
                404,
                "not_found",
            )
        content, content_type = assets.download_asset(str(asset["id"]))
        default_filename = str(asset.get("name") or ref.get("remote_name") or "附件")
        return {
            "content": content,
            "content_type": content_type,
            "filename": _filename_with_extension(
                str(ref.get("filename") or ""),
                default_filename,
                content_type,
            ),
            "remote_id": str(asset["id"]),
            "remote_name": str(asset.get("name") or ref.get("remote_name") or ""),
            "remote_url": _release_url(
                assets.info["full_name"],
                str(asset.get("name") or ref.get("remote_name") or ""),
            ),
            "remote_kind": "release-asset",
            "source": "github",
        }
    if ref.get("source") == "inline":
        content, content_type = assets.download_inline_image(str(ref.get("url") or ""))
        return {
            "content": content,
            "content_type": content_type,
            "filename": _filename_with_extension(
                str(ref.get("filename") or ""),
                "",
                content_type,
            ),
            "remote_id": "",
            "remote_name": "",
            "remote_url": str(ref.get("url") or ""),
            "remote_kind": "inline-image",
            "source": "github-inline",
        }
    raise ValueError("不支持的 GitHub 附件类型。")


def sync_issue_attachments(
    conn: sqlite3.Connection,
    repo_path: str,
    card: dict,
    *,
    remote: str = "upstream",
    upload_pending: bool = False,
    known_refs: list[dict] | None = None,
    client=None,
) -> dict:
    """Reconcile local attachments with a GitHub issue's managed attachments."""
    summary = {
        "uploaded": 0,
        "downloaded": 0,
        "removed": 0,
        "failed": 0,
        "errors": [],
    }
    requirement_id, full_name, number, detail = _card_identity(
        conn, repo_path, card, remote,
    )
    if not requirement_id or not full_name or number <= 0:
        return summary

    local_records = requirement_attachments.list_records_for_requirement(
        conn, requirement_id,
    )
    refs: list[dict] | None
    if "attachment_refs" in card and isinstance(card.get("attachment_refs"), list):
        refs = list(card["attachment_refs"])
    elif known_refs is not None:
        refs = list(known_refs)
    else:
        refs = None

    pending = [
        record for record in local_records
        if upload_pending
        and not record.get("remote_url")
        and record.get("source") != "github-inline"
    ]
    body_retry = any(
        record.get("remote_kind") == "release-asset"
        and record.get("remote_url")
        and record.get("sync_status") in {"pending", "error"}
        for record in local_records
    )
    unresolved_refs = []
    if refs:
        by_name = {
            str(record.get("remote_name") or ""): record
            for record in local_records
            if record.get("remote_name")
        }
        by_url = {
            str(record.get("remote_url") or ""): record
            for record in local_records
            if record.get("remote_url")
        }
        for ref in refs:
            existing = (
                by_name.get(str(ref.get("remote_name") or ""))
                if ref.get("source") == "managed"
                else by_url.get(str(ref.get("url") or ""))
            )
            if existing is None or requirement_attachments.content_path(existing) is None:
                unresolved_refs.append(ref)

    needs_client = bool(
        pending
        or unresolved_refs
        or (upload_pending and (refs is None or body_retry))
    )
    if not needs_client:
        if refs is not None:
            summary["removed"] = _remove_stale_remote_records(
                conn,
                requirement_id,
                local_records,
                refs,
            )
        return summary

    try:
        sqlite_runtime.release_write_transaction(conn, "同步 GitHub 需求附件")
        token = github_pr._read_connection(conn)
        assets = _GitHubReleaseAssets(full_name, token, client=client)
    except (github_pr.GitHubError, ValueError) as error:
        message = str(error) or error.__class__.__name__
        for record in pending:
            _mark_error(conn, requirement_id, str(record["id"]), message)
        summary["failed"] += len(pending) or 1
        summary["errors"].append({"filename": "", "message": message})
        return summary

    patch_failed = False
    try:
        remote_body: str | None = None
        if refs is None and upload_pending:
            try:
                remote_body = assets.fetch_issue_body(number)
                refs = extract_attachment_refs(remote_body, full_name)
            except (github_pr.GitHubError, ValueError) as error:
                message = str(error) or error.__class__.__name__
                for record in pending:
                    _mark_error(conn, requirement_id, str(record["id"]), message)
                summary["failed"] += len(pending) or 1
                summary["errors"].append({"filename": "", "message": message})
                return summary

        # Download already-shared attachments before rewriting the body so a
        # collaborator's newly uploaded files are never dropped.
        if refs:
            summary, local_records = _download_refs(
                conn,
                requirement_id,
                full_name,
                assets,
                refs,
                local_records,
                summary,
            )
        if refs is not None:
            summary["removed"] += _remove_stale_remote_records(
                conn,
                requirement_id,
                local_records,
                refs,
            )
            local_records = requirement_attachments.list_records_for_requirement(
                conn, requirement_id,
            )

        uploaded_ids: list[str] = []
        if pending:
            for record in pending:
                attachment_id = str(record.get("id") or "")
                path = requirement_attachments.content_path(record)
                if path is None:
                    message = "本地附件文件不存在或不可读取。"
                    _mark_error(conn, requirement_id, attachment_id, message)
                    summary["failed"] += 1
                    summary["errors"].append({
                        "filename": str(record.get("filename") or ""),
                        "message": message,
                    })
                    continue
                try:
                    content = path.read_bytes()
                    asset_name = _asset_name(
                        number,
                        attachment_id,
                        str(record.get("safe_name") or path.name),
                    )
                    asset = assets.upload_asset(
                        asset_name,
                        content,
                        str(record.get("mime_type") or "application/octet-stream"),
                    )
                    actual_name = str(asset.get("name") or asset_name)
                    remote_url = _release_url(full_name, actual_name)
                    requirement_attachments.update_remote_state(
                        conn,
                        requirement_id,
                        attachment_id,
                        source="github",
                        remote_kind="release-asset",
                        remote_repo=full_name,
                        remote_id=str(asset.get("id") or ""),
                        remote_name=actual_name,
                        remote_url=remote_url,
                        sync_status="pending",
                        sync_error="",
                    )
                    uploaded_ids.append(attachment_id)
                    summary["uploaded"] += 1
                except (github_pr.GitHubError, ValueError, OSError) as error:
                    message = str(error) or error.__class__.__name__
                    _mark_error(conn, requirement_id, attachment_id, message)
                    summary["failed"] += 1
                    summary["errors"].append({
                        "filename": str(record.get("filename") or ""),
                        "message": message,
                    })

        local_records = requirement_attachments.list_records_for_requirement(
            conn, requirement_id,
        )
        if upload_pending:
            local_names = [
                str(record.get("remote_name") or "")
                for record in local_records
                if record.get("remote_kind") == "release-asset"
                and record.get("remote_url")
            ]
            current_names = [
                str(ref.get("remote_name") or "")
                for ref in (refs or [])
                if ref.get("source") == "managed"
            ]
            if uploaded_ids or current_names != local_names:
                patch_detail = (
                    strip_managed_block(remote_body)
                    if remote_body is not None
                    else detail
                )
                body = render_issue_body(
                    patch_detail,
                    local_records,
                    repo=full_name,
                    extra_refs=refs or [],
                )
                try:
                    assets.patch_issue_body(number, body)
                    refs = extract_attachment_refs(body, full_name)
                    managed_names = {
                        str(ref.get("remote_name") or "")
                        for ref in refs
                        if ref.get("source") == "managed"
                    }
                    for record in local_records:
                        if (
                            record.get("remote_name") in managed_names
                            and (
                                record.get("sync_status") != "synced"
                                or record.get("sync_error")
                            )
                        ):
                            requirement_attachments.update_remote_state(
                                conn,
                                requirement_id,
                                str(record["id"]),
                                sync_status="synced",
                                sync_error="",
                            )
                except github_pr.GitHubError as error:
                    message = str(error) or error.__class__.__name__
                    for attachment_id in uploaded_ids:
                        _mark_error(conn, requirement_id, attachment_id, message)
                    summary["failed"] += max(1, len(uploaded_ids))
                    summary["errors"].append({"filename": "", "message": message})
                    patch_failed = True

        if refs is not None and not patch_failed:
            local_records = requirement_attachments.list_records_for_requirement(
                conn, requirement_id,
            )
            summary["removed"] += _remove_stale_remote_records(
                conn,
                requirement_id,
                local_records,
                refs,
            )
    finally:
        assets.close()
    return summary


def _download_refs(
    conn: sqlite3.Connection,
    requirement_id: str,
    full_name: str,
    assets: _GitHubReleaseAssets,
    refs: list[dict],
    local_records: list[dict],
    summary: dict,
) -> tuple[dict, list[dict]]:
    by_name = {
        str(record.get("remote_name") or ""): record
        for record in local_records
        if record.get("remote_name")
    }
    by_url = {
        str(record.get("remote_url") or ""): record
        for record in local_records
        if record.get("remote_url")
    }
    for ref in refs:
        if ref.get("source") == "managed":
            existing = by_name.get(str(ref.get("remote_name") or ""))
        else:
            existing = by_url.get(str(ref.get("url") or ""))
        if existing is not None and requirement_attachments.content_path(existing):
            if existing.get("sync_status") != "synced" or existing.get("sync_error"):
                requirement_attachments.update_remote_state(
                    conn,
                    requirement_id,
                    str(existing["id"]),
                    sync_status="synced",
                    sync_error="",
                )
            continue
        try:
            downloaded = _download_ref(assets, ref)
            validated = requirement_attachments.validate_file(
                downloaded["filename"],
                downloaded["content"],
            )
            if (
                existing is None
                and requirement_attachments.count_for_requirement(conn, requirement_id)
                >= requirement_attachments.MAX_ATTACHMENTS_PER_REQUIREMENT
            ):
                raise ValueError(
                    f"每条需求最多保留 {requirement_attachments.MAX_ATTACHMENTS_PER_REQUIREMENT} 个附件，"
                    "已跳过多余的 GitHub 附件。"
                )
            record = requirement_attachments.upsert_remote_record(
                conn,
                requirement_id,
                validated,
                downloaded["content"],
                source=downloaded["source"],
                remote_kind=downloaded["remote_kind"],
                remote_repo=full_name,
                remote_id=downloaded["remote_id"],
                remote_name=downloaded["remote_name"],
                remote_url=downloaded["remote_url"],
            )
            summary["downloaded"] += 1
            if record.get("remote_name"):
                by_name[str(record["remote_name"])] = record
            if record.get("remote_url"):
                by_url[str(record["remote_url"])] = record
        except (github_pr.GitHubError, ValueError, OSError) as error:
            message = str(error) or error.__class__.__name__
            if existing is not None:
                _mark_error(conn, requirement_id, str(existing["id"]), message)
            summary["failed"] += 1
            summary["errors"].append({
                "filename": str(ref.get("filename") or ref.get("remote_name") or ""),
                "message": message,
            })
    return summary, requirement_attachments.list_records_for_requirement(
        conn, requirement_id,
    )


def _remove_stale_remote_records(
    conn: sqlite3.Connection,
    requirement_id: str,
    local_records: list[dict],
    refs: list[dict],
) -> int:
    keep_names = {
        str(ref.get("remote_name") or "")
        for ref in refs
        if ref.get("source") == "managed"
    }
    keep_urls = {
        str(ref.get("url") or "")
        for ref in refs
        if ref.get("source") == "inline"
    }
    removed = 0
    for record in local_records:
        source = str(record.get("source") or "")
        remote_kind = str(record.get("remote_kind") or "")
        remote_name = str(record.get("remote_name") or "")
        remote_url = str(record.get("remote_url") or "")
        if str(record.get("sync_status") or "") in {"pending", "error"}:
            continue
        if source == "github" and remote_kind == "release-asset":
            if not remote_name or remote_name in keep_names:
                continue
        elif source == "github-inline" or remote_kind == "inline-image":
            if not remote_url or remote_url in keep_urls:
                continue
        else:
            continue
        record_id = str(record.get("id") or "")
        requirement_attachments.delete_record(conn, requirement_id, record_id)
        requirement_attachments.remove_file(record)
        removed += 1
    return removed


def delete_remote_attachment(
    conn: sqlite3.Connection,
    repo_path: str,
    card: dict,
    record: dict,
    *,
    remote: str = "upstream",
    client=None,
) -> None:
    """Remove a FlowPilot-managed attachment from GitHub before local deletion."""
    if str(record.get("source") or "") == "github-inline":
        raise InlineAttachmentError(
            "该图片直接写入 GitHub Issue 正文，请到 GitHub 中移除。"
        )
    if record.get("remote_kind") != "release-asset" or not record.get("remote_url"):
        return

    requirement_id, full_name, number, _ = _card_identity(
        conn, repo_path, card, remote,
    )
    if not requirement_id or not full_name or number <= 0:
        raise ValueError("这条需求没有关联 GitHub Issue，无法删除远端附件。")

    sqlite_runtime.release_write_transaction(conn, "删除 GitHub 需求附件")
    token = github_pr._read_connection(conn)
    with _GitHubReleaseAssets(full_name, token, client=client) as assets:
        current_body = assets.fetch_issue_body(number)
        current_refs = extract_attachment_refs(current_body, full_name)
        asset_id = str(record.get("remote_id") or "")
        if not asset_id:
            remote_name = str(record.get("remote_name") or "")
            asset = assets.find_asset_by_name(remote_name) if remote_name else None
            asset_id = str(asset.get("id") or "") if asset else ""
        deleted_name = str(record.get("remote_name") or "")
        extra_refs = [
            ref for ref in current_refs
            if ref.get("source") != "managed"
            or str(ref.get("remote_name") or "") != deleted_name
        ]
        body = render_issue_body(
            strip_managed_block(current_body),
            [],
            repo=full_name,
            extra_refs=extra_refs,
        )
        assets.patch_issue_body(number, body)
        if asset_id:
            assets.delete_asset(asset_id)
