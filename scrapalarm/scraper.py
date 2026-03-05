"""Scraping engine with multiple strategies and new-item detection."""

from __future__ import annotations

import hashlib
import logging
import random
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import requests
from bs4 import BeautifulSoup

from scrapalarm.config import WatcherConfig, GlobalConfig

logger = logging.getLogger("scrapalarm.scraper")


@dataclass
class ScrapeResult:
    """Result of a scraping operation."""

    watcher_name: str
    url: str
    timestamp: datetime
    success: bool
    matched: bool
    content_hash: str | None = None
    matched_content: list[str] | None = None
    new_items: list[str] | None = None
    all_items: list[str] | None = None
    error: str | None = None
    raw_text: str | None = None
    parsed_data: list[dict[str, str]] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "watcher_name": self.watcher_name,
            "url": self.url,
            "timestamp": self.timestamp.isoformat(),
            "success": self.success,
            "matched": self.matched,
            "content_hash": self.content_hash,
            "matched_content": self.matched_content,
            "new_items": self.new_items,
            "all_items": self.all_items,
            "error": self.error,
            "parsed_data": self.parsed_data,
        }


def fetch_page(
    url: str,
    headers: dict[str, str] | None = None,
    user_agents: list[str] | None = None,
    timeout: int = 30,
    max_retries: int = 3,
    retry_delay: int = 10,
) -> requests.Response:
    """Fetch a web page with retry logic and anti-detection measures."""
    default_agents = [
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
    ]
    agents = user_agents or default_agents

    final_headers = {
        "User-Agent": random.choice(agents),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate, br",
        "Connection": "keep-alive",
        "Cache-Control": "no-cache",
    }
    if headers:
        final_headers.update(headers)

    last_error = None
    for attempt in range(1, max_retries + 1):
        try:
            logger.debug("Fetching %s (attempt %d/%d)", url, attempt, max_retries)
            response = requests.get(url, headers=final_headers, timeout=timeout)
            response.raise_for_status()
            return response
        except requests.RequestException as e:
            last_error = e
            logger.warning("Attempt %d failed for %s: %s", attempt, url, e)
            if attempt < max_retries:
                delay = retry_delay * attempt + random.uniform(0, 2)
                time.sleep(delay)

    raise last_error  # type: ignore[misc]


class ScrapingStrategy(ABC):
    """Base class for scraping strategies."""

    @abstractmethod
    def check(self, soup: BeautifulSoup, raw_html: str, watcher: WatcherConfig) -> tuple[bool, list[str]]:
        """Check if the target content is found.

        Returns:
            (matched, list_of_matched_content_descriptions)
        """

    def extract_items(self, soup: BeautifulSoup, raw_html: str, watcher: WatcherConfig) -> list[str]:
        """Extract individual trackable items from the page.

        Returns a list of item identifiers (e.g. "url||title").
        """
        return []


class CssSelectorStrategy(ScrapingStrategy):
    """Match content using CSS selectors."""

    def check(self, soup: BeautifulSoup, raw_html: str, watcher: WatcherConfig) -> tuple[bool, list[str]]:
        selector = watcher.params.get("css_selector", "")
        if not selector:
            raise ValueError(f"Watcher '{watcher.name}' missing 'css_selector' param")

        elements = soup.select(selector)
        if not elements:
            return False, []

        text_filter = watcher.params.get("text_contains", "")
        if text_filter:
            text_filter_lower = text_filter.lower()
            matched = [el.get_text(strip=True) for el in elements if text_filter_lower in el.get_text(strip=True).lower()]
            return bool(matched), matched

        return True, [el.get_text(strip=True)[:200] for el in elements[:10]]

    def extract_items(self, soup: BeautifulSoup, raw_html: str, watcher: WatcherConfig) -> list[str]:
        selector = watcher.params.get("css_selector", "")
        if not selector:
            return []
        elements = soup.select(selector)
        items = []
        for el in elements:
            href = el.get("href", "")
            text = el.get_text(strip=True)
            items.append(f"{href}||{text}" if href else text)
        return items


class KeywordStrategy(ScrapingStrategy):
    """Match content by keyword presence in page text."""

    def check(self, soup: BeautifulSoup, raw_html: str, watcher: WatcherConfig) -> tuple[bool, list[str]]:
        keywords = watcher.params.get("keywords", [])
        if not keywords:
            raise ValueError(f"Watcher '{watcher.name}' missing 'keywords' param")

        page_text = soup.get_text(separator=" ", strip=True).lower()

        mode = watcher.params.get("keyword_mode", "all")
        found = []
        for kw in keywords:
            if kw.lower() in page_text:
                found.append(kw)

        if mode == "all":
            matched = len(found) == len(keywords)
        else:
            matched = len(found) > 0

        return matched, found


class RegexStrategy(ScrapingStrategy):
    """Match content using regex patterns."""

    def check(self, soup: BeautifulSoup, raw_html: str, watcher: WatcherConfig) -> tuple[bool, list[str]]:
        pattern = watcher.params.get("regex_pattern", "")
        if not pattern:
            raise ValueError(f"Watcher '{watcher.name}' missing 'regex_pattern' param")

        search_in = raw_html if watcher.params.get("search_raw_html", False) else soup.get_text(separator=" ", strip=True)
        flags = re.IGNORECASE if watcher.params.get("case_insensitive", True) else 0
        matches = re.findall(pattern, search_in, flags)

        return bool(matches), [str(m)[:200] for m in matches[:10]]


