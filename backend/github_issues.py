"""GitHub Issues backed shared requirement pool."""

from __future__ import annotations

import hashlib
import re
from urllib.parse import quote

import github_pr
import git_tree


STATE_LABELS = {
    "doing": "fp:doing",
    "ready": "fp:ready",
}
PRIORITY_LABELS = {value: f"priority:{value}" for value in ("high", "medium", "low")}
LABEL_PRIORITIES = {label.casefold(): value for value, label in PRIORITY_LABELS.items()}
CONTROL_PREFIXES = ("fp:", "priority:")
LABEL_COLORS = {
    "fp:doing": "1f6feb",
    "fp:review": "d29922",
    "fp:ready": "8250df",
    "priority:high": "cf222e",
    "priority:medium": "57606a",
    "priority:low": "8c959f",
}
MAX_PAGES = 20
MAX_TAGS = 10
MAX_TAG_LENGTH = 30


def repo_info(repo_path, remote="upstream"):
    remote = str(remote or "upstream")
    if remote not in ("upstream", "origin"):
        raise github_pr.GitHubError("不支持的 GitHub 远端，请选择 upstream 或 origin。", 422, "invalid_remote")
    base = git_tree._repo(repo_path)
    info = github_pr.parse_github_remote(git_tree._remote_url(base, remote))
    if not info:
        raise github_pr.GitHubError(
            f"当前仓库没有指向 GitHub 的 {remote} 远端。请先配置该远端或切换 Issue 仓库后再使用 GitHub 需求池。",
            409, "remote_required",
        )
    return {
        **info,
        "remote": remote,
        "default_branch": github_pr._default_branch(base, remote),
    }


def _issue_repo_info(repo_path, card, remote="upstream"):
    full_name = str(card.get("github_repo") or "").strip()
    parts = full_name.split("/")
    if len(parts) == 2 and all(part.strip() for part in parts):
        owner, name = parts[0].strip(), parts[1].strip()
        return {
            "owner": owner,
            "name": name,
            "full_name": f"{owner}/{name}",
            "html_url": f"https://github.com/{owner}/{name}",
            "remote": remote,
            "default_branch": "",
        }
    return repo_info(repo_path, remote)


def issue_id(full_name, number):
    digest = hashlib.sha1(f"{str(full_name).casefold()}#{int(number)}".encode("utf-8")).hexdigest()
    return "gh" + digest[:12]


def _label_names(raw):
    names = []
    for item in raw.get("labels") or []:
        name = item.get("name") if isinstance(item, dict) else item
        if isinstance(name, str) and name.strip() and name.strip() not in names:
            names.append(name.strip())
    return names


def _first_assignee(raw):
    for item in raw.get("assignees") or []:
        login = item.get("login") if isinstance(item, dict) else item
        if isinstance(login, str) and login.strip():
            return login.strip()
    return ""


def _form_value(body, label):
    match = re.search(rf"^###\s*{re.escape(label)}[^\n]*\n+\s*([^\n#]+)", body, re.MULTILINE)
    return match.group(1).strip() if match else ""


def _priority(labels, body):
    for label in labels:
        if label.casefold() in LABEL_PRIORITIES:
            return LABEL_PRIORITIES[label.casefold()]
    value = _form_value(body, "优先级").casefold()
    if value in {"高", "紧急", "high", "urgent"}:
        return "high"
    if value in {"低", "low"}:
        return "low"
    return "medium"


def _status(state, labels, assignee):
    if state == "closed":
        return "done"
    if not assignee:
        return "backlog"
    folded = {label.casefold() for label in labels}
    if "fp:review" in folded:
        return "ready"
    for candidate in ("ready", "doing"):
        if STATE_LABELS[candidate].casefold() in folded:
            return candidate
    return "doing"


def normalize_issue(raw, full_name):
    """Map one GitHub issue payload to the local requirement card fields."""
    number = int(raw.get("number") or 0)
    labels = _label_names(raw)
    body = raw.get("body") if isinstance(raw.get("body"), str) else ""
    assignee = _first_assignee(raw)
    tags = []
    for label in labels:
        folded = label.casefold()
        if folded.startswith(CONTROL_PREFIXES):
            continue
        if len(label) <= MAX_TAG_LENGTH and label not in tags:
            tags.append(label)
    return {
        "id": issue_id(full_name, number),
        "source": "github",
        "github_repo": full_name,
        "github_number": number,
        "github_url": str(raw.get("html_url") or ""),
        "github_updated_at": str(raw.get("updated_at") or ""),
        "title": str(raw.get("title") or ""),
        "detail": body,
        "status": _status(str(raw.get("state") or "open"), labels, assignee),
        "priority": _priority(labels, body),
        "assignee": assignee[:80],
        "tags": tags[:MAX_TAGS],
        "created": str(raw.get("created_at") or ""),
        "updated": str(raw.get("updated_at") or ""),
    }


def issue_payload(card):
    """Build the GitHub issue write payload from a requirement card."""
    status = card.get("status") or "backlog"
    assignee = str(card.get("assignee") or "").strip()
    labels = [PRIORITY_LABELS.get(card.get("priority"), PRIORITY_LABELS["medium"])]
    if status in STATE_LABELS:
        labels.insert(0, STATE_LABELS[status])
    for tag in card.get("tags") or []:
        name = str(tag).strip()
        if name and name not in labels and not name.casefold().startswith(CONTROL_PREFIXES):
            labels.append(name)
    return {
        "title": str(card.get("title") or "").strip(),
        "body": str(card.get("detail") or ""),
        "labels": labels,
        "state": "closed" if status == "done" else "open",
        "assignees": [assignee] if assignee and status != "backlog" else [],
    }


