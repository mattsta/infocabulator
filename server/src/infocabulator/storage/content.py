"""Captured page content (M7): writes exactly what the retention level allows (ADR-0011).

Owns: captures, content_text, content_meta, fingerprints, links, site_policies, content_fts.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime

from ..content.extract import Extracted
from ..content.fingerprint import content_hash, minhash
from ..content.policy import DEFAULT_RETENTION, Retention
from ..domain.identity import identify
from .active import active_sql
from .database import Database, dt_from_db, dt_to_db, placeholders
from .meta import MetaRepository

PIPELINE_VERSION = 1
SNIPPETS = 300  # build snippets for the best matches only
SNIPPET_CHARS = 160
DEFAULT_KEY = "content.retention.default"


@dataclass(frozen=True, slots=True)
class CaptureInfo:
    item_key: str
    source: str
    url: str
    captured_at: datetime
    content_hash: str
    word_count: int
    language: str | None
    retention: Retention
    captures: int


@dataclass(frozen=True, slots=True)
class ContentView:
    """Everything stored about an item's content, per source."""

    capture: CaptureInfo
    text: str | None
    title: str | None = None
    author: str | None = None
    published: datetime | None = None
    description: str | None = None
    site_name: str | None = None
    headings: tuple[str, ...] = ()
    phrases: tuple[str, ...] = ()
    schema_types: tuple[str, ...] = ()
    summary: str | None = None


