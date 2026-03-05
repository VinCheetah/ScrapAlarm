"""Tests for the configuration module."""

import tempfile
from pathlib import Path

import pytest
import yaml

from scrapalarm.config import (
    GlobalConfig,
    NotificationConfig,
    WatcherConfig,
    load_config,
    save_config,
)


@pytest.fixture
def sample_config_data():
    return {
        "global": {
            "default_interval_minutes": 15,
            "log_level": "DEBUG",
            "request_timeout": 20,
            "user_agents": ["Agent1", "Agent2"],
        },
        "notifications": {
            "default": {"type": "desktop", "enabled": True, "urgency": "critical"},
            "console": {"type": "console", "enabled": True},
            "disabled": {"type": "log", "enabled": False},
        },
        "watchers": [
            {
                "name": "test-watcher",
                "url": "https://example.com",
                "strategy": "keyword",
                "enabled": True,
                "interval_minutes": 10,
                "keywords": ["hello", "world"],
                "keyword_mode": "any",
                "notifications": ["default", "console"],
                "max_retries": 2,
                "description": "A test watcher",
            },
            {
                "name": "disabled-watcher",
                "url": "https://example.com/page2",
                "strategy": "css_selector",
                "enabled": False,
                "css_selector": "h1.title",
            },
        ],
    }


@pytest.fixture
def config_file(sample_config_data, tmp_path):
    config_path = tmp_path / "watchers.yaml"
    with open(config_path, "w") as f:
        yaml.dump(sample_config_data, f)
    return config_path


class TestNotificationConfig:
    def test_from_dict_basic(self):
        data = {"type": "desktop", "enabled": True, "urgency": "critical"}
        cfg = NotificationConfig.from_dict(data)
        assert cfg.type == "desktop"
        assert cfg.enabled is True
        assert cfg.params == {"urgency": "critical"}

    def test_from_dict_defaults(self):
        data = {"type": "log"}
        cfg = NotificationConfig.from_dict(data)
        assert cfg.enabled is True
        assert cfg.params == {}

    def test_from_dict_disabled(self):
        data = {"type": "webhook", "enabled": False, "url": "https://example.com/hook"}
        cfg = NotificationConfig.from_dict(data)
        assert cfg.enabled is False
        assert cfg.params["url"] == "https://example.com/hook"


class TestWatcherConfig:
    def test_from_dict_full(self):
        data = {
            "name": "my-watcher",
            "url": "https://example.com",
            "strategy": "regex",
            "enabled": True,
            "interval_minutes": 45,
            "regex_pattern": r"hello\s+world",
            "notifications": ["email"],
            "max_retries": 5,
            "description": "Test",
        }
        cfg = WatcherConfig.from_dict(data)
        assert cfg.name == "my-watcher"
        assert cfg.strategy == "regex"
        assert cfg.interval_minutes == 45
        assert cfg.params["regex_pattern"] == r"hello\s+world"
        assert cfg.max_retries == 5

    def test_from_dict_defaults(self):
        data = {"name": "minimal", "url": "https://example.com", "strategy": "keyword"}
        cfg = WatcherConfig.from_dict(data)
        assert cfg.enabled is True
        assert cfg.interval_minutes == 30
        assert cfg.max_retries == 3
        assert cfg.notifications == ["default"]


class TestGlobalConfig:
    def test_from_dict(self, sample_config_data):
        cfg = GlobalConfig.from_dict(sample_config_data)
        assert cfg.default_interval_minutes == 15
        assert cfg.log_level == "DEBUG"
        assert len(cfg.user_agents) == 2
        assert len(cfg.notifications) == 3
        assert len(cfg.watchers) == 2
        assert cfg.watchers[0].name == "test-watcher"
        assert cfg.watchers[1].enabled is False

    def test_from_empty(self):
        cfg = GlobalConfig.from_dict({})
        assert cfg.default_interval_minutes == 30
        assert len(cfg.watchers) == 0


class TestLoadSaveConfig:
    def test_load_config(self, config_file):
        cfg = load_config(config_file)
        assert isinstance(cfg, GlobalConfig)
        assert len(cfg.watchers) == 2
        assert cfg.watchers[0].name == "test-watcher"

    def test_load_missing_file(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_config(tmp_path / "nonexistent.yaml")

    def test_save_and_reload(self, config_file):
        cfg = load_config(config_file)

        # Save to new file
        new_path = config_file.parent / "saved.yaml"
        save_config(cfg, new_path)

        # Reload
        cfg2 = load_config(new_path)
        assert len(cfg2.watchers) == len(cfg.watchers)
        assert cfg2.watchers[0].name == cfg.watchers[0].name
        assert cfg2.log_level == cfg.log_level
