"""Tests for the scraping engine."""

import pytest
from bs4 import BeautifulSoup

from scrapalarm.config import GlobalConfig, WatcherConfig
from scrapalarm.scraper import (
    CssSelectorStrategy,
    ContentChangeStrategy,
    KeywordStrategy,
    NewItemsStrategy,
    RegexStrategy,
    ScrapeResult,
    compute_content_hash,
    get_strategy,
)


# ─── Fixtures ────────────────────────────────────────────────────


SAMPLE_HTML_AS_LYON1 = """
<!DOCTYPE html>
<html>
<head><title>AS Lyon 1</title></head>
<body>
<main>
<article>
    <h2 class="entry-title"><a href="/samedi-du-volley-6/">Samedi du volley</a></h2>
</article>
<article>
    <h2 class="entry-title"><a href="/nuit-du-basket-fluo/">Nuit du Basket – Fluo</a></h2>
</article>
<article>
    <h2 class="entry-title"><a href="/nuit-du-volley-edition-avatar/">Nuit du Volley – Édition Avatar : L'Alliance des Clans ! 🏐🌿</a></h2>
</article>
<article>
    <h2 class="entry-title"><a href="/nuit-du-bad/">Nuit Du Bad – Edition IV</a></h2>
</article>
</main>
</body>
</html>
"""

SAMPLE_HTML_WITH_NEW_VOLLEY = """
<!DOCTYPE html>
<html>
<head><title>AS Lyon 1</title></head>
<body>
<main>
<article>
    <h2 class="entry-title"><a href="/nuit-du-volley-edition-naruto/">Nuit du Volley – Édition Naruto 🏐🍥</a></h2>
</article>
<article>
    <h2 class="entry-title"><a href="/samedi-du-volley-6/">Samedi du volley</a></h2>
</article>
<article>
    <h2 class="entry-title"><a href="/nuit-du-volley-edition-avatar/">Nuit du Volley – Édition Avatar : L'Alliance des Clans ! 🏐🌿</a></h2>
</article>
</main>
</body>
</html>
"""

SAMPLE_HTML_NO_VOLLEY = """
<!DOCTYPE html>
<html>
<body>
<article>
    <h2 class="entry-title"><a href="/basket/">Nuit du Basket</a></h2>
</article>
<article>
    <h2 class="entry-title"><a href="/bad/">Nuit du Bad</a></h2>
</article>
</body>
</html>
"""


@pytest.fixture
def soup_as_lyon1():
    return BeautifulSoup(SAMPLE_HTML_AS_LYON1, "lxml")


@pytest.fixture
def soup_new_volley():
    return BeautifulSoup(SAMPLE_HTML_WITH_NEW_VOLLEY, "lxml")


@pytest.fixture
def soup_no_volley():
    return BeautifulSoup(SAMPLE_HTML_NO_VOLLEY, "lxml")


def make_watcher(**kwargs) -> WatcherConfig:
    defaults = {
        "name": "test",
        "url": "https://example.com",
        "strategy": "css_selector",
    }
    defaults.update(kwargs)
    return WatcherConfig.from_dict(defaults)


# ─── CSS Selector Strategy ──────────────────────────────────────


class TestCssSelectorStrategy:
    def test_finds_elements(self, soup_as_lyon1):
        strategy = CssSelectorStrategy()
        watcher = make_watcher(css_selector="h2.entry-title a")
        matched, content = strategy.check(soup_as_lyon1, SAMPLE_HTML_AS_LYON1, watcher)
        assert matched is True
        assert len(content) == 4

    def test_finds_volley_with_text_filter(self, soup_as_lyon1):
        strategy = CssSelectorStrategy()
        watcher = make_watcher(
            css_selector="h2.entry-title a",
            text_contains="nuit du volley",
        )
        matched, content = strategy.check(soup_as_lyon1, SAMPLE_HTML_AS_LYON1, watcher)
        assert matched is True
        assert len(content) == 1
        assert "Avatar" in content[0]

    def test_no_match_with_filter(self, soup_no_volley):
        strategy = CssSelectorStrategy()
        watcher = make_watcher(
            css_selector="h2.entry-title a",
            text_contains="nuit du volley",
        )
        matched, content = strategy.check(soup_no_volley, SAMPLE_HTML_NO_VOLLEY, watcher)
        assert matched is False
        assert content == []

    def test_missing_selector_raises(self, soup_as_lyon1):
        strategy = CssSelectorStrategy()
        watcher = make_watcher()  # no css_selector
        with pytest.raises(ValueError, match="missing 'css_selector'"):
            strategy.check(soup_as_lyon1, SAMPLE_HTML_AS_LYON1, watcher)

    def test_new_edition_detected(self, soup_new_volley):
        strategy = CssSelectorStrategy()
        watcher = make_watcher(
            css_selector="h2.entry-title a",
            text_contains="nuit du volley",
        )
        matched, content = strategy.check(soup_new_volley, SAMPLE_HTML_WITH_NEW_VOLLEY, watcher)
        assert matched is True
        assert len(content) == 2  # Both Avatar and Naruto editions
        assert any("Naruto" in c for c in content)