class ContentRepository:
    def __init__(self, db: Database, meta: MetaRepository) -> None:
        self._db = db
        self._meta = meta

    # -- policy -------------------------------------------------------------------------
    def default_retention(self) -> Retention:
        value = self._meta.get(DEFAULT_KEY)
        return Retention(value) if value in Retention._value2member_map_ else DEFAULT_RETENTION

    def set_default_retention(self, level: Retention) -> None:
        self._meta.set(DEFAULT_KEY, level.value)

    def site_policies(self) -> dict[str, Retention]:
        rows = self._db.query("SELECT site, retention FROM site_policies ORDER BY site")
        return {r["site"]: Retention(r["retention"]) for r in rows}

    def set_site_policy(self, site: str, level: Retention | None) -> None:
        site = site.strip().lower().removeprefix("www.")
        if level is None:
            self._db.execute("DELETE FROM site_policies WHERE site = ?", (site,))
        else:
            self._db.execute(
                "INSERT INTO site_policies (site, retention) VALUES (?, ?) "
                "ON CONFLICT(site) DO UPDATE SET retention = excluded.retention",
                (site, level.value),
            )

    # -- writes -------------------------------------------------------------------------------
    def unchanged(self, item_key: str, source: str, text_hash: str) -> bool:
        row = self._db.query_one(
            "SELECT content_hash, pipeline_version FROM captures WHERE item_key = ? AND source = ?",
            (item_key, source),
        )
        return bool(row) and row[0] == text_hash and row[1] == PIPELINE_VERSION

    def touch(self, item_key: str, source: str, now: datetime) -> None:
        self._db.execute(
            "UPDATE captures SET captured_at = ?, captures = captures + 1 "
            "WHERE item_key = ? AND source = ?",
            (dt_to_db(now), item_key, source),
        )

    def store(
        self,
        item_key: str,
        source: str,
        url: str,
        extracted: Extracted,
        retention: Retention,
        now: datetime,
    ) -> None:
        """Replace this item+source's content with what ``retention`` allows."""
        with self._db.transaction():
            self._forget(item_key, source)
            if not retention.keeps_anything:
                return
            text_hash = content_hash(extracted.text) if extracted.text else ""
            self._db.execute(
                "INSERT INTO captures (item_key, source, url, captured_at, content_hash, "
                "word_count, language, retention, pipeline_version) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    item_key,
                    source,
                    url,
                    dt_to_db(now),
                    text_hash,
                    extracted.word_count,
                    extracted.language,
                    retention.value,
                    PIPELINE_VERSION,
                ),
            )
            if extracted.text:
                self._db.execute(
                    "INSERT INTO fingerprints (item_key, source, content_hash, minhash) "
                    "VALUES (?, ?, ?, ?)",
                    (item_key, source, text_hash, minhash(extracted.text)),
                )
            if retention.keeps_meta:
                self._store_meta(item_key, source, extracted, retention.keeps_text)
                self._db.executemany(
                    "INSERT OR IGNORE INTO links (from_key, to_url, to_key) VALUES (?, ?, ?)",
                    [(item_key, link, identify(link).key) for link in extracted.links],
                )
            if retention.keeps_text and extracted.text:
                self._db.execute(
                    "INSERT INTO content_text (item_key, source, text) VALUES (?, ?, ?)",
                    (item_key, source, extracted.text),
                )
            self._index(item_key, source, extracted, retention)

    def _store_meta(self, item_key: str, source: str, e: Extracted, keep_summary: bool) -> None:
        self._db.execute(
            "INSERT INTO content_meta (item_key, source, title, author, published, description, "
            "site_name, headings, phrases, schema_types, summary) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                item_key,
                source,
                e.title,
                e.author,
                dt_to_db(e.published),
                e.description,
                e.site_name,
                json.dumps(list(e.headings)),
                json.dumps(list(e.phrases)),
                json.dumps(list(e.schema_types)),
                e.summary if keep_summary else None,  # page sentences: `full` only
            ),
        )

    def _index(self, item_key: str, source: str, e: Extracted, retention: Retention) -> None:
        """Searchable body: full text at `full`; description, headings, phrases at `digest`."""
        if retention.keeps_text:
            body = "\n".join(filter(None, [e.description, *e.headings, e.text]))
        elif retention.keeps_meta:
            body = "\n".join(filter(None, [e.description, *e.headings, *e.phrases]))
        else:
            return
        if body:
            self._db.execute(
                "INSERT INTO content_fts (item_key, source, body) VALUES (?, ?, ?)",
                (item_key, source, body),
            )

    def _forget(self, item_key: str, source: str) -> None:
        for table in ("captures", "content_text", "content_meta", "fingerprints"):
            self._db.execute(
                f"DELETE FROM {table} WHERE item_key = ? AND source = ?", (item_key, source)
            )
        self._db.execute(
            "DELETE FROM content_fts WHERE item_key = ? AND source = ?", (item_key, source)
        )
        if source == "page":
            self._db.execute("DELETE FROM links WHERE from_key = ?", (item_key,))

    def forget_site(self, site: str) -> list[tuple[str, str]]:
        """Remove captured content for items on ``site`` (and subdomains); returns what
        was forgotten as (item key, source) so derived data can follow."""
        site = site.strip().lower().removeprefix("www.")
        rows = self._db.query(
            "SELECT DISTINCT c.item_key, c.source FROM captures c "
            "JOIN items i ON i.key = c.item_key WHERE host(i.url) = ? OR host(i.url) LIKE ?",
            (site, "%." + site),
        )
        with self._db.transaction():
            for r in rows:
                self._forget(r["item_key"], r["source"])
        return [(r["item_key"], r["source"]) for r in rows]

    # -- reads -------------------------------------------------------------------------------------
    def views(self, item_key: str) -> list[ContentView]:
        rows = self._db.query(
            """
            SELECT c.*, t.text, m.title, m.author, m.published, m.description, m.site_name,
                   m.headings, m.phrases, m.schema_types, m.summary
            FROM captures c
            LEFT JOIN content_text t USING (item_key, source)
            LEFT JOIN content_meta m USING (item_key, source)
            WHERE c.item_key = ? ORDER BY c.source
            """,
            (item_key,),
        )
        return [_view(r) for r in rows]

    def search(self, terms: list[str], limit: int) -> dict[str, str]:
        """item key → snippet, for content matching all terms (trigram: ≥ 3 chars each).

        Snippets are built here, not with FTS5's snippet(): with the trigram tokenizer
        its "tokens" are 3-character fragments, which makes 16-character snippets.
        """
        usable = [t for t in terms if len(t) >= 3]
        if not usable:
            return {}
        match = " AND ".join('"' + t.replace('"', '""') + '"' for t in usable)
        rows = self._db.query(
            "SELECT item_key, body FROM content_fts WHERE content_fts MATCH ? "
            "ORDER BY bm25(content_fts) LIMIT ?",
            (match, limit),
        )
        found: dict[str, str] = {}
        for n, r in enumerate(rows):
            if r["item_key"] not in found:
                found[r["item_key"]] = make_snippet(r["body"], usable) if n < SNIPPETS else ""
        return found

    def links_to(self, item_key: str) -> list[str]:
        return [
            r[0]
            for r in self._db.query(
                "SELECT DISTINCT from_key FROM links WHERE to_key = ? AND from_key != ?",
                (item_key, item_key),
            )
        ]

    def links_from(self, item_key: str) -> list[str]:
        return [
            r[0]
            for r in self._db.query(
                "SELECT DISTINCT to_key FROM links WHERE from_key = ?", (item_key,)
            )
        ]

    def captured_keys(self, keys: list[str]) -> set[str]:
        if not keys:
            return set()
        rows = self._db.query(
            f"SELECT DISTINCT item_key FROM captures WHERE item_key IN ({placeholders(len(keys))})",
            keys,
        )
        return {r[0] for r in rows}

    def capture_counts(self, since: datetime | None = None) -> dict[str, int]:
        """Pages captured per source (page, pdf, transcript, youtube) — since a time, or
        ever. Pipeline health (M9.8): a source that used to work and went quiet."""
        if since is None:
            rows = self._db.query("SELECT source, count(*) AS n FROM captures GROUP BY source")
        else:
            rows = self._db.query(
                "SELECT source, count(*) AS n FROM captures WHERE captured_at >= ? GROUP BY source",
                (dt_to_db(since),),
            )
        return {r["source"]: r["n"] for r in rows}

    def forget(self, keys: list[str]) -> None:
        """Drop the page-text index rows of deleted items (the other content tables
        cascade from items)."""
        if keys:
            self._db.executemany("DELETE FROM content_fts WHERE item_key = ?", [(k,) for k in keys])

    def stats(self) -> dict[str, int]:
        rows = self._db.query(
            "SELECT retention, count(*) AS n FROM captures c "
            f"WHERE {active_sql('c', 'item_key')} GROUP BY retention"
        )
        return {r["retention"]: r["n"] for r in rows}


