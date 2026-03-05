"""Notification system supporting multiple channels (desktop, email, Discord, Apprise, etc.)."""

from __future__ import annotations

import logging
import smtplib
import subprocess
import sys
from abc import ABC, abstractmethod
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any

import requests as req

from scrapalarm.config import NotificationConfig, GlobalConfig
from scrapalarm.scraper import ScrapeResult

logger = logging.getLogger("scrapalarm.notifier")


def _format_body(result: ScrapeResult) -> str:
    """Build a clear, concise notification body from a ScrapeResult."""
    parts: list[str] = []
    if result.new_items:
        count = len(result.new_items)
        parts.append(f"{count} nouveau(x) élément(s) détecté(s):")
        for item in result.new_items[:8]:
            parts.append(f"  • {item[:120]}")
        if count > 8:
            parts.append(f"  … et {count - 8} autre(s)")
    elif result.matched_content:
        count = len(result.matched_content)
        parts.append(f"{count} élément(s) détecté(s):")
        for c in result.matched_content[:8]:
            parts.append(f"  • {c[:120]}")
        if count > 8:
            parts.append(f"  … et {count - 8} autre(s)")
    else:
        parts.append("Changement détecté sur la page surveillée.")
    return "\n".join(parts)


def _format_html_body(result: ScrapeResult) -> str:
    """Build a rich HTML notification body for emails."""
    items = result.new_items or result.matched_content or []
    count = len(items)
    label = f"{count} nouveau(x) élément(s)" if result.new_items else f"{count} élément(s) détecté(s)"

    items_html = ""
    for item in items[:10]:
        items_html += f"<li style='padding:4px 0;'>{item[:200]}</li>"
    if count > 10:
        items_html += f"<li style='padding:4px 0; color:#95a5a6;'>… et {count - 10} autre(s)</li>"

    return f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
        <div style="background: #e74c3c; color: white; padding: 16px 24px; border-radius: 8px 8px 0 0;">
            <h2 style="margin:0;">🔔 ScrapAlarm — {result.watcher_name}</h2>
        </div>
        <div style="background: #f8f9fa; padding: 24px; border: 1px solid #dee2e6; border-top: none; border-radius: 0 0 8px 8px;">
            <p><strong>Watcher:</strong> {result.watcher_name}</p>
            <p><strong>Date:</strong> {result.timestamp.strftime('%d/%m/%Y à %H:%M:%S')}</p>
            <hr style="border: none; border-top: 1px solid #dee2e6;">
            <h3 style="color: #27ae60;">{label}:</h3>
            <ul style="list-style: none; padding-left: 0;">
                {items_html}
            </ul>
            <hr style="border: none; border-top: 1px solid #dee2e6;">
            <p style="color: #95a5a6; font-size: 12px;">
                ScrapAlarm — Surveillance web automatisée
            </p>
        </div>
    </div>
    """


class NotificationChannel(ABC):
    """Base class for notification channels."""

    @abstractmethod
    def send(self, result: ScrapeResult, config: NotificationConfig) -> bool:
        """Send a notification. Returns True on success."""

    def send_test(self, config: NotificationConfig) -> bool:
        """Send a test notification to verify configuration."""
        test_result = ScrapeResult(
            watcher_name="TEST",
            url="https://example.com",
            timestamp=datetime.now(),
            success=True,
            matched=True,
            matched_content=["Ceci est un test de notification ScrapAlarm"],
        )
        return self.send(test_result, config)


class DesktopNotification(NotificationChannel):
    """Desktop notification using notify-send (Linux) or osascript (macOS)."""

    def send(self, result: ScrapeResult, config: NotificationConfig) -> bool:
        title = f"ScrapAlarm — {result.watcher_name}"
        body = _format_body(result)

        urgency = config.params.get("urgency", "critical")
        icon = config.params.get("icon", "dialog-warning")
        timeout_ms = config.params.get("timeout_ms", 30000)

        try:
            if sys.platform == "linux":
                subprocess.run(
                    [
                        "notify-send",
                        "--urgency", urgency,
                        "--icon", icon,
                        "-t", str(timeout_ms),
                        title,
                        body,
                    ],
                    check=True,
                    capture_output=True,
                )
            elif sys.platform == "darwin":
                subprocess.run(
                    [
                        "osascript", "-e",
                        f'display notification "{body}" with title "{title}"',
                    ],
                    check=True,
                    capture_output=True,
                )
            else:
                logger.warning("Desktop notifications not supported on %s", sys.platform)
                return False

            logger.info("Desktop notification sent for '%s'", result.watcher_name)
            return True
        except Exception as e:
            logger.error("Desktop notification failed: %s", e)
            return False


class EmailNotification(NotificationChannel):
    """Send notification via SMTP email.

    Required params:
        smtp_host: SMTP server (e.g. "smtp.gmail.com")
        smtp_port: SMTP port (e.g. 587 for TLS)
        smtp_user: Email login
        smtp_password: Email password or app-specific password
        from_addr: Sender email
        to_addrs: List of recipient emails

    Optional params:
        use_tls: Whether to use TLS (default True)
    """

    def send(self, result: ScrapeResult, config: NotificationConfig) -> bool:
        smtp_host = config.params.get("smtp_host", "")
        smtp_port = int(config.params.get("smtp_port", 587))
        smtp_user = config.params.get("smtp_user", "")
        smtp_password = config.params.get("smtp_password", "")
        from_addr = config.params.get("from_addr", smtp_user)
        to_addrs = config.params.get("to_addrs", [])
        use_tls = config.params.get("use_tls", True)

        if not all([smtp_host, smtp_user, smtp_password, to_addrs]):
            logger.error("Email notification requires smtp_host, smtp_user, smtp_password, to_addrs")
            return False

        if isinstance(to_addrs, str):
            to_addrs = [to_addrs]

        subject = f"ScrapAlarm — {result.watcher_name} — Alerte détectée"
        html_body = _format_html_body(result)
        text_body = _format_body(result)

        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = from_addr
        msg["To"] = ", ".join(to_addrs)
        msg.attach(MIMEText(text_body, "plain", "utf-8"))
        msg.attach(MIMEText(html_body, "html", "utf-8"))

        try:
            with smtplib.SMTP(smtp_host, smtp_port) as server:
                if use_tls:
                    server.starttls()
                server.login(smtp_user, smtp_password)
                server.sendmail(from_addr, to_addrs, msg.as_string())

            logger.info("Email notification sent for '%s' to %s", result.watcher_name, to_addrs)
            return True
        except Exception as e:
            logger.error("Email notification failed: %s", e)
            return False


class DiscordWebhookNotification(NotificationChannel):
    """Send notification via Discord webhook.

    Required params:
        webhook_url: Discord webhook URL
            (e.g. "https://discord.com/api/webhooks/XXXX/YYYY")

    Optional params:
        username: Bot display name (default "ScrapAlarm")
        avatar_url: Bot avatar URL
        mention_role: Role ID to mention (e.g. "123456789")
        mention_user: User ID to mention (e.g. "987654321")
    """

    def send(self, result: ScrapeResult, config: NotificationConfig) -> bool:
        webhook_url = config.params.get("webhook_url", "")
        if not webhook_url:
            logger.error("Discord notification requires 'webhook_url' parameter")
            return False

        username = config.params.get("username", "ScrapAlarm")
        avatar_url = config.params.get("avatar_url", "")

        items = result.new_items or result.matched_content or []
        count = len(items)
        label = f"🆕 {count} nouveau(x) élément(s)" if result.new_items else f"✔ {count} élément(s) détecté(s)"

        items_text = "\n".join(f"• {item[:200]}" for item in items[:8])
        if count > 8:
            items_text += f"\n… et {count - 8} autre(s)"

        # Build Discord embed
        embed = {
            "title": f"🔔 {result.watcher_name}",
            "color": 0xE74C3C,  # Red
            "fields": [
                {"name": label, "value": items_text or "Changement détecté", "inline": False},
            ],
            "footer": {"text": "ScrapAlarm"},
            "timestamp": result.timestamp.isoformat(),
        }

        # Optional mentions
        content = ""
        mention_role = config.params.get("mention_role")
        mention_user = config.params.get("mention_user")
        if mention_role:
            content += f"<@&{mention_role}> "
        if mention_user:
            content += f"<@{mention_user}> "

        payload: dict[str, Any] = {
            "username": username,
            "embeds": [embed],
        }
        if content:
            payload["content"] = content.strip()
        if avatar_url:
            payload["avatar_url"] = avatar_url

        try:
            resp = req.post(webhook_url, json=payload, timeout=15)
            resp.raise_for_status()
            logger.info("Discord notification sent for '%s'", result.watcher_name)
            return True
        except Exception as e:
            logger.error("Discord notification failed: %s", e)
            return False


class AppriseNotification(NotificationChannel):
    """Notification via Apprise (80+ services: email, telegram, discord, slack, etc.).

    Configure with 'urls' parameter containing Apprise-compatible service URLs.

    Examples:
        Telegram:  tgram://BOT_TOKEN/CHAT_ID
        Discord:   discord://WEBHOOK_ID/WEBHOOK_TOKEN
        Slack:     slack://TOKEN_A/TOKEN_B/TOKEN_C/#CHANNEL
        WhatsApp:  whatsapp://ACCOUNT_SID:AUTH_TOKEN@FROM_PHONE/TO_PHONE
        Pushover:  pover://USER_KEY@API_TOKEN
        Gotify:    gotify://HOSTNAME/TOKEN
        Email:     mailto://USER:PASS@SMTP_HOST?to=DEST
    """

    def send(self, result: ScrapeResult, config: NotificationConfig) -> bool:
        try:
            import apprise
        except ImportError:
            logger.error("Apprise not installed. Run: pip install apprise")
            return False

        urls = config.params.get("urls", [])
        if not urls:
            logger.error("Apprise notification requires 'urls' parameter")
            return False

        title = f"ScrapAlarm — {result.watcher_name}"
        items = result.new_items or result.matched_content or []
        count = len(items)
        if result.new_items:
            body_parts = [f"**{count} nouveau(x) élément(s) détecté(s):**"]
        elif result.matched_content:
            body_parts = [f"**{count} élément(s) détecté(s):**"]
        else:
            body_parts = ["**Changement détecté sur la page surveillée.**"]
        for item in items[:8]:
            body_parts.append(f"  • {item[:150]}")
        if count > 8:
            body_parts.append(f"  … et {count - 8} autre(s)")
        body = "\n".join(body_parts)

        ap = apprise.Apprise()
        for url in urls:
            ap.add(url)

        try:
            success = ap.notify(title=title, body=body, notify_type=apprise.NotifyType.WARNING)
            if success:
                logger.info("Apprise notification sent for '%s'", result.watcher_name)
            else:
                logger.error("Apprise notification failed for '%s'", result.watcher_name)
            return success
        except Exception as e:
            logger.error("Apprise notification error: %s", e)
            return False


class WebhookNotification(NotificationChannel):
    """Send notification via HTTP webhook (POST JSON)."""

    def send(self, result: ScrapeResult, config: NotificationConfig) -> bool:
        webhook_url = config.params.get("url", "")
        if not webhook_url:
            logger.error("Webhook notification requires 'url' parameter")
            return False

        payload = {
            "event": "scrapalarm_match",
            "watcher": result.watcher_name,
            "url": result.url,
            "timestamp": result.timestamp.isoformat(),
            "matched_content": result.matched_content,
            "new_items": result.new_items,
        }
        extra = config.params.get("extra_payload", {})
        payload.update(extra)

        headers = config.params.get("headers", {"Content-Type": "application/json"})

        try:
            resp = req.post(webhook_url, json=payload, headers=headers, timeout=15)
            resp.raise_for_status()
            logger.info("Webhook notification sent for '%s'", result.watcher_name)
            return True
        except Exception as e:
            logger.error("Webhook notification failed: %s", e)
            return False


class NtfyNotification(NotificationChannel):
    """Send push notification via ntfy.sh (or self-hosted ntfy).

    ntfy is a simple HTTP-based pub-sub notification service.
    Install the ntfy app on your phone, subscribe to your topic, done.

    Required params:
        topic: ntfy topic/channel name (e.g. "scrapalarm_vincheetah")

    Optional params:
        server: ntfy server URL (default "https://ntfy.sh")
        priority: Message priority 1-5 (default 4 = high)
        tags: Comma-separated tags/emojis (default "bell,warning")
        click_url: URL opened when tapping the notification
        token: Access token for private/protected topics
    """

    def send(self, result: ScrapeResult, config: NotificationConfig) -> bool:
        topic = config.params.get("topic", "")
        if not topic:
            logger.error("ntfy notification requires 'topic' parameter")
            return False

        server = config.params.get("server", "https://ntfy.sh").rstrip("/")
        priority = str(config.params.get("priority", "4"))
        tags = config.params.get("tags", "bell,warning")
        click_url = config.params.get("click_url", result.url)
        token = config.params.get("token", "")

        title = f"ScrapAlarm - {result.watcher_name}"
        body = _format_body(result)

        headers: dict[str, str] = {
            "Title": title,
            "Priority": priority,
            "Tags": tags,
            "Click": click_url,
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"

        url = f"{server}/{topic}"

        try:
            resp = req.post(url, data=body.encode("utf-8"), headers=headers, timeout=15)
            resp.raise_for_status()
            logger.info("ntfy notification sent for '%s' to topic '%s'", result.watcher_name, topic)
            return True
        except Exception as e:
            logger.error("ntfy notification failed: %s", e)
            return False


class LogNotification(NotificationChannel):
    """Log the notification (always available, good for testing)."""

    def send(self, result: ScrapeResult, config: NotificationConfig) -> bool:
        items = result.new_items or result.matched_content or []
        count = len(items)
        items_str = ", ".join(items[:5])
        if count > 5:
            items_str += f" … (+{count - 5})"
        label = "nouveau(x)" if result.new_items else "détecté(s)"
        logger.info(
            "📢 ALERTE [%s] — %d élément(s) %s: %s",
            result.watcher_name, count, label, items_str,
        )
        return True


class ConsoleNotification(NotificationChannel):
    """Print rich notification to console."""

    def send(self, result: ScrapeResult, config: NotificationConfig) -> bool:
        try:
            from rich.console import Console
            from rich.panel import Panel
            from rich.table import Table
            from rich.text import Text

            console = Console()

            items = result.new_items or result.matched_content or []
            count = len(items)
            label = f"🆕 {count} nouveau(x)" if result.new_items else f"✔ {count} détecté(s)"

            table = Table.grid(padding=(0, 2))
            table.add_column(style="dim", width=14)
            table.add_column()
            table.add_row("Watcher", f"[bold]{result.watcher_name}[/]")
            table.add_row("Date", result.timestamp.strftime("%d/%m/%Y %H:%M:%S"))

            if items:
                items_text = "\n".join(f"  [green]•[/] {item[:150]}" for item in items[:8])
                if count > 8:
                    items_text += f"\n  [dim]… et {count - 8} autre(s)[/]"
                table.add_row(label, items_text)

            console.print(Panel(
                table,
                title=f"[bold red]🔔 ScrapAlarm — {result.watcher_name}[/]",
                border_style="red",
                padding=(1, 2),
            ))
            return True
        except ImportError:
            print(f"[ALERTE] {result.watcher_name}: {result.matched_content}")
            return True


# ─── Registry ────────────────────────────────────────────────────

CHANNELS: dict[str, type[NotificationChannel]] = {
    "desktop": DesktopNotification,
    "email": EmailNotification,
    "discord": DiscordWebhookNotification,
    "ntfy": NtfyNotification,
    "apprise": AppriseNotification,
    "webhook": WebhookNotification,
    "log": LogNotification,
    "console": ConsoleNotification,
}


def get_channel(name: str) -> NotificationChannel:
    """Get a notification channel by type name."""
    if name not in CHANNELS:
        raise ValueError(f"Unknown notification type '{name}'. Available: {', '.join(CHANNELS.keys())}")
    return CHANNELS[name]()


def send_notifications(
    result: ScrapeResult,
    watcher_notif_names: list[str],
    global_config: GlobalConfig,
) -> dict[str, bool]:
    """Send notifications through all configured channels for a watcher."""
    results: dict[str, bool] = {}

    for notif_name in watcher_notif_names:
        notif_config = global_config.notifications.get(notif_name)
        if notif_config is None:
            logger.warning("Notification channel '%s' not found in config", notif_name)
            results[notif_name] = False
            continue

        if not notif_config.enabled:
            logger.debug("Notification channel '%s' is disabled", notif_name)
            results[notif_name] = False
            continue

        try:
            channel = get_channel(notif_config.type)
            results[notif_name] = channel.send(result, notif_config)
        except Exception as e:
            logger.error("Error sending notification '%s': %s", notif_name, e)
            results[notif_name] = False

    return results


def send_test_notification(notif_name: str, global_config: GlobalConfig) -> bool:
    """Send a test notification through a specific channel."""
    notif_config = global_config.notifications.get(notif_name)
    if notif_config is None:
        logger.error("Notification channel '%s' not found", notif_name)
        return False

    channel = get_channel(notif_config.type)
    return channel.send_test(notif_config)