# ─── Keyword Strategy ───────────────────────────────────────────


class TestKeywordStrategy:
    def test_all_keywords_found(self, soup_as_lyon1):
        strategy = KeywordStrategy()
        watcher = make_watcher(
            strategy="keyword",
            keywords=["nuit", "volley"],
            keyword_mode="all",
        )
        matched, found = strategy.check(soup_as_lyon1, SAMPLE_HTML_AS_LYON1, watcher)
        assert matched is True
        assert "nuit" in found
        assert "volley" in found

    def test_any_keyword(self, soup_no_volley):
        strategy = KeywordStrategy()
        watcher = make_watcher(
            strategy="keyword",
            keywords=["volley", "basket"],
            keyword_mode="any",
        )
        matched, found = strategy.check(soup_no_volley, SAMPLE_HTML_NO_VOLLEY, watcher)
        assert matched is True
        assert "basket" in found

    def test_no_keywords_found(self, soup_no_volley):
        strategy = KeywordStrategy()
        watcher = make_watcher(
            strategy="keyword",
            keywords=["volley", "tennis"],
            keyword_mode="all",
        )
        matched, found = strategy.check(soup_no_volley, SAMPLE_HTML_NO_VOLLEY, watcher)
        assert matched is False

    def test_missing_keywords_raises(self, soup_as_lyon1):
        strategy = KeywordStrategy()
        watcher = make_watcher(strategy="keyword")
        with pytest.raises(ValueError, match="missing 'keywords'"):
            strategy.check(soup_as_lyon1, SAMPLE_HTML_AS_LYON1, watcher)


# ─── Regex Strategy ─────────────────────────────────────────────


class TestRegexStrategy:
    def test_regex_match(self, soup_as_lyon1):
        strategy = RegexStrategy()
        watcher = make_watcher(
            strategy="regex",
            regex_pattern=r"nuit\s+du\s+volley",
            case_insensitive=True,
        )
        matched, matches = strategy.check(soup_as_lyon1, SAMPLE_HTML_AS_LYON1, watcher)
        assert matched is True
        assert len(matches) >= 1

    def test_regex_no_match(self, soup_no_volley):
        strategy = RegexStrategy()
        watcher = make_watcher(
            strategy="regex",
            regex_pattern=r"nuit\s+du\s+volley",
        )
        matched, matches = strategy.check(soup_no_volley, SAMPLE_HTML_NO_VOLLEY, watcher)
        assert matched is False

    def test_regex_with_capture(self, soup_new_volley):
        strategy = RegexStrategy()
        watcher = make_watcher(
            strategy="regex",
            regex_pattern=r"nuit du volley[^🏐]{0,50}",
            case_insensitive=True,
        )
        matched, matches = strategy.check(soup_new_volley, SAMPLE_HTML_WITH_NEW_VOLLEY, watcher)
        assert matched is True


# ─── New Items Strategy ─────────────────────────────────────────


