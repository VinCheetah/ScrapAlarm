"""Configuration management for ScrapAlarm."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

load_dotenv()

# Resolve project root (parent of scrapalarm package)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"
LOGS_DIR = PROJECT_ROOT / "logs"

# Ensure directories exist
for _dir in (CONFIG_DIR, DATA_DIR, LOGS_DIR):
    _dir.mkdir(parents=True, exist_ok=True)


@dataclass
class NotificationConfig:
    """Configuration for a notification channel."""

    type: str  # desktop, email, webhook, telegram, discord, apprise
    enabled: bool = True
    params: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> NotificationConfig:
        return cls(
            type=data["type"],
            enabled=data.get("enabled", True),
            params={k: v for k, v in data.items() if k not in ("type", "enabled")},
        )


@dataclass
class WatcherConfig:
    """Configuration for a single watcher."""

    name: str
    url: str
    strategy: str  # css_selector, keyword, regex, new_element
    enabled: bool = True
    interval_minutes: int = 30
    params: dict[str, Any] = field(default_factory=dict)
    notifications: list[str] = field(default_factory=lambda: ["default"])
    headers: dict[str, str] = field(default_factory=dict)
    max_retries: int = 3
    retry_delay_seconds: int = 10
    description: str = ""
    # Track known state to detect changes
    track_hash: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WatcherConfig:
        known_fields = {
            "name", "url", "strategy", "enabled", "interval_minutes",
            "notifications", "headers", "max_retries", "retry_delay_seconds",
            "description", "track_hash",
        }
        params = {k: v for k, v in data.items() if k not in known_fields}
        return cls(
            name=data["name"],
            url=data["url"],
            strategy=data["strategy"],
            enabled=data.get("enabled", True),
            interval_minutes=data.get("interval_minutes", 30),
            params=params,
            notifications=data.get("notifications", ["default"]),
            headers=data.get("headers", {}),
            max_retries=data.get("max_retries", 3),
            retry_delay_seconds=data.get("retry_delay_seconds", 10),
            description=data.get("description", ""),
            track_hash=data.get("track_hash", True),
        )


@dataclass
class GlobalConfig:
    """Global application configuration."""

    user_agents: list[str] = field(default_factory=list)
    default_interval_minutes: int = 30
    log_level: str = "INFO"
    notifications: dict[str, NotificationConfig] = field(default_factory=dict)
    watchers: list[WatcherConfig] = field(default_factory=list)
    request_timeout: int = 30

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GlobalConfig:
        global_data = data.get("global", {})
        notif_data = data.get("notifications", {})
        watcher_data = data.get("watchers", [])

        notifications = {
            name: NotificationConfig.from_dict({**cfg, "type": cfg.get("type", name)})
            for name, cfg in notif_data.items()
        }

        watchers = [WatcherConfig.from_dict(w) for w in watcher_data]

        return cls(
            user_agents=global_data.get("user_agents", [
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_2) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15",
            ]),
            default_interval_minutes=global_data.get("default_interval_minutes", 30),
            log_level=global_data.get("log_level", "INFO"),
            notifications=notifications,
            watchers=watchers,
            request_timeout=global_data.get("request_timeout", 30),
        )


def load_config(config_path: Path | None = None) -> GlobalConfig:
    """Load configuration from YAML file."""
    if config_path is None:
        config_path = CONFIG_DIR / "watchers.yaml"

    if not config_path.exists():
        raise FileNotFoundError(f"Configuration file not found: {config_path}")

    with open(config_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    return GlobalConfig.from_dict(data)


def save_config(config: GlobalConfig, config_path: Path | None = None) -> None:
    """Save configuration to YAML file."""
    if config_path is None:
        config_path = CONFIG_DIR / "watchers.yaml"

    data: dict[str, Any] = {
        "global": {
            "user_agents": config.user_agents,
            "default_interval_minutes": config.default_interval_minutes,
            "log_level": config.log_level,
            "request_timeout": config.request_timeout,
        },
        "notifications": {},
        "watchers": [],
    }

    for name, notif in config.notifications.items():
        data["notifications"][name] = {
            "type": notif.type,
            "enabled": notif.enabled,
            **notif.params,
        }

    for w in config.watchers:
        watcher_dict: dict[str, Any] = {
            "name": w.name,
            "url": w.url,
            "strategy": w.strategy,
            "enabled": w.enabled,
            "interval_minutes": w.interval_minutes,
            "notifications": w.notifications,
            "headers": w.headers,
            "max_retries": w.max_retries,
            "retry_delay_seconds": w.retry_delay_seconds,
            "description": w.description,
            "track_hash": w.track_hash,
        }
        watcher_dict.update(w.params)
        data["watchers"].append(watcher_dict)

    config_path.parent.mkdir(parents=True, exist_ok=True)
    with open(config_path, "w", encoding="utf-8") as f:
        yaml.dump(data, f, default_flow_style=False, allow_unicode=True, sort_keys=False)
