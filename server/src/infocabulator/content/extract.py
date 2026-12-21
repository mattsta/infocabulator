"""Extract what a captured page says: main text, metadata, structure, links.

Runs on the *rendered* HTML the browser captured (ADR-0010); never fetches anything.
"""

from __future__ import annotations

import json
import re
import warnings
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urljoin, urlsplit

# lxml (via trafilatura) hasn't declared free-threading support; importing it turns the
# GIL back on. The server doesn't rely on parallel threads, so this is only noise.
warnings.filterwarnings("ignore", message="The global interpreter lock", category=RuntimeWarning)
warnings.filterwarnings("ignore", message="SOCKS support in urllib3")

import lxml.html  # noqa: E402
import trafilatura  # noqa: E402

from .keyphrases import key_phrases  # noqa: E402
from .summary import summarize  # noqa: E402

MAX_LINKS = 500
MAX_HEADINGS = 60
WORDS_PER_MINUTE = 230


@dataclass(frozen=True, slots=True)
class Extracted:
    text: str  # main content (empty if nothing article-like was found)
    title: str | None = None
    author: str | None = None
    published: datetime | None = None
    description: str | None = None
    site_name: str | None = None
    language: str | None = None
    headings: tuple[str, ...] = ()
    links: tuple[str, ...] = ()  # absolute http(s) URLs, in page order, deduplicated
    og: dict[str, str] = field(default_factory=dict)
    schema_types: tuple[str, ...] = ()  # schema.org @type values from JSON-LD
    phrases: tuple[str, ...] = ()
    summary: str = ""  # extractive (M7.9); kept at `full` only

    @property
    def word_count(self) -> int:
        return len(self.text.split())

    @property
    def reading_minutes(self) -> int:
        return max(1, round(self.word_count / WORDS_PER_MINUTE)) if self.word_count else 0


def extract_html(html: str, url: str, *, language: str | None = None) -> Extracted:
    """Main text via trafilatura; structure via lxml. Tolerates broken HTML."""
    try:
        doc = lxml.html.document_fromstring(html)
    except (ValueError, lxml.etree.ParserError):
        return Extracted(text="")
    text = (
        trafilatura.extract(
            html, url=url, include_comments=False, include_tables=True, favor_recall=True
        )
        or ""
    )
    meta = trafilatura.extract_metadata(html, default_url=url)
    og = {
        (m.get("property") or m.get("name") or "")[3:]: m.get("content", "").strip()
        for m in doc.xpath("//meta[starts-with(@property,'og:') or starts-with(@name,'og:')]")
        if m.get("content")
    }
    jsonld = _json_ld(doc)
    description = _first(
        meta.description if meta else None,
        og.get("description"),
        _meta_content(doc, "description"),
        _ld_value(jsonld, "description"),
    )
    return Extracted(
        text=text.strip(),
        title=_first(meta.title if meta else None, og.get("title"), _ld_value(jsonld, "headline")),
        author=_first(meta.author if meta else None, _ld_author(jsonld)),
        published=_parse_date(
            _first(meta.date if meta else None, _ld_value(jsonld, "datePublished"))
        ),
        description=description,
        site_name=_first(meta.sitename if meta else None, og.get("site_name")),
        language=_first(language, doc.get("lang"), og.get("locale")),
        headings=_headings(doc),
        links=_links(doc, url),
        og=og,
        schema_types=tuple(dict.fromkeys(t for item in jsonld for t in _types(item))),
        phrases=(phrases := tuple(key_phrases(" ".join(filter(None, [text, description]))))),
        summary=summarize(text, phrases),
    )


def extract_text(text: str, *, title: str | None = None, language: str | None = None) -> Extracted:
    """For content that already is text (a YouTube description, a transcript, PDF text)."""
    return Extracted(
        text=text.strip(),
        title=title,
        language=language,
        phrases=tuple(key_phrases(text)),
    )


# --- helpers -------------------------------------------------------------------------


def _first(*values: str | None) -> str | None:
    return next((v.strip() for v in values if isinstance(v, str) and v.strip()), None)


def _meta_content(doc, name: str) -> str | None:
    found = doc.xpath(f"//meta[@name='{name}']/@content")
    return found[0] if found else None


# Page furniture that shows up as headings but says nothing about the content.
_BOILERPLATE_HEADINGS = frozenset(
    {
        "contents",
        "table of contents",
        "this page",
        "navigation",
        "navigation menu",
        "menu",
        "search",
        "related",
        "related articles",
        "share",
        "share this",
        "comments",
        "footer",
        "main menu",
        "personal tools",
        "on this page",
        "in this article",
        "site navigation",
    }
)
_HEADING_NOISE = re.compile(r"\s*(¶|#|\[edit\]|\[change\])\s*$", re.IGNORECASE)


def _headings(doc) -> tuple[str, ...]:
    out = []
    for el in doc.xpath("//h1|//h2|//h3"):
        heading = _HEADING_NOISE.sub("", " ".join(el.text_content().split()))
        if heading.lower() in _BOILERPLATE_HEADINGS:
            continue
        if heading and heading not in out:
            out.append(heading[:200])
        if len(out) == MAX_HEADINGS:
            break
    return tuple(out)


def _links(doc, base: str) -> tuple[str, ...]:
    seen: dict[str, None] = {}
    for href in doc.xpath("//a/@href"):
        absolute = urljoin(base, href.strip())
        parts = urlsplit(absolute)
        if parts.scheme not in ("http", "https"):
            continue
        absolute = absolute.split("#", 1)[0]
        if absolute != base.split("#", 1)[0]:
            seen.setdefault(absolute)
        if len(seen) == MAX_LINKS:
            break
    return tuple(seen)


def _json_ld(doc) -> list[dict]:
    items: list[dict] = []
    for script in doc.xpath("//script[@type='application/ld+json']"):
        try:
            data = json.loads(script.text_content() or "")
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            node = stack.pop(0)
            if isinstance(node, dict):
                items.append(node)
                graph = node.get("@graph")
                if isinstance(graph, list):
                    stack.extend(graph)
    return items


def _types(item: dict) -> list[str]:
    value = item.get("@type")
    values = value if isinstance(value, list) else [value]
    return [v for v in values if isinstance(v, str)]


def _ld_value(items: list[dict], key: str) -> str | None:
    return next((i[key] for i in items if isinstance(i.get(key), str)), None)


def _ld_author(items: list[dict]) -> str | None:
    for item in items:
        author = item.get("author")
        if isinstance(author, list):
            author = author[0] if author else None
        if isinstance(author, dict) and isinstance(author.get("name"), str):
            return author["name"]
        if isinstance(author, str):
            return author
    return None


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