class TestNewItemsStrategy:
    def test_finds_elements(self, soup_as_lyon1):
        strategy = NewItemsStrategy()
        watcher = make_watcher(
            strategy="new_items",
            css_selector="h2.entry-title a",
            text_contains="nuit du volley",
        )
        matched, content = strategy.check(soup_as_lyon1, SAMPLE_HTML_AS_LYON1, watcher)
        assert matched is True

    def test_no_matching_elements(self, soup_no_volley):
        strategy = NewItemsStrategy()
        watcher = make_watcher(
            strategy="new_items",
            css_selector="h2.entry-title a",
            text_contains="nuit du volley",
        )
        matched, content = strategy.check(soup_no_volley, SAMPLE_HTML_NO_VOLLEY, watcher)
        assert matched is False

    def test_extract_items(self, soup_as_lyon1):
        strategy = NewItemsStrategy()
        watcher = make_watcher(
            strategy="new_items",
            css_selector="h2.entry-title a",
        )
        items = strategy.extract_items(soup_as_lyon1, SAMPLE_HTML_AS_LYON1, watcher)
        assert len(items) == 4
        assert any("||" in item for item in items)  # href||text format

    def test_extract_items_with_filter(self, soup_as_lyon1):
        strategy = NewItemsStrategy()
        watcher = make_watcher(
            strategy="new_items",
            css_selector="h2.entry-title a",
            text_contains="nuit du volley",
        )
        items = strategy.extract_items(soup_as_lyon1, SAMPLE_HTML_AS_LYON1, watcher)
        assert len(items) == 1
        assert "Avatar" in items[0]

    def test_extract_items_with_exclude(self, soup_as_lyon1):
        strategy = NewItemsStrategy()
        watcher = make_watcher(
            strategy="new_items",
            css_selector="h2.entry-title a",
            text_excludes="basket",
        )
        items = strategy.extract_items(soup_as_lyon1, SAMPLE_HTML_AS_LYON1, watcher)
        assert not any("basket" in i.lower() for i in items)

    def test_display_text(self):
        assert NewItemsStrategy._display_text("/foo||Bar") == "Bar"
        assert NewItemsStrategy._display_text("No Link") == "No Link"


# ─── Content Change Strategy ────────────────────────────────────


class TestContentChangeStrategy:
    def test_always_matches(self, soup_as_lyon1):
        strategy = ContentChangeStrategy()
        watcher = make_watcher(strategy="content_change")
        matched, content = strategy.check(soup_as_lyon1, SAMPLE_HTML_AS_LYON1, watcher)
        assert matched is True

    def test_with_selector(self, soup_as_lyon1):
        strategy = ContentChangeStrategy()
        watcher = make_watcher(strategy="content_change", css_selector="main")
        matched, content = strategy.check(soup_as_lyon1, SAMPLE_HTML_AS_LYON1, watcher)
        assert matched is True


# ─── Content Hash ────────────────────────────────────────────────


class TestContentHash:
    def test_same_content_same_hash(self, soup_as_lyon1):
        watcher = make_watcher(css_selector="main")
        h1 = compute_content_hash(soup_as_lyon1, watcher)
        h2 = compute_content_hash(soup_as_lyon1, watcher)
        assert h1 == h2

    def test_different_content_different_hash(self, soup_as_lyon1, soup_new_volley):
        watcher = make_watcher(css_selector="main")
        h1 = compute_content_hash(soup_as_lyon1, watcher)
        h2 = compute_content_hash(soup_new_volley, watcher)
        assert h1 != h2


# ─── Strategy Registry ──────────────────────────────────────────


class TestStrategyRegistry:
    def test_get_known_strategies(self):
        for name in ["css_selector", "keyword", "regex", "new_items", "content_change"]:
            strategy = get_strategy(name)
            assert strategy is not None

    def test_get_unknown_strategy_raises(self):
        with pytest.raises(ValueError, match="Unknown strategy"):
            get_strategy("nonexistent")


# ─── ScrapeResult ────────────────────────────────────────────────


class TestScrapeResult:
    def test_to_dict(self):
        from datetime import datetime

        result = ScrapeResult(
            watcher_name="test",
            url="https://example.com",
            timestamp=datetime(2024, 1, 15, 10, 30),
            success=True,
            matched=True,
            content_hash="abc123",
            matched_content=["Hello World"],
        )
        d = result.to_dict()
        assert d["watcher_name"] == "test"
        assert d["matched"] is True
        assert d["matched_content"] == ["Hello World"]
        assert "2024-01-15" in d["timestamp"]
