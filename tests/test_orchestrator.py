"""Tests for the orchestrator."""

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from scrapalarm.config import GlobalConfig, NotificationConfig, WatcherConfig
from scrapalarm.orchestrator import check_watcher
from scrapalarm.scraper import ScrapeResult


@pytest.fixture(autouse=True)
def clean_state(tmp_path):
    """Use temporary files for state during tests."""
    state_file = tmp_path / "state.json"
    history_file = tmp_path / "history.jsonl"

    with (
        patch("scrapalarm.state.STATE_FILE", state_file),
        patch("scrapalarm.state.HISTORY_FILE", history_file),
        patch("scrapalarm.orchestrator.append_history"),
        patch("scrapalarm.orchestrator.get_pending_items", return_value=[]),
        patch("scrapalarm.orchestrator.has_pending_items", return_value=False),
    ):
        yield


@pytest.fixture
def global_config():
    return GlobalConfig(
        notifications={
            "log": NotificationConfig(type="log", enabled=True),
        },
        user_agents=["TestAgent/1.0"],
    )


@pytest.fixture
def watcher():
    return WatcherConfig(
        name="test-watcher",
        url="https://example.com",
        strategy="keyword",
        params={"keywords": ["hello"], "keyword_mode": "any"},
        notifications=["log"],
    )


class TestCheckWatcher:
    def test_first_check_no_notify(self, watcher, global_config):
        """First check should save baseline, not notify (unless notify_on_first_check)."""
        result = ScrapeResult(
            watcher_name="test-watcher",
            url="https://example.com",
            timestamp=datetime.now(),
            success=True,
            matched=True,
            content_hash="hash1",
            matched_content=["hello world"],
        )

        with (
            patch("scrapalarm.orchestrator.scrape", return_value=result),
            patch("scrapalarm.orchestrator.send_notifications") as mock_notify,
            patch("scrapalarm.orchestrator.update_watcher_state"),
            patch("scrapalarm.orchestrator.is_first_check", return_value=True),
            patch("scrapalarm.orchestrator.has_content_changed", return_value=True),
        ):
            check_watcher(watcher, global_config)
            mock_notify.assert_not_called()

    def test_content_changed_notifies(self, watcher, global_config):
        """When content changes on subsequent check, should notify."""
        result = ScrapeResult(
            watcher_name="test-watcher",
            url="https://example.com",
            timestamp=datetime.now(),
            success=True,
            matched=True,
            content_hash="hash2",
            matched_content=["hello world"],
        )

        with (
            patch("scrapalarm.orchestrator.scrape", return_value=result),
            patch("scrapalarm.orchestrator.send_notifications", return_value={"log": True}) as mock_notify,
            patch("scrapalarm.orchestrator.update_watcher_state"),
            patch("scrapalarm.orchestrator.is_first_check", return_value=False),
            patch("scrapalarm.orchestrator.has_content_changed", return_value=True),
        ):
            check_watcher(watcher, global_config)
            mock_notify.assert_called_once()

    def test_no_match_no_notify(self, watcher, global_config):
        """When no match found, should not notify."""
        result = ScrapeResult(
            watcher_name="test-watcher",
            url="https://example.com",
            timestamp=datetime.now(),
            success=True,
            matched=False,
            content_hash="hash1",
        )

        with (
            patch("scrapalarm.orchestrator.scrape", return_value=result),
            patch("scrapalarm.orchestrator.send_notifications") as mock_notify,
            patch("scrapalarm.orchestrator.update_watcher_state"),
            patch("scrapalarm.orchestrator.is_first_check", return_value=False),
            patch("scrapalarm.orchestrator.has_content_changed", return_value=False),
        ):
            check_watcher(watcher, global_config)
            mock_notify.assert_not_called()

    def test_failed_scrape(self, watcher, global_config):
        """When scrape fails, should not notify."""
        result = ScrapeResult(
            watcher_name="test-watcher",
            url="https://example.com",
            timestamp=datetime.now(),
            success=False,
            matched=False,
            error="Connection timeout",
        )

        with (
            patch("scrapalarm.orchestrator.scrape", return_value=result),
            patch("scrapalarm.orchestrator.send_notifications") as mock_notify,
            patch("scrapalarm.orchestrator.update_watcher_state"),
        ):
            check_watcher(watcher, global_config)
            mock_notify.assert_not_called()

    def test_content_change_strategy(self, global_config):
        """Content change strategy should notify on hash change (not first check)."""
        watcher = WatcherConfig(
            name="change-watcher",
            url="https://example.com",
            strategy="content_change",
            notifications=["log"],
        )

        result = ScrapeResult(
            watcher_name="change-watcher",
            url="https://example.com",
            timestamp=datetime.now(),
            success=True,
            matched=True,
            content_hash="new_hash",
            matched_content=["Content length: 500 chars"],
        )

        with (
            patch("scrapalarm.orchestrator.scrape", return_value=result),
            patch("scrapalarm.orchestrator.send_notifications", return_value={"log": True}) as mock_notify,
            patch("scrapalarm.orchestrator.update_watcher_state"),
            patch("scrapalarm.orchestrator.is_first_check", return_value=False),
            patch("scrapalarm.orchestrator.has_content_changed", return_value=True),
        ):
            check_watcher(watcher, global_config)
            mock_notify.assert_called_once()

    def test_new_items_first_check_no_notify(self, global_config):
        """new_items strategy: first check saves baseline, no notify."""
        watcher = WatcherConfig(
            name="new-items-watcher",
            url="https://example.com",
            strategy="new_items",
            params={"css_selector": "h3 a"},
            notifications=["log"],
        )

        result = ScrapeResult(
            watcher_name="new-items-watcher",
            url="https://example.com",
            timestamp=datetime.now(),
            success=True,
            matched=True,
            content_hash="hash1",
            matched_content=["Item A", "Item B"],
            all_items=["/a||Item A", "/b||Item B"],
        )

        with (
            patch("scrapalarm.orchestrator.scrape", return_value=result),
            patch("scrapalarm.orchestrator.send_notifications") as mock_notify,
            patch("scrapalarm.orchestrator.update_watcher_state"),
            patch("scrapalarm.orchestrator.is_first_check", return_value=True),
        ):
            check_watcher(watcher, global_config)
            mock_notify.assert_not_called()

    def test_new_items_detects_new(self, global_config):
        """new_items strategy: notifies when genuinely new items found."""
        watcher = WatcherConfig(
            name="new-items-watcher",
            url="https://example.com",
            strategy="new_items",
            params={"css_selector": "h3 a"},
            notifications=["log"],
        )

        result = ScrapeResult(
            watcher_name="new-items-watcher",
            url="https://example.com",
            timestamp=datetime.now(),
            success=True,
            matched=True,
            content_hash="hash2",
            matched_content=["Item A", "Item B", "Item C"],
            all_items=["/a||Item A", "/b||Item B", "/c||Item C"],
        )

        with (
            patch("scrapalarm.orchestrator.scrape", return_value=result),
            patch("scrapalarm.orchestrator.send_notifications", return_value={"log": True}) as mock_notify,
            patch("scrapalarm.orchestrator.update_watcher_state"),
            patch("scrapalarm.orchestrator.is_first_check", return_value=False),
            patch("scrapalarm.orchestrator.find_new_items", return_value=["/c||Item C"]),
        ):
            r = check_watcher(watcher, global_config)
            mock_notify.assert_called_once()
            assert r.new_items == ["Item C"]

    def test_new_items_no_change_no_notify(self, global_config):
        """new_items strategy: no new items means no notification."""
        watcher = WatcherConfig(
            name="new-items-watcher",
            url="https://example.com",
            strategy="new_items",
            params={"css_selector": "h3 a"},
            notifications=["log"],
        )

        result = ScrapeResult(
            watcher_name="new-items-watcher",
            url="https://example.com",
            timestamp=datetime.now(),
            success=True,
            matched=True,
            content_hash="hash1",
            matched_content=["Item A"],
            all_items=["/a||Item A"],
        )

        with (
            patch("scrapalarm.orchestrator.scrape", return_value=result),
            patch("scrapalarm.orchestrator.send_notifications") as mock_notify,
            patch("scrapalarm.orchestrator.update_watcher_state"),
            patch("scrapalarm.orchestrator.is_first_check", return_value=False),
            patch("scrapalarm.orchestrator.find_new_items", return_value=[]),
        ):
            check_watcher(watcher, global_config)
            mock_notify.assert_not_called()


