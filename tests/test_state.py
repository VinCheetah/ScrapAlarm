"""Tests for state management."""

import json
import tempfile
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from scrapalarm.scraper import ScrapeResult
from scrapalarm.state import (
    _load_state,
    _save_state,
    acknowledge_items,
    append_history,
    clear_history,
    clear_state,
    find_new_items,
    get_history,
    get_known_items,
    get_pending_items,
    get_watcher_state,
    has_content_changed,
    has_pending_items,
    is_first_check,
    remove_items_from_state,
    update_watcher_state,
    HISTORY_FILE,
    STATE_FILE,
)


@pytest.fixture(autouse=True)
def clean_state(tmp_path):
    """Use temporary files for state during tests."""
    state_file = tmp_path / "state.json"
    history_file = tmp_path / "history.jsonl"

    with (
        patch("scrapalarm.state.STATE_FILE", state_file),
        patch("scrapalarm.state.HISTORY_FILE", history_file),
    ):
        yield


@pytest.fixture
def sample_result():
    return ScrapeResult(
        watcher_name="test-watcher",
        url="https://example.com",
        timestamp=datetime(2024, 6, 15, 14, 30),
        success=True,
        matched=True,
        content_hash="abc123def456",
        matched_content=["Found something"],
    )


class TestState:
    def test_first_check(self):
        assert is_first_check("new-watcher") is True

    def test_update_and_get_state(self, sample_result):
        update_watcher_state("test-watcher", sample_result)
        state = get_watcher_state("test-watcher")
        assert state is not None
        assert state["last_hash"] == "abc123def456"
        assert state["last_matched"] is True

    def test_is_not_first_check_after_update(self, sample_result):
        update_watcher_state("test-watcher", sample_result)
        assert is_first_check("test-watcher") is False

    def test_content_changed_first_time(self):
        assert has_content_changed("new-watcher", "hash1") is True

    def test_content_changed_same_hash(self, sample_result):
        update_watcher_state("test-watcher", sample_result)
        assert has_content_changed("test-watcher", "abc123def456") is False

    def test_content_changed_different_hash(self, sample_result):
        update_watcher_state("test-watcher", sample_result)
        assert has_content_changed("test-watcher", "different_hash") is True

    def test_content_changed_none_hash(self):
        assert has_content_changed("watcher", None) is False

    def test_clear_state_specific(self, sample_result):
        update_watcher_state("test-watcher", sample_result)
        clear_state("test-watcher")
        assert get_watcher_state("test-watcher") is None

    def test_clear_state_all(self, sample_result):
        update_watcher_state("test-watcher", sample_result)
        update_watcher_state("other-watcher", sample_result)
        clear_state()
        assert get_watcher_state("test-watcher") is None
        assert get_watcher_state("other-watcher") is None


