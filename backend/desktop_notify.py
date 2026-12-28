import base64
import logging
import os
import subprocess
import sys
import threading
from xml.sax.saxutils import escape

logger = logging.getLogger("flowpilot.desktop_notify")

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_lock = threading.Lock()


def is_enabled() -> bool:
    val = os.environ.get("FLOWPILOT_DESKTOP_NOTIFY")
    if val is not None:
        val_lower = val.strip().lower()
        if val_lower in ("0", "false", "off", "no"):
            return False
        if val_lower in ("1", "true", "on", "yes"):
            return True
    if "PYTEST_CURRENT_TEST" in os.environ:
        return False
    return sys.platform == "win32"


def format_main_agent_notification(
    requirement_title: str,
    run_status: str,
    *,
    summary: str = "",
    deliverables: list[dict] | None = None,
) -> tuple[str, str, str]:
    status_map = {
        "completed": ("主 Agent 已完成", "info"),
        "failed": ("主 Agent 执行失败", "error"),
        "timeout": ("主 Agent 执行超时", "error"),
        "cancelled": ("主 Agent 已取消", "warning"),
        "blocked": ("主 Agent 执行已中断", "warning"),
    }
    status_title, level = status_map.get(run_status, ("主 Agent 已结束", "info"))

    req_title = (requirement_title or "未命名需求").strip()
    title = f"{status_title} · {req_title[:48]}"

    body_parts = []
    if summary:
        clean_summary = summary.replace("\r", " ").replace("\n", " ")
        # strip common markdown formatting characters simply
        for ch in ("#", "*", "`", "_", ">", "-"):
            clean_summary = clean_summary.replace(ch, "")
        clean_summary = " ".join(clean_summary.split())
        if len(clean_summary) > 100:
            clean_summary = clean_summary[:100] + "..."
        body_parts.append(clean_summary)

    if deliverables:
        names = []
        for d in deliverables[:2]:
            if isinstance(d, dict) and "name" in d:
                names.append(str(d["name"]))
            elif isinstance(d, str):
                names.append(d)
        if names:
            body_parts.append(f"交付产物 {len(deliverables)} 项：{', '.join(names)}")

    body = "\n".join(body_parts) if body_parts else status_title
    return title, body, level


def send_notification(
    title: str,
    body: str,
    *,
    level: str = "info",
    agent_id: str = "",
) -> bool:
    if not is_enabled():
        return False

    if os.environ.get("FLOWPILOT_DESKTOP_BRIDGE") == "1":
        try:
            b64_title = base64.b64encode(title.encode("utf-8")).decode("ascii")
            b64_body = base64.b64encode(body.encode("utf-8")).decode("ascii")
            b64_agent = base64.b64encode(agent_id.encode("utf-8")).decode("ascii")
            line = f"FLOWPILOT_NOTIFY:{b64_title}\t{b64_body}\t{level}\t{b64_agent}\n"
            with _lock:
                sys.__stdout__.write(line)
                sys.__stdout__.flush()
            return True
        except Exception:
            logger.exception("Failed to write notification to stdout bridge")
            return False

    def _run_toast():
        try:
            ps_title = title.replace("'", "''")
            ps_body = body.replace("'", "''")
            ps_script = f"""
$ErrorActionPreference = 'Stop'
try {{
    [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
    $template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
    $xml = [xml]$template.GetXml()
    $xml.GetElementsByTagName('text')[0].AppendChild($xml.CreateTextNode('{ps_title}')) > $null
    $xml.GetElementsByTagName('text')[1].AppendChild($xml.CreateTextNode('{ps_body}')) > $null
    $toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
    $notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('FlowPilot')
    $notifier.Show($toast)
}} catch {{
    Add-Type -AssemblyName System.Windows.Forms
    $icon = [System.Windows.Forms.ToolTipIcon]::Info
    if ('{level}' -eq 'error') {{ $icon = [System.Windows.Forms.ToolTipIcon]::Error }}
    elseif ('{level}' -eq 'warning') {{ $icon = [System.Windows.Forms.ToolTipIcon]::Warning }}
    $notify = [System.Windows.Forms.NotifyIcon]::new()
    $notify.Icon = [System.Drawing.SystemIcons]::Application
    $notify.Visible = $true
    $notify.ShowBalloonTip(8000, '{ps_title}', '{ps_body}', $icon)
    Start-Sleep -Seconds 9
    $notify.Dispose()
}}
"""
            encoded = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", encoded],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception:
            logger.exception("Background notification failed")

    try:
        threading.Thread(target=_run_toast, daemon=True).start()
        return True
    except Exception:
        return False


def notify_main_agent_finished(
    requirement_title: str,
    run_status: str,
    *,
    summary: str = "",
    deliverables: list[dict] | None = None,
    agent_id: str = "",
) -> bool:
    title, body, level = format_main_agent_notification(
        requirement_title, run_status, summary=summary, deliverables=deliverables
    )
    return send_notification(title, body, level=level, agent_id=agent_id)
