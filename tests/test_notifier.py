"""Tests for the notification system."""

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from scrapalarm.config import GlobalConfig, NotificationConfig
from scrapalarm.notifier import (
    ConsoleNotification,
    DesktopNotification,
    DiscordWebhookNotification,
    EmailNotification,
    LogNotification,
    NtfyNotification,
    WebhookNotification,
    get_channel,
    send_notifications,
    send_test_notification,
)
from scrapalarm.scraper import ScrapeResult


@pytest.fixture
def sample_result():
    return ScrapeResult(
        watcher_name="test-watcher",
        url="https://example.com",
        timestamp=datetime(2024, 6, 15, 14, 30),
        success=True,
        matched=True,
        content_hash="abc123",
        matched_content=["Nuit du Volley – Édition Naruto"],
    )


@pytest.fixture
def sample_result_new_items():
    return ScrapeResult(
        watcher_name="test-watcher",
        url="https://example.com",
        timestamp=datetime(2024, 6, 15, 14, 30),
        success=True,
        matched=True,
        new_items=["Nuit du Volley – Édition Naruto", "Samedi du Volley"],
    )


@pytest.fixture
def global_config():
    return GlobalConfig(
        notifications={
            "default": NotificationConfig(type="log", enabled=True),
            "console": NotificationConfig(type="console", enabled=True),
            "disabled": NotificationConfig(type="log", enabled=False),
        }
    )


class TestChannelRegistry:
    def test_get_known_channels(self):
        for name in ["desktop", "apprise", "webhook", "log", "console", "email", "discord", "ntfy"]:
            channel = get_channel(name)
            assert channel is not None

    def test_get_unknown_channel_raises(self):
        with pytest.raises(ValueError, match="Unknown notification type"):
            get_channel("nonexistent")


class TestLogNotification:
    def test_send(self, sample_result):
        channel = LogNotification()
        config = NotificationConfig(type="log")
        result = channel.send(sample_result, config)
        assert result is True


class TestConsoleNotification:
    def test_send(self, sample_result):
        channel = ConsoleNotification()
        config = NotificationConfig(type="console")
        result = channel.send(sample_result, config)
        assert result is True

    def test_send_with_new_items(self, sample_result_new_items):
        channel = ConsoleNotification()
        config = NotificationConfig(type="console")
        result = channel.send(sample_result_new_items, config)
        assert result is True


class TestDesktopNotification:
    @patch("subprocess.run")
    def test_send_linux(self, mock_run, sample_result):
        with patch("scrapalarm.notifier.sys") as mock_sys:
            mock_sys.platform = "linux"
            channel = DesktopNotification()
            config = NotificationConfig(type="desktop", params={"urgency": "critical"})
            result = channel.send(sample_result, config)
            assert result is True
            mock_run.assert_called_once()

    @patch("subprocess.run", side_effect=FileNotFoundError("notify-send not found"))
    def test_send_failure(self, mock_run, sample_result):
        with patch("scrapalarm.notifier.sys") as mock_sys:
            mock_sys.platform = "linux"
            channel = DesktopNotification()
            config = NotificationConfig(type="desktop")
            result = channel.send(sample_result, config)
            assert result is False


class TestEmailNotification:
    @patch("smtplib.SMTP")
    def test_send_email(self, mock_smtp_class, sample_result):
        mock_smtp = MagicMock()
        mock_smtp_class.return_value.__enter__ = MagicMock(return_value=mock_smtp)
        mock_smtp_class.return_value.__exit__ = MagicMock(return_value=False)

        channel = EmailNotification()
        config = NotificationConfig(
            type="email",
            params={
                "smtp_host": "smtp.gmail.com",
                "smtp_port": 587,
                "smtp_user": "test@gmail.com",
                "smtp_password": "password123",
                "from_addr": "test@gmail.com",
                "to_addrs": ["dest@gmail.com"],
                "use_tls": True,
            },
        )
        result = channel.send(sample_result, config)
        assert result is True

    def test_send_email_missing_params(self, sample_result):
        channel = EmailNotification()
        config = NotificationConfig(type="email", params={})
        result = channel.send(sample_result, config)
        assert result is False