def _view(r) -> ContentView:
    capture = CaptureInfo(
        item_key=r["item_key"],
        source=r["source"],
        url=r["url"],
        captured_at=dt_from_db(r["captured_at"]),
        content_hash=r["content_hash"],
        word_count=r["word_count"],
        language=r["language"],
        retention=Retention(r["retention"]),
        captures=r["captures"],
    )
    return ContentView(
        capture=capture,
        text=r["text"],
        title=r["title"],
        author=r["author"],
        published=dt_from_db(r["published"]),
        description=r["description"],
        site_name=r["site_name"],
        headings=tuple(json.loads(r["headings"] or "[]")),
        phrases=tuple(json.loads(r["phrases"] or "[]")),
        schema_types=tuple(json.loads(r["schema_types"] or "[]")),
        summary=r["summary"],
    )


def make_snippet(body: str, terms: list[str], width: int = SNIPPET_CHARS) -> str:
    """~``width`` characters around the first term, on word boundaries, with every
    term marked \x02…\x03 (case-insensitive)."""
    text = " ".join(body.split())
    lowered = text.lower()
    hits = [i for i in (lowered.find(t.lower()) for t in terms) if i >= 0]
    if not hits:
        return text[:width]
    first = min(hits)
    start = max(0, first - width // 3)
    end = min(len(text), start + width)
    if start > 0:
        start = text.find(" ", start) + 1 or start
    if end < len(text):
        end = text.rfind(" ", start, end) if text.rfind(" ", start, end) > first else end
    window = text[start:end]
    marked = re.sub(
        "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True)),
        lambda m: f"\x02{m.group(0)}\x03",
        window,
        flags=re.IGNORECASE,
    )
    return ("… " if start > 0 else "") + marked + (" …" if end < len(text) else "")
