"""Tests for the cron management module."""

from unittest.mock import patch, MagicMock

import pytest

from scrapalarm.config import WatcherConfig
from scrapalarm.cron import (
    _build_cron_line,
    _cron_marker,
    _minutes_to_cron_schedule,
    _remove_all_scrapalarm_lines,
    _remove_watcher_lines,
    get_cron_entries,
    install_watcher_cron,
    is_cron_installed,
    sync_all_crons,
    uninstall_all_crons,
    uninstall_watcher_cron,
)


class TestCronSchedule:
    def test_1_minute(self):
        assert _minutes_to_cron_schedule(1) == "*/1 * * * *"

    def test_5_minutes(self):
        assert _minutes_to_cron_schedule(5) == "*/5 * * * *"

    def test_30_minutes(self):
        assert _minutes_to_cron_schedule(30) == "*/30 * * * *"

    def test_60_minutes(self):
        assert _minutes_to_cron_schedule(60) == "0 * * * *"

    def test_120_minutes(self):
        assert _minutes_to_cron_schedule(120) == "0 */2 * * *"

    def test_below_1_clamped(self):
        assert _minutes_to_cron_schedule(0) == "*/1 * * * *"
        assert _minutes_to_cron_schedule(-5) == "*/1 * * * *"


class TestCronMarker:
    def test_marker_format(self):
        assert _cron_marker("my-watcher") == "# ScrapAlarm: my-watcher"


class TestRemoveLines:
    def test_remove_specific_watcher(self):
        crontab = (
            "0 * * * * /usr/bin/backup # My backup\n"
            "*/5 * * * * scrapalarm check watcher-a --quiet >> /dev/null 2>&1 # ScrapAlarm: watcher-a\n"
            "*/10 * * * * scrapalarm check watcher-b --quiet >> /dev/null 2>&1 # ScrapAlarm: watcher-b\n"
        )
        result = _remove_watcher_lines(crontab, "watcher-a")
        assert "watcher-a" not in result
        assert "watcher-b" in result
        assert "backup" in result

    def test_remove_all_scrapalarm(self):
        crontab = (
            "0 * * * * /usr/bin/backup # My backup\n"
            "*/5 * * * * scrapalarm check w1 --quiet # ScrapAlarm: w1\n"
            "*/10 * * * * scrapalarm check w2 --quiet # ScrapAlarm: w2\n"
        )
        result = _remove_all_scrapalarm_lines(crontab)
        assert "ScrapAlarm" not in result
        assert "backup" in result


class TestBuildCronLine:
    @patch("scrapalarm.cron._find_scrapalarm_bin", return_value="/usr/bin/scrapalarm")
    def test_basic(self, mock_bin):
        line = _build_cron_line("my-watcher", 5)
        assert "*/5 * * * *" in line
        assert "check my-watcher --quiet" in line
        assert "# ScrapAlarm: my-watcher" in line

    @patch("scrapalarm.cron._find_scrapalarm_bin", return_value="/usr/bin/scrapalarm")
    def test_with_config_path(self, mock_bin):
        line = _build_cron_line("test", 10, config_path="/etc/scrapalarm.yaml")
        assert "-c /etc/scrapalarm.yaml" in line


class TestGetCronEntries:
    @patch("scrapalarm.cron._get_current_crontab")
    def test_parse_entries(self, mock_crontab):
        mock_crontab.return_value = (
            "*/5 * * * * scrapalarm check w1 --quiet >> /dev/null 2>&1 # ScrapAlarm: w1\n"
            "*/10 * * * * scrapalarm check w2 --quiet >> /dev/null 2>&1 # ScrapAlarm: w2\n"
            "0 * * * * /usr/bin/backup\n"
        )
        entries = get_cron_entries()
        assert "w1" in entries
        assert "w2" in entries
        assert len(entries) == 2

    @patch("scrapalarm.cron._get_current_crontab", return_value="")
    def test_empty_crontab(self, mock_crontab):
        assert get_cron_entries() == {}