class NewItemsStrategy(ScrapingStrategy):
    """Detect NEW items by comparing against previously known items.

    Extracts items via CSS selector, returns all current items.
    The orchestrator compares with saved state to find genuinely new ones.
    """

    def check(self, soup: BeautifulSoup, raw_html: str, watcher: WatcherConfig) -> tuple[bool, list[str]]:
        items = self.extract_items(soup, raw_html, watcher)
        return bool(items), [self._display_text(i) for i in items]

    def extract_items(self, soup: BeautifulSoup, raw_html: str, watcher: WatcherConfig) -> list[str]:
        selector = watcher.params.get("css_selector", "")
        if not selector:
            raise ValueError(f"Watcher '{watcher.name}' missing 'css_selector' param")

        elements = soup.select(selector)
        items = []
        for el in elements:
            text = el.get_text(strip=True)
            href = el.get("href", "")
            item_id = f"{href}||{text}" if href else text

            text_filter = watcher.params.get("text_contains", "")
            if text_filter and text_filter.lower() not in text.lower():
                continue

            text_exclude = watcher.params.get("text_excludes", "")
            if text_exclude and text_exclude.lower() in text.lower():
                continue

            items.append(item_id)

        return items

    @staticmethod
    def _display_text(item_id: str) -> str:
        """Extract readable text from an item ID."""
        if "||" in item_id:
            return item_id.split("||", 1)[1]
        return item_id


class ContentChangeStrategy(ScrapingStrategy):
    """Detect any change in specific page content."""

    def check(self, soup: BeautifulSoup, raw_html: str, watcher: WatcherConfig) -> tuple[bool, list[str]]:
        selector = watcher.params.get("css_selector", "")
        if selector:
            elements = soup.select(selector)
            content = " ".join(el.get_text(strip=True) for el in elements)
        else:
            content = soup.get_text(separator=" ", strip=True)

        return True, [f"Contenu: {len(content)} caractères"]


# Strategy registry
STRATEGIES: dict[str, type[ScrapingStrategy]] = {
    "css_selector": CssSelectorStrategy,
    "keyword": KeywordStrategy,
    "regex": RegexStrategy,
    "new_items": NewItemsStrategy,
    "content_change": ContentChangeStrategy,
}


def get_strategy(name: str) -> ScrapingStrategy:
    """Get a scraping strategy by name."""
    if name not in STRATEGIES:
        raise ValueError(f"Unknown strategy '{name}'. Available: {', '.join(STRATEGIES.keys())}")
    return STRATEGIES[name]()


def compute_content_hash(soup: BeautifulSoup, watcher: WatcherConfig) -> str:
    """Compute a hash of the relevant content for change detection."""
    selector = watcher.params.get("css_selector", "")
    if selector:
        elements = soup.select(selector)
        content = " ".join(el.get_text(strip=True) for el in elements)
    else:
        content = soup.get_text(separator=" ", strip=True)

    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def scrape(watcher: WatcherConfig, global_config: GlobalConfig) -> ScrapeResult:
    """Execute a scrape for a given watcher configuration."""
    now = datetime.now()
    try:
        response = fetch_page(
            url=watcher.url,
            headers=watcher.headers or None,
            user_agents=global_config.user_agents,
            timeout=global_config.request_timeout,
            max_retries=watcher.max_retries,
            retry_delay=watcher.retry_delay_seconds,
        )

        soup = BeautifulSoup(response.text, "lxml")
        strategy = get_strategy(watcher.strategy)
        matched, matched_content = strategy.check(soup, response.text, watcher)

        content_hash = compute_content_hash(soup, watcher) if watcher.track_hash else None

        # Extract trackable items
        all_items = strategy.extract_items(soup, response.text, watcher)

        # Run parser if configured
        parsed_data = None
        parser_name = watcher.params.get("parser")
        if parser_name:
            from scrapalarm.parsers import parse_content
            parser_kwargs = {}
            category_filter = watcher.params.get("category_filter")
            if category_filter is not None:
                parser_kwargs["category_filter"] = category_filter
            parsed_items = parse_content(parser_name, soup, **parser_kwargs)
            parsed_data = [item.to_dict() for item in parsed_items]

        return ScrapeResult(
            watcher_name=watcher.name,
            url=watcher.url,
            timestamp=now,
            success=True,
            matched=matched,
            content_hash=content_hash,
            matched_content=matched_content,
            all_items=all_items if all_items else None,
            raw_text=soup.get_text(separator=" ", strip=True)[:500] if matched else None,
            parsed_data=parsed_data,
        )

    except Exception as e:
        logger.error("Scrape failed for '%s': %s", watcher.name, e)
        return ScrapeResult(
            watcher_name=watcher.name,
            url=watcher.url,
            timestamp=now,
            success=False,
            matched=False,
            error=str(e),
        )