def _ensure_labels(client, token, info, names):
    if not names:
        return
    raw = github_pr._request_json(
        client, "GET", f"{github_pr._repo_path(info)}/labels", token,
        params={"per_page": 100},
    )
    existing = {item.get("name") for item in raw if isinstance(item, dict)} if isinstance(raw, list) else set()
    for name in names:
        if name in existing:
            continue
        try:
            github_pr._request_json(
                client, "POST", f"{github_pr._repo_path(info)}/labels", token,
                payload={"name": name, "color": LABEL_COLORS.get(name, "ededed")},
            )
        except github_pr.GitHubError as error:
            if error.code not in {"validation", "request_failed"}:
                raise


def _connection(conn):
    token = github_pr._read_connection(conn)
    row = conn.execute("SELECT login FROM github_connection WHERE id=1").fetchone()
    login = str(row["login"] or "").strip() if row else ""
    return token, login


def current_login(conn):
    token, login = _connection(conn)
    if not login:
        raise github_pr.GitHubError("GitHub 账号信息不完整，请重新连接 GitHub。", 409, "reconnect")
    return login


def pull_issues(conn, repo_path, remote="upstream"):
    token, _ = _connection(conn)
    info = repo_info(repo_path, remote)
    cards = []
    with github_pr._make_client(token) as client:
        for page in range(1, MAX_PAGES + 1):
            batch = github_pr._request_json(
                client, "GET", f"{github_pr._repo_path(info)}/issues", token,
                params={"state": "all", "page": page, "per_page": 100,
                        "sort": "updated", "direction": "desc"},
            )
            if not isinstance(batch, list):
                break
            for item in batch:
                if isinstance(item, dict) and "pull_request" not in item:
                    cards.append(normalize_issue(item, info["full_name"]))
            if len(batch) < 100:
                break
    return {"repository": info, "issues": cards}


def pull_issue(conn, repo_path, card, remote="upstream"):
    """Fetch the latest remote state of one linked GitHub Issue."""
    token, _ = _connection(conn)
    info = _issue_repo_info(repo_path, card, remote)
    number = int(card.get("github_number") or 0)
    if number <= 0:
        raise github_pr.GitHubError("这条需求没有关联 GitHub Issue。", 409, "not_linked")
    with github_pr._make_client(token) as client:
        raw = github_pr._request_json(
            client, "GET", f"{github_pr._repo_path(info)}/issues/{number}", token,
        )
    return normalize_issue(raw, info["full_name"])


def create_issue(conn, repo_path, card, remote="upstream"):
    token, _ = _connection(conn)
    info = repo_info(repo_path, remote)
    payload = issue_payload(card)
    with github_pr._make_client(token) as client:
        _ensure_labels(client, token, info, payload["labels"])
        raw = github_pr._request_json(
            client, "POST", f"{github_pr._repo_path(info)}/issues", token, payload=payload,
        )
    return normalize_issue(raw, info["full_name"])


def update_issue(conn, repo_path, card, remote="upstream"):
    token, _ = _connection(conn)
    info = _issue_repo_info(repo_path, card, remote)
    number = int(card.get("github_number") or 0)
    if number <= 0:
        raise github_pr.GitHubError("这条需求没有关联 GitHub Issue。", 409, "not_linked")
    payload = issue_payload(card)
    with github_pr._make_client(token) as client:
        _ensure_labels(client, token, info, payload["labels"])
        raw = github_pr._request_json(
            client, "PATCH", f"{github_pr._repo_path(info)}/issues/{number}", token,
            payload=payload,
        )
    return normalize_issue(raw, info["full_name"])


def delete_issue(conn, repo_path, card, remote="upstream"):
    token, _ = _connection(conn)
    info = _issue_repo_info(repo_path, card, remote)
    number = int(card.get("github_number") or 0)
    if number <= 0:
        raise github_pr.GitHubError("这条需求没有关联 GitHub Issue。", 409, "not_linked")
    with github_pr._make_client(token) as client:
        issue = github_pr._request_json(
            client, "GET", f"{github_pr._repo_path(info)}/issues/{number}", token,
        )
        if not isinstance(issue, dict):
            raise github_pr.GitHubError("GitHub 返回的 Issue 信息无效。", 502, "invalid_response")
        if issue.get("pull_request"):
            raise github_pr.GitHubError("这是一个 Pull Request，不是可删除的 Issue。", 409, "not_issue")
        node_id = str(issue.get("node_id") or "").strip()
        if not node_id:
            raise github_pr.GitHubError("GitHub 没有返回这个 Issue 的节点编号。", 502, "invalid_response")
        result = github_pr._request_json(
            client, "POST", "/graphql", token,
            payload={
                "query": (
                    "mutation($issueId: ID!) { "
                    "deleteIssue(input: {issueId: $issueId}) { clientMutationId } "
                    "}"
                ),
                "variables": {"issueId": node_id},
            },
        )
    errors = result.get("errors") if isinstance(result, dict) else None
    if errors:
        first = errors[0] if isinstance(errors, list) and errors else errors
        message = str(first.get("message") if isinstance(first, dict) else first)
        lowered = message.casefold()
        if "admin" in lowered or "permission" in lowered or "forbidden" in lowered:
            raise github_pr.GitHubError(
                "当前 GitHub 账号没有删除这个 Issue 的管理员权限。", 403, "forbidden",
            )
        if "could not resolve" in lowered or "not found" in lowered:
            raise github_pr.GitHubError("GitHub 上找不到这个 Issue，可能已被删除。", 404, "not_found")
        raise github_pr.GitHubError(f"GitHub 拒绝删除这个 Issue：{message}", 422, "delete_failed")
    return {"deleted": True, "github_number": number}