class TestIsCronInstalled:
    @patch("scrapalarm.cron._get_current_crontab")
    def test_installed(self, mock_crontab):
        mock_crontab.return_value = "*/5 * * * * cmd # ScrapAlarm: my-watcher\n"
        assert is_cron_installed("my-watcher") is True

    @patch("scrapalarm.cron._get_current_crontab", return_value="")
    def test_not_installed(self, mock_crontab):
        assert is_cron_installed("my-watcher") is False


class TestInstallWatcherCron:
    @patch("scrapalarm.cron._set_crontab", return_value=True)
    @patch("scrapalarm.cron._get_current_crontab", return_value="")
    @patch("scrapalarm.cron._find_scrapalarm_bin", return_value="/usr/bin/scrapalarm")
    def test_install_new(self, mock_bin, mock_get, mock_set):
        assert install_watcher_cron("w1", 5) is True
        written = mock_set.call_args[0][0]
        assert "# ScrapAlarm: w1" in written

    @patch("scrapalarm.cron._set_crontab", return_value=True)
    @patch("scrapalarm.cron._get_current_crontab")
    @patch("scrapalarm.cron._find_scrapalarm_bin", return_value="/usr/bin/scrapalarm")
    def test_install_replaces_existing(self, mock_bin, mock_get, mock_set):
        mock_get.return_value = "*/5 * * * * old-cmd # ScrapAlarm: w1\n"
        assert install_watcher_cron("w1", 10) is True
        written = mock_set.call_args[0][0]
        assert "*/10 * * * *" in written
        assert written.count("# ScrapAlarm: w1") == 1


class TestUninstallWatcherCron:
    @patch("scrapalarm.cron._set_crontab", return_value=True)
    @patch("scrapalarm.cron._get_current_crontab")
    def test_uninstall(self, mock_get, mock_set):
        mock_get.return_value = (
            "*/5 * * * * cmd # ScrapAlarm: w1\n"
            "*/10 * * * * cmd # ScrapAlarm: w2\n"
        )
        assert uninstall_watcher_cron("w1") is True
        written = mock_set.call_args[0][0]
        assert "w1" not in written
        assert "w2" in written

    @patch("scrapalarm.cron._get_current_crontab", return_value="")
    def test_uninstall_not_present(self, mock_get):
        assert uninstall_watcher_cron("w1") is True


class TestSyncAllCrons:
    @patch("scrapalarm.cron._set_crontab", return_value=True)
    @patch("scrapalarm.cron._get_current_crontab", return_value="")
    @patch("scrapalarm.cron._find_scrapalarm_bin", return_value="/usr/bin/scrapalarm")
    def test_sync(self, mock_bin, mock_get, mock_set):
        watchers = [
            WatcherConfig(name="w1", url="http://a.com", strategy="keyword", enabled=True, interval_minutes=5),
            WatcherConfig(name="w2", url="http://b.com", strategy="keyword", enabled=False, interval_minutes=10),
            WatcherConfig(name="w3", url="http://c.com", strategy="keyword", enabled=True, interval_minutes=30),
        ]
        results = sync_all_crons(watchers)
        assert results == {"w1": True, "w2": False, "w3": True}
        written = mock_set.call_args[0][0]
        assert "# ScrapAlarm: w1" in written
        assert "# ScrapAlarm: w3" in written
        assert "# ScrapAlarm: w2" not in written


class TestUninstallAllCrons:
    @patch("scrapalarm.cron._set_crontab", return_value=True)
    @patch("scrapalarm.cron._get_current_crontab")
    def test_uninstall_all(self, mock_get, mock_set):
        mock_get.return_value = (
            "*/5 * * * * cmd # ScrapAlarm: w1\n"
            "0 * * * * /usr/bin/backup\n"
            "*/10 * * * * cmd # ScrapAlarm: w2\n"
        )
        assert uninstall_all_crons() is True
        written = mock_set.call_args[0][0]
        assert "ScrapAlarm" not in written
        assert "backup" in written

    @patch("scrapalarm.cron._get_current_crontab", return_value="")
    def test_uninstall_all_empty(self, mock_get):
        assert uninstall_all_crons() is True
