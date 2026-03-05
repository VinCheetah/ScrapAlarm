"""Content parsers — extract structured data from scraped pages."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from bs4 import BeautifulSoup, Tag


@dataclass
class ParsedItem:
    """A single parsed item from a page."""

    title: str
    url: str = ""
    date: str = ""
    author: str = ""
    description: str = ""
    price: str = ""
    status: str = ""  # e.g. "available", "sold_out"
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def key(self) -> str:
        """Unique key for deduplication / tracking."""
        return self.url or self.title

    def summary(self, max_len: int = 120) -> str:
        """One-line summary."""
        parts = [self.title]
        if self.date:
            parts.append(f"({self.date})")
        if self.price:
            parts.append(f"— {self.price}")
        if self.status:
            parts.append(f"[{self.status}]")
        return " ".join(parts)[:max_len]

    def to_dict(self) -> dict[str, str]:
        d: dict[str, str] = {"title": self.title}
        if self.url:
            d["url"] = self.url
        if self.date:
            d["date"] = self.date
        if self.author:
            d["author"] = self.author
        if self.description:
            d["description"] = self.description
        if self.price:
            d["price"] = self.price
        if self.status:
            d["status"] = self.status
        d.update(self.extra)
        return d


# ─── Parser functions ────────────────────────────────────────────


def parse_as_lyon1_volley(soup: BeautifulSoup) -> list[ParsedItem]:
    """Parse the AS Lyon 1 volleyball category page.

    URL: https://as.univ-lyon1.fr/categorie/volleyball/
    Structure: <article> blocks with h3 > a (title+link), author, date, excerpt.
    """
    items: list[ParsedItem] = []

    # Each post is in an article or a block with class containing 'post'
    articles = soup.select("article, .post")
    if not articles:
        # Fallback: look for h3 with links
        articles = soup.select("h3 a")
        for a in articles:
            title = a.get_text(strip=True)
            href = a.get("href", "")
            if title:
                items.append(ParsedItem(title=title, url=str(href)))
        return items

    for article in articles:
        # Title
        title_el = article.select_one("h3 a, h2 a, .entry-title a")
        if not title_el:
            continue
        title = title_el.get_text(strip=True)
        url = str(title_el.get("href", ""))

        # Author
        author_el = article.select_one(".author a, a[href*='/author/']")
        author = author_el.get_text(strip=True) if author_el else ""

        # Date
        date_el = article.select_one("time, a[href*='/20']")
        date_str = ""
        if date_el:
            date_str = date_el.get("datetime", "") or date_el.get_text(strip=True)
            # Clean up: take only the date-looking part
            date_match = re.search(r"\d{1,2}\s+\w+\s+\d{4}|\d{4}-\d{2}-\d{2}", date_str)
            if date_match:
                date_str = date_match.group()

        # Excerpt
        excerpt_el = article.select_one(".entry-summary, .entry-content, p")
        description = ""
        if excerpt_el:
            description = excerpt_el.get_text(strip=True)[:200]

        if title:
            items.append(ParsedItem(
                title=title,
                url=url,
                date=date_str,
                author=author,
                description=description,
            ))

    return items


def parse_ugc_catalogue(soup: BeautifulSoup, category_filter: str | None = "CADEAUX CULTURE") -> list[ParsedItem]:
    """Parse the UGC fidélité catalogue page.

    URL: https://fidelite.ugc.fr/catalogue-cadeaux.html
    Structure: sections (Places UGC, Confiserie, Cadeaux Culture, Mensualités)
    each containing product blocks with title, points, description, availability.

    Args:
        category_filter: Only return items from this category. Set to None for all.
                         Default is "CADEAUX CULTURE" to only show cultural gifts.
    """
    items: list[ParsedItem] = []

    # Build a map of h2 sections to determine category boundaries
    all_elements = soup.find_all(["h2", "h3"])
    current_category = ""

    KNOWN_CATEGORIES = {
        "PLACES UGC", "CONFISERIE", "CADEAUX CULTURE",
        "MENSUALITÉS UGC ILLIMITÉ", "MENSUALITES UGC ILLIMITE",
    }

    # Titles to skip (navigation/footer elements)
    SKIP_TITLES = {
        "CALENDRIER", "PROCHAINS ÉVÈNEMENTS", "CONTACT",
        "LIENS", "NOS PARTENAIRES", "À PROPOS DE NOUS",
        "MÉTA", "L'APPLICATION UGC", "MENU", "NAVIGATION",
    }

    # Unavailability markers (case-insensitive matching)
    UNAVAILABLE_MARKERS = [
        "VICTIME DE SON SUCCÈS",
        "VICTIME DE SON SUCCES",
        "INDISPONIBLE",
        "RUPTURE",
        "ÉPUISÉ",
        "EPUISE",
        "STOCK ÉPUISÉ",
        "NON DISPONIBLE",
        "BIENTÔT DISPONIBLE",
        "PROCHAINEMENT",
    ]

    for element in all_elements:
        if element.name == "h2":
            text = element.get_text(strip=True).upper()
            for cat in KNOWN_CATEGORIES:
                if cat in text:
                    current_category = cat
                    break
            continue

        # h3 = product title
        title = element.get_text(strip=True)
        if not title or title.upper() in SKIP_TITLES:
            continue

        # Skip if category filter is set and doesn't match
        if category_filter and current_category.upper() != category_filter.upper():
            continue

        # Extract price (points)
        price = ""
        status = "disponible"

        parent = element.parent
        if parent:
            text_block = parent.get_text(separator="\n", strip=True)

            # Find points
            points_match = re.search(
                r"(\d[\d\s]*(?:points?|pts)|\d+\s*points?|Entre\s+\d+\s+et\s+\d+\s+points?)",
                text_block,
                re.IGNORECASE,
            )
            if points_match:
                price = points_match.group().strip()

            # Check availability with comprehensive detection
            text_upper = text_block.upper()
            for marker in UNAVAILABLE_MARKERS:
                if marker in text_upper:
                    status = marker.lower()
                    break

            # Also check for disabled buttons or greyed-out elements
            if status == "disponible":
                # Look for buttons/links with disabled state
                buttons = parent.select("a, button")
                for btn in buttons:
                    btn_text = btn.get_text(strip=True).upper()
                    btn_classes = " ".join(btn.get("class", []))

                    if any(m in btn_text for m in UNAVAILABLE_MARKERS):
                        status = "indisponible"
                        break
                    if "disabled" in btn_classes or "inactive" in btn_classes or "grey" in btn_classes:
                        status = "indisponible"
                        break
                    if btn.get("disabled"):
                        status = "indisponible"
                        break

                # Check for availability indicators in nearby siblings
                for sibling in parent.children:
                    if isinstance(sibling, Tag):
                        sib_text = sibling.get_text(strip=True).upper()
                        sib_classes = " ".join(sibling.get("class", []))
                        for marker in UNAVAILABLE_MARKERS:
                            if marker in sib_text:
                                status = marker.lower()
                                break
                        if "unavailable" in sib_classes or "out-of-stock" in sib_classes:
                            status = "indisponible"

            # Positive availability check
            if status == "disponible":
                if "J'EN PROFITE" not in text_upper and "COMMANDER" not in text_upper:
                    # No clear "buy" button found — mark as uncertain
                    has_link = parent.select_one("a[href*='detail-produit'], a[href*='commander']")
                    if not has_link:
                        status = "disponibilité incertaine"

        # Find URL
        url = ""
        link = None
        if parent:
            link = parent.select_one("a[href*='detail-produit'], a[href*='catalogue'], a[href]")
        if link:
            url = str(link.get("href", ""))

        # Description
        desc = ""
        if parent:
            for el in parent.children:
                if isinstance(el, Tag) and el.name not in ("h3", "img"):
                    txt = el.get_text(strip=True)
                    if txt and "points" not in txt.lower() and "J'EN PROFITE" not in txt and "VICTIME" not in txt:
                        desc = txt[:200]
                        break

        if title:
            items.append(ParsedItem(
                title=title,
                url=url,
                price=price,
                status=status,
                description=desc,
                extra={"category": current_category} if current_category else {},
            ))

    return items
def _detect_ugc_category(h3_element: Tag, soup: BeautifulSoup) -> str:
    """Try to detect which UGC category a product h3 belongs to."""
    # Walk up and look for a preceding h2
    for parent in h3_element.parents:
        prev = parent.find_previous_sibling()
        if prev and prev.name == "h2":
            return prev.get_text(strip=True)
        # Also check class-based sections
        if parent.get("class"):
            classes = " ".join(parent["class"])
            if "culture" in classes.lower():
                return "CADEAUX CULTURE"
            if "place" in classes.lower():
                return "PLACES UGC"

    # Fallback: search by iterating all h2s and checking position
    h2s = soup.find_all("h2")
    h3_pos = str(h3_element).find(h3_element.get_text())
    for h2 in reversed(h2s):
        cat = h2.get_text(strip=True)
        if cat in ("PLACES UGC", "CONFISERIE", "CADEAUX CULTURE", "MENSUALITÉS UGC ILLIMITÉ"):
            return cat

    return ""


# ─── Parser registry ─────────────────────────────────────────────


PARSERS: dict[str, Any] = {
    "as_lyon1_volley": parse_as_lyon1_volley,
    "ugc_catalogue": parse_ugc_catalogue,
}


def get_parser(name: str):
    """Get a parser function by name. Returns None if not found."""
    return PARSERS.get(name)


def parse_content(parser_name: str, soup: BeautifulSoup, **kwargs) -> list[ParsedItem]:
    """Parse content using a named parser."""
    parser = get_parser(parser_name)
    if parser is None:
        return []
    return parser(soup, **kwargs)
