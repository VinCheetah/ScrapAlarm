"""Cron management for ScrapAlarm — one cron entry per watcher."""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from scrapalarm.config import WatcherConfig

logger = logging.getLogger("scrapalarm.cron")

_CRON_MARKER_PREFIX = "# ScrapAlarm:"
_CRON_LEGACY_MARKER = "# ScrapAlarm auto-check"


# ── Internal helpers ─────────────────────────────────────────────


def _find_scrapalarm_bin() -> str:
    """Find the scrapalarm executable path."""
    venv_bin = Path(sys.executable).parent / "scrapalarm"
    if venv_bin.exists():
        return str(venv_bin.resolve())
    found = shutil.which("scrapalarm")
    if found:
        return found
    return f"{sys.executable} -m scrapalarm.cli"


def _get_current_crontab() -> str:
    """Read the current user crontab."""
    try:
        result = subprocess.run(
            ["crontab", "-l"],
            capture_output=True, text=True, check=False,
        )
        return result.stdout if result.returncode == 0 else ""
    except FileNotFoundError:
        return ""


def _set_crontab(content: str) -> bool:
    """Write new crontab content."""
    try:
        subprocess.run(
            ["crontab", "-"],
            input=content, text=True,
            capture_output=True, check=True,
        )
        return True
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        logger.error("Erreur crontab: %s", e)
        return False


def _cron_marker(watcher_name: str) -> str:
    """Build the cron comment marker for a watcher."""
    return f"{_CRON_MARKER_PREFIX} {watcher_name}"


def _minutes_to_cron_schedule(minutes: int) -> str:
    """Convert an interval in minutes to a cron schedule expression."""
    minutes = max(1, minutes)
    if minutes < 60:
        return f"*/{minutes} * * * *"
    if minutes == 60:
        return "0 * * * *"
    hours = minutes // 60
    return f"0 */{hours} * * *"


def _build_cron_line(
    watcher_name: str,
    interval_minutes: int,
    config_path: str | None = None,
) -> str:
    """Build the full cron line for a watcher."""
    bin_path = _find_scrapalarm_bin()
    config_arg = f" -c {config_path}" if config_path else ""
    schedule = _minutes_to_cron_schedule(interval_minutes)
    marker = _cron_marker(watcher_name)
    return (
        f"{schedule} {bin_path}{config_arg} check {watcher_name} --quiet"
        f" >> /dev/null 2>&1 {marker}"
    )


def _remove_watcher_lines(crontab: str, watcher_name: str) -> str:
    """Remove cron lines for a specific watcher."""
    marker = _cron_marker(watcher_name)
    lines = crontab.splitlines()
    cleaned = [line for line in lines if marker not in line]
    return "\n".join(cleaned).rstrip() + "\n" if cleaned else ""


def _remove_all_scrapalarm_lines(crontab: str) -> str:
    """Remove all ScrapAlarm cron lines (including legacy format)."""
    lines = crontab.splitlines()
    cleaned = [
        line for line in lines
        if _CRON_MARKER_PREFIX not in line and _CRON_LEGACY_MARKER not in line
    ]
    return "\n".join(cleaned).rstrip() + "\n" if cleaned else ""


# ── Public API ───────────────────────────────────────────────────


def install_watcher_cron(
    watcher_name: str,
    interval_minutes: int,
    config_path: str | None = None,
) -> bool:
    """Install (or update) the cron entry for a single watcher."""
    crontab = _get_current_crontab()
    cleaned = _remove_watcher_lines(crontab, watcher_name)
    new_line = _build_cron_line(watcher_name, interval_minutes, config_path)
    new_crontab = cleaned + new_line + "\n"
    return _set_crontab(new_crontab)


def uninstall_watcher_cron(watcher_name: str) -> bool:
    """Remove the cron entry for a single watcher."""
    crontab = _get_current_crontab()
    marker = _cron_marker(watcher_name)
    if marker not in crontab:
        return True  # already absent
    cleaned = _remove_watcher_lines(crontab, watcher_name)
    return _set_crontab(cleaned)


def sync_all_crons(
    watchers: list[WatcherConfig],
    config_path: str | None = None,
) -> dict[str, bool]:
    """Sync cron entries with current watcher list.

    Install cron for every *enabled* watcher (with its own interval),
    remove cron for every *disabled* watcher.
    Returns ``{watcher_name: cron_installed}`` mapping.
    """
    crontab = _get_current_crontab()
    cleaned = _remove_all_scrapalarm_lines(crontab)

    lines: list[str] = []
    results: dict[str, bool] = {}
    for w in watchers:
        if w.enabled:
            lines.append(_build_cron_line(w.name, w.interval_minutes, config_path))
            results[w.name] = True
        else:
            results[w.name] = False

    new_crontab = cleaned + "\n".join(lines) + "\n" if lines else cleaned
    if not _set_crontab(new_crontab):
        return {w.name: False for w in watchers}
    return results


def uninstall_all_crons() -> bool:
    """Remove every ScrapAlarm cron entry."""
    crontab = _get_current_crontab()
    if _CRON_MARKER_PREFIX not in crontab:
        return True
    cleaned = _remove_all_scrapalarm_lines(crontab)
    return _set_crontab(cleaned)


def get_cron_entries() -> dict[str, str]:
    """Return current ScrapAlarm cron entries as ``{watcher_name: cron_line}``."""
    crontab = _get_current_crontab()
    entries: dict[str, str] = {}
    for line in crontab.splitlines():
        if _CRON_MARKER_PREFIX not in line:
            continue
        marker_start = line.index(_CRON_MARKER_PREFIX)
        watcher_name = line[marker_start + len(_CRON_MARKER_PREFIX):].strip()
        entries[watcher_name] = line[:marker_start].strip()
    return entries


def is_cron_installed(watcher_name: str) -> bool:
    """Check whether a cron entry exists for the given watcher."""
    return watcher_name in get_cron_entries()