class TestDiscordWebhookNotification:
    @patch("scrapalarm.notifier.req.post")
    def test_send_discord(self, mock_post, sample_result):
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        channel = DiscordWebhookNotification()
        config = NotificationConfig(
            type="discord",
            params={
                "webhook_url": "https://discord.com/api/webhooks/123/abc",
                "username": "TestBot",
            },
        )
        result = channel.send(sample_result, config)
        assert result is True
        mock_post.assert_called_once()

        # Verify the payload structure
        call_kwargs = mock_post.call_args
        payload = call_kwargs.kwargs.get("json") or call_kwargs[1].get("json")
        assert payload["username"] == "TestBot"
        assert len(payload["embeds"]) == 1

    def test_send_discord_missing_url(self, sample_result):
        channel = DiscordWebhookNotification()
        config = NotificationConfig(type="discord", params={})
        result = channel.send(sample_result, config)
        assert result is False

    @patch("scrapalarm.notifier.req.post")
    def test_send_discord_with_mentions(self, mock_post, sample_result_new_items):
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        channel = DiscordWebhookNotification()
        config = NotificationConfig(
            type="discord",
            params={
                "webhook_url": "https://discord.com/api/webhooks/123/abc",
                "mention_user": "456789",
                "mention_role": "111222",
            },
        )
        result = channel.send(sample_result_new_items, config)
        assert result is True

        payload = mock_post.call_args.kwargs.get("json") or mock_post.call_args[1].get("json")
        assert "<@&111222>" in payload["content"]
        assert "<@456789>" in payload["content"]


class TestNtfyNotification:
    @patch("scrapalarm.notifier.req.post")
    def test_send_ntfy(self, mock_post, sample_result):
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        channel = NtfyNotification()
        config = NotificationConfig(
            type="ntfy",
            params={"topic": "test_topic"},
        )
        result = channel.send(sample_result, config)
        assert result is True
        mock_post.assert_called_once()

        # Verify URL and headers
        call_args = mock_post.call_args
        assert call_args.args[0] == "https://ntfy.sh/test_topic"
        assert call_args.kwargs["headers"]["Priority"] == "4"
        assert "Title" in call_args.kwargs["headers"]

        # Verify title is latin-1 safe (no emojis in HTTP headers)
        title = call_args.kwargs["headers"]["Title"]
        title.encode("latin-1")  # Must not raise UnicodeEncodeError

    @patch("scrapalarm.notifier.req.post")
    def test_send_ntfy_custom_server(self, mock_post, sample_result):
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        channel = NtfyNotification()
        config = NotificationConfig(
            type="ntfy",
            params={
                "topic": "my_topic",
                "server": "https://ntfy.example.com",
                "priority": "5",
                "tags": "rotating_light",
                "token": "tk_secret123",
            },
        )
        result = channel.send(sample_result, config)
        assert result is True

        call_args = mock_post.call_args
        assert call_args.args[0] == "https://ntfy.example.com/my_topic"
        assert call_args.kwargs["headers"]["Authorization"] == "Bearer tk_secret123"
        assert call_args.kwargs["headers"]["Priority"] == "5"
        assert call_args.kwargs["headers"]["Tags"] == "rotating_light"

    def test_send_ntfy_missing_topic(self, sample_result):
        channel = NtfyNotification()
        config = NotificationConfig(type="ntfy", params={})
        result = channel.send(sample_result, config)
        assert result is False

    @patch("scrapalarm.notifier.req.post", side_effect=Exception("Connection error"))
    def test_send_ntfy_failure(self, mock_post, sample_result):
        channel = NtfyNotification()
        config = NotificationConfig(
            type="ntfy",
            params={"topic": "test_topic"},
        )
        result = channel.send(sample_result, config)
        assert result is False


class TestSendNotifications:
    def test_sends_to_enabled_channels(self, sample_result, global_config):
        results = send_notifications(sample_result, ["default", "console"], global_config)
        assert results["default"] is True
        assert results["console"] is True

    def test_skips_disabled_channels(self, sample_result, global_config):
        results = send_notifications(sample_result, ["disabled"], global_config)
        assert results["disabled"] is False

    def test_handles_missing_channel(self, sample_result, global_config):
        results = send_notifications(sample_result, ["nonexistent"], global_config)
        assert results["nonexistent"] is False

    def test_empty_notifications(self, sample_result, global_config):
        results = send_notifications(sample_result, [], global_config)
        assert results == {}


class TestTestNotification:
    def test_log_notification_test(self, global_config):
        success = send_test_notification("default", global_config)
        assert success is True

    def test_missing_channel(self, global_config):
        success = send_test_notification("nonexistent", global_config)
        assert success is False

    def test_send_test_creates_result(self):
        channel = LogNotification()
        config = NotificationConfig(type="log")
        result = channel.send_test(config)
        assert result is True