class TestKnownItems:
    def test_no_known_items_initially(self):
        assert get_known_items("new-watcher") == set()

    def test_known_items_after_first_update(self):
        """First update should add all items to known_items (baseline)."""
        result = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 14, 30),
            success=True,
            matched=True,
            all_items=["/a||Item A", "/b||Item B"],
        )
        update_watcher_state("test", result)
        known = get_known_items("test")
        assert known == {"/a||Item A", "/b||Item B"}

    def test_new_items_go_to_pending(self):
        """On subsequent updates, new items go to pending, not known."""
        # First check — baseline
        r1 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 14, 30),
            success=True,
            matched=True,
            all_items=["/a||A", "/b||B"],
        )
        update_watcher_state("test", r1)

        # Second check — new item C
        r2 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 15, 0),
            success=True,
            matched=True,
            all_items=["/a||A", "/b||B", "/c||C"],
        )
        update_watcher_state("test", r2)

        known = get_known_items("test")
        pending = get_pending_items("test")

        # C should be in pending, NOT in known
        assert "/a||A" in known
        assert "/b||B" in known
        assert "/c||C" not in known
        assert "/c||C" in pending

    def test_find_new_items_first_check(self):
        """First check returns empty (baseline)."""
        new = find_new_items("never-seen", ["/a||A", "/b||B"])
        assert new == []

    def test_find_new_items_detects_new(self):
        r1 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 14, 30),
            success=True,
            matched=True,
            all_items=["/a||A", "/b||B"],
        )
        update_watcher_state("test", r1)

        new = find_new_items("test", ["/a||A", "/b||B", "/c||C"])
        assert new == ["/c||C"]

    def test_find_new_items_excludes_pending(self):
        """Items already pending should not be reported as new again."""
        r1 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 14, 30),
            success=True,
            matched=True,
            all_items=["/a||A", "/b||B"],
        )
        update_watcher_state("test", r1)

        # Add C as pending
        r2 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 15, 0),
            success=True,
            matched=True,
            all_items=["/a||A", "/b||B", "/c||C"],
        )
        update_watcher_state("test", r2)

        # C is now pending, shouldn't appear as new
        new = find_new_items("test", ["/a||A", "/b||B", "/c||C"])
        assert "/c||C" not in new

    def test_find_new_items_no_change(self):
        r1 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 14, 30),
            success=True,
            matched=True,
            all_items=["/a||A", "/b||B"],
        )
        update_watcher_state("test", r1)
        new = find_new_items("test", ["/a||A", "/b||B"])
        assert new == []


class TestPendingItems:
    def test_no_pending_initially(self):
        assert get_pending_items("new-watcher") == []
        assert has_pending_items("new-watcher") is False

    def test_pending_items_created(self):
        """When new items appear on subsequent check, they go to pending."""
        r1 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 14, 30),
            success=True,
            matched=True,
            all_items=["/a||A"],
        )
        update_watcher_state("test", r1)

        r2 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 15, 0),
            success=True,
            matched=True,
            all_items=["/a||A", "/b||B", "/c||C"],
        )
        update_watcher_state("test", r2)

        pending = get_pending_items("test")
        assert "/b||B" in pending
        assert "/c||C" in pending
        assert has_pending_items("test") is True

    def test_acknowledge_items(self):
        """Acknowledging moves pending to known."""
        r1 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 14, 30),
            success=True,
            matched=True,
            all_items=["/a||A"],
        )
        update_watcher_state("test", r1)

        r2 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 15, 0),
            success=True,
            matched=True,
            all_items=["/a||A", "/b||B"],
        )
        update_watcher_state("test", r2)

        # Acknowledge
        acknowledged = acknowledge_items("test")
        assert "/b||B" in acknowledged

        # After ack: pending should be empty, known should include B
        assert get_pending_items("test") == []
        assert has_pending_items("test") is False
        known = get_known_items("test")
        assert "/b||B" in known

    def test_acknowledge_empty(self):
        """Acknowledging when nothing is pending returns empty."""
        r1 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 14, 30),
            success=True,
            matched=True,
            all_items=["/a||A"],
        )
        update_watcher_state("test", r1)
        acknowledged = acknowledge_items("test")
        assert acknowledged == []

    def test_pending_not_duplicated(self):
        """Same item shouldn't be added to pending twice."""
        r1 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 14, 30),
            success=True,
            matched=True,
            all_items=["/a||A"],
        )
        update_watcher_state("test", r1)

        # Add B as pending
        r2 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 15, 0),
            success=True,
            matched=True,
            all_items=["/a||A", "/b||B"],
        )
        update_watcher_state("test", r2)

        # Repeat the check — /b should NOT be duplicated in pending
        r3 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 15, 30),
            success=True,
            matched=True,
            all_items=["/a||A", "/b||B"],
        )
        update_watcher_state("test", r3)

        pending = get_pending_items("test")
        assert pending.count("/b||B") == 1