class TestPendingItemsReNotification:
    """Test that pending items trigger re-notification."""

    def test_pending_items_re_notify(self, global_config):
        """When pending items exist and no new items, should re-notify for pending."""
        watcher = WatcherConfig(
            name="new-items-watcher",
            url="https://example.com",
            strategy="new_items",
            params={"css_selector": "h3 a"},
            notifications=["log"],
        )

        result = ScrapeResult(
            watcher_name="new-items-watcher",
            url="https://example.com",
            timestamp=datetime.now(),
            success=True,
            matched=True,
            content_hash="hash1",
            matched_content=["Item A"],
            all_items=["/a||Item A"],
        )

        with (
            patch("scrapalarm.orchestrator.scrape", return_value=result),
            patch("scrapalarm.orchestrator.send_notifications", return_value={"log": True}) as mock_notify,
            patch("scrapalarm.orchestrator.update_watcher_state"),
            patch("scrapalarm.orchestrator.is_first_check", return_value=False),
            patch("scrapalarm.orchestrator.find_new_items", return_value=[]),
            patch("scrapalarm.orchestrator.get_pending_items", return_value=["/a||Item A"]),
        ):
            r = check_watcher(watcher, global_config)
            mock_notify.assert_called_once()
            assert r.new_items == ["Item A"]

    def test_no_pending_no_new_no_notify(self, global_config):
        """When no pending and no new items, should not notify."""
        watcher = WatcherConfig(
            name="new-items-watcher",
            url="https://example.com",
            strategy="new_items",
            params={"css_selector": "h3 a"},
            notifications=["log"],
        )

        result = ScrapeResult(
            watcher_name="new-items-watcher",
            url="https://example.com",
            timestamp=datetime.now(),
            success=True,
            matched=True,
            content_hash="hash1",
            matched_content=["Item A"],
            all_items=["/a||Item A"],
        )

        with (
            patch("scrapalarm.orchestrator.scrape", return_value=result),
            patch("scrapalarm.orchestrator.send_notifications") as mock_notify,
            patch("scrapalarm.orchestrator.update_watcher_state"),
            patch("scrapalarm.orchestrator.is_first_check", return_value=False),
            patch("scrapalarm.orchestrator.find_new_items", return_value=[]),
            patch("scrapalarm.orchestrator.get_pending_items", return_value=[]),
        ):
            check_watcher(watcher, global_config)
            mock_notify.assert_not_called()
