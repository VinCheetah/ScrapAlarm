"""State management with known-items tracking, pending validation, and new-item detection."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from scrapalarm.config import DATA_DIR
from scrapalarm.scraper import ScrapeResult

logger = logging.getLogger("scrapalarm.state")

STATE_FILE = DATA_DIR / "state.json"
HISTORY_FILE = DATA_DIR / "history.jsonl"


def _load_state() -> dict[str, Any]:
    """Load the current state from disk."""
    if not STATE_FILE.exists():
        return {}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("Failed to load state file: %s", e)
        return {}


def _save_state(state: dict[str, Any]) -> None:
    """Save state to disk."""
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def get_watcher_state(watcher_name: str) -> dict[str, Any] | None:
    """Get the saved state for a watcher."""
    state = _load_state()
    return state.get(watcher_name)


def update_watcher_state(watcher_name: str, result: ScrapeResult) -> None:
    """Update the saved state for a watcher, including known items.

    New items are added to pending_items instead of known_items.
    They are promoted to known_items only when the user acknowledges them.
    """
    state = _load_state()

    existing = state.get(watcher_name, {})
    known_items = set(existing.get("known_items", []))
    pending_items = list(existing.get("pending_items", []))
    pending_since = existing.get("pending_since")

    # On first check, all items become known (baseline)
    if not existing:
        if result.all_items:
            known_items.update(result.all_items)
    else:
        # Subsequent checks: genuinely new items go to pending
        if result.all_items:
            for item in result.all_items:
                if item not in known_items and item not in pending_items:
                    pending_items.append(item)
            if pending_items and not pending_since:
                pending_since = datetime.now().isoformat()

    state[watcher_name] = {
        "last_check": result.timestamp.isoformat(),
        "last_hash": result.content_hash,
        "last_matched": result.matched,
        "last_matched_content": result.matched_content,
        "last_new_items": result.new_items,
        "last_success": result.success,
        "last_error": result.error,
        "known_items": sorted(known_items),
        "pending_items": pending_items,
        "pending_since": pending_since,
        "last_parsed_data": result.parsed_data,
    }
    _save_state(state)


def get_known_items(watcher_name: str) -> set[str]:
    """Get the set of previously known items for a watcher."""
    state = get_watcher_state(watcher_name)
    if state is None:
        return set()
    return set(state.get("known_items", []))


def get_pending_items(watcher_name: str) -> list[str]:
    """Get items detected but not yet acknowledged by the user."""
    state = get_watcher_state(watcher_name)
    if state is None:
        return []
    return list(state.get("pending_items", []))


def has_pending_items(watcher_name: str) -> bool:
    """Check if a watcher has pending (unacknowledged) items."""
    return len(get_pending_items(watcher_name)) > 0


def acknowledge_items(watcher_name: str) -> list[str]:
    """Acknowledge pending items: move them to known_items.

    Returns the list of items that were acknowledged.
    """
    state = _load_state()
    watcher_state = state.get(watcher_name, {})
    pending = watcher_state.get("pending_items", [])

    if not pending:
        return []

    known = set(watcher_state.get("known_items", []))
    known.update(pending)
    acknowledged = list(pending)

    watcher_state["known_items"] = sorted(known)
    watcher_state["pending_items"] = []
    watcher_state["pending_since"] = None
    state[watcher_name] = watcher_state
    _save_state(state)

    logger.info("Acknowledged %d item(s) for '%s'", len(acknowledged), watcher_name)
    return acknowledged


def find_new_items(watcher_name: str, current_items: list[str]) -> list[str]:
    """Compare current items against known AND pending items, return NEW ones."""
    known = get_known_items(watcher_name)
    if not known:
        return []  # First check — everything is "new" but we treat it as baseline
    pending = set(get_pending_items(watcher_name))
    return [item for item in current_items if item not in known and item not in pending]


def has_content_changed(watcher_name: str, new_hash: str | None) -> bool:
    """Check if the content hash has changed since last check."""
    if new_hash is None:
        return False

    prev_state = get_watcher_state(watcher_name)
    if prev_state is None:
        return True

    prev_hash = prev_state.get("last_hash")
    if prev_hash is None:
        return True

    return prev_hash != new_hash


def is_first_check(watcher_name: str) -> bool:
    """Check if this is the first time checking a watcher."""
    return get_watcher_state(watcher_name) is None


def remove_items_from_state(
    watcher_name: str,
    items_to_remove: list[str] | None = None,
    count: int | None = None,
) -> list[str]:
    """Remove items from known_items to simulate new items appearing.

    Args:
        watcher_name: Name of the watcher.
        items_to_remove: Specific items to remove. If None, remove `count` items.
        count: Number of items to remove from the end. Used if items_to_remove is None.

    Returns:
        List of removed items.
    """
    state = _load_state()
    watcher_state = state.get(watcher_name)
    if watcher_state is None:
        return []

    known = list(watcher_state.get("known_items", []))
    removed: list[str] = []

    if items_to_remove:
        for item in items_to_remove:
            if item in known:
                known.remove(item)
                removed.append(item)
    elif count:
        removed = known[-count:]
        known = known[:-count]

    watcher_state["known_items"] = known
    pending = watcher_state.get("pending_items", [])
    watcher_state["pending_items"] = [p for p in pending if p not in removed]
    state[watcher_name] = watcher_state
    _save_state(state)

    return removed


def append_history(result: ScrapeResult, notifications_sent: dict[str, bool] | None = None) -> None:
    """Append a result to the history log."""
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    entry = result.to_dict()
    entry["notifications_sent"] = notifications_sent
    with open(HISTORY_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def get_history(
    watcher_name: str | None = None,
    limit: int = 50,
    only_matches: bool = False,
    only_new: bool = False,
) -> list[dict[str, Any]]:
    """Read history entries, optionally filtered."""
    if not HISTORY_FILE.exists():
        return []

    entries: list[dict[str, Any]] = []
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                if watcher_name and entry.get("watcher_name") != watcher_name:
                    continue
                if only_matches and not entry.get("matched"):
                    continue
                if only_new and not entry.get("new_items"):
                    continue
                entries.append(entry)
            except json.JSONDecodeError:
                continue

    entries.reverse()
    return entries[:limit]


def clear_state(watcher_name: str | None = None) -> None:
    """Clear state for a specific watcher or all watchers."""
    if watcher_name:
        state = _load_state()
        state.pop(watcher_name, None)
        _save_state(state)
    else:
        if STATE_FILE.exists():
            STATE_FILE.unlink()


def clear_history() -> None:
    """Clear all history."""
    if HISTORY_FILE.exists():
        HISTORY_FILE.unlink()