class TestSimulateNewItems:
    def test_remove_items_by_count(self):
        """Remove N items from known_items to simulate new items."""
        r1 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 14, 30),
            success=True,
            matched=True,
            all_items=["/a||A", "/b||B", "/c||C", "/d||D"],
        )
        update_watcher_state("test", r1)

        removed = remove_items_from_state("test", count=2)
        assert len(removed) == 2

        known = get_known_items("test")
        assert len(known) == 2
        for item in removed:
            assert item not in known

    def test_remove_specific_items(self):
        """Remove specific items from known_items."""
        r1 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 14, 30),
            success=True,
            matched=True,
            all_items=["/a||A", "/b||B", "/c||C"],
        )
        update_watcher_state("test", r1)

        removed = remove_items_from_state("test", items_to_remove=["/b||B"])
        assert removed == ["/b||B"]

        known = get_known_items("test")
        assert "/b||B" not in known
        assert "/a||A" in known
        assert "/c||C" in known

    def test_remove_from_unknown_watcher(self):
        """Removing from a non-existent watcher returns empty."""
        removed = remove_items_from_state("nonexistent", count=2)
        assert removed == []

    def test_simulate_then_check_detects_new(self):
        """After removing items, find_new_items should detect them as new."""
        r1 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 14, 30),
            success=True,
            matched=True,
            all_items=["/a||A", "/b||B", "/c||C"],
        )
        update_watcher_state("test", r1)

        # Remove C
        removed = remove_items_from_state("test", items_to_remove=["/c||C"])
        assert "/c||C" in removed

        # Now C should be detected as new
        new = find_new_items("test", ["/a||A", "/b||B", "/c||C"])
        assert "/c||C" in new

    def test_full_simulation_workflow(self):
        """Complete workflow: baseline → simulate → check → ack."""
        # 1. Baseline
        r1 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 14, 30),
            success=True,
            matched=True,
            all_items=["/a||A", "/b||B", "/c||C"],
        )
        update_watcher_state("test", r1)
        assert len(get_known_items("test")) == 3

        # 2. Simulate by removing 2 items
        removed = remove_items_from_state("test", count=2)
        assert len(removed) == 2
        assert len(get_known_items("test")) == 1

        # 3. Check — removed items should appear as new
        all_items = ["/a||A", "/b||B", "/c||C"]
        new = find_new_items("test", all_items)
        assert len(new) == 2

        # 4. Update state (simulating an actual check)
        r2 = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 6, 15, 15, 0),
            success=True,
            matched=True,
            all_items=all_items,
        )
        update_watcher_state("test", r2)

        # New items should be in pending
        pending = get_pending_items("test")
        assert len(pending) == 2

        # 5. Acknowledge
        acknowledged = acknowledge_items("test")
        assert len(acknowledged) == 2
        assert get_pending_items("test") == []
        assert len(get_known_items("test")) == 3


class TestHistory:
    def test_append_and_get_history(self, sample_result):
        append_history(sample_result, {"default": True})
        entries = get_history()
        assert len(entries) == 1
        assert entries[0]["watcher_name"] == "test-watcher"
        assert entries[0]["notifications_sent"] == {"default": True}

    def test_history_filter_by_watcher(self, sample_result):
        append_history(sample_result)

        other = ScrapeResult(
            watcher_name="other",
            url="https://other.com",
            timestamp=datetime.now(),
            success=True,
            matched=False,
        )
        append_history(other)

        entries = get_history(watcher_name="test-watcher")
        assert len(entries) == 1
        assert entries[0]["watcher_name"] == "test-watcher"

    def test_history_matches_only(self, sample_result):
        append_history(sample_result)  # matched=True

        no_match = ScrapeResult(
            watcher_name="test-watcher",
            url="https://example.com",
            timestamp=datetime.now(),
            success=True,
            matched=False,
        )
        append_history(no_match)

        entries = get_history(only_matches=True)
        assert len(entries) == 1
        assert entries[0]["matched"] is True

    def test_history_limit(self, sample_result):
        for i in range(10):
            append_history(sample_result)
        entries = get_history(limit=3)
        assert len(entries) == 3

    def test_clear_history(self, sample_result):
        append_history(sample_result)
        clear_history()
        entries = get_history()
        assert len(entries) == 0
