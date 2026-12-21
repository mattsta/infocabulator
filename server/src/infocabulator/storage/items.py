"""Items: one row per page identity, with titles, metadata and curation. Owns: items."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Iterator
from datetime import datetime

from ..domain.identity import ItemKind
from ..domain.models import Item, ItemStatus, Resolution, TitleSource
from .active import active_sql
from .database import Database, dt_from_db, dt_to_db, placeholders
from .search_index import SearchIndex

_COLUMNS = (
    "key, kind, url, title, title_source, channel, thumbnail_url, duration_sec, progress_sec, "
    "status, priority, notes, resolution, added_at, updated_at, last_seen_at, published_at, "
    "first_opened_at, last_viewed_at, focus_sec, watch_sec, snoozed_until"
)


class ItemRepository:
    def __init__(self, db: Database, index: SearchIndex) -> None:
        self._db = db
        self._index = index

    def get(self, key: str) -> Item | None:
        row = self._db.query_one(f"SELECT {_COLUMNS} FROM items WHERE key = ?", (key,))
        return _from_row(row) if row else None

    def get_many(self, keys: Iterable[str]) -> dict[str, Item]:
        keys = list(dict.fromkeys(keys))
        found: dict[str, Item] = {}
        for start in range(0, len(keys), 500):
            chunk = keys[start : start + 500]
            rows = self._db.query(
                f"SELECT {_COLUMNS} FROM items WHERE key IN ({placeholders(len(chunk))})", chunk
            )
            found.update((row["key"], _from_row(row)) for row in rows)
        return found

    def recent(self, limit: int) -> list[Item]:
        rows = self._db.query(
            f"SELECT {_COLUMNS} FROM items WHERE kind != 'internal' "
            "ORDER BY last_seen_at DESC, added_at DESC LIMIT ?",
            (limit,),
        )
        return [_from_row(r) for r in rows]

    def with_resolution(self, resolution: str, limit: int = 500) -> list[Item]:
        rows = self._db.query(
            f"SELECT {_COLUMNS} FROM items WHERE resolution = ? ORDER BY last_seen_at DESC LIMIT ?",
            (resolution, limit),
        )
        return [_from_row(r) for r in rows]

    def iter_all(self) -> Iterator[Item]:
        for row in self._db.query(f"SELECT {_COLUMNS} FROM items ORDER BY added_at"):
            yield _from_row(row)

    def save(self, *items: Item) -> None:
        if not items:
            return
        with self._db.transaction():
            self._db.executemany(
                f"""
                INSERT INTO items ({_COLUMNS}) VALUES ({placeholders(22)})
                ON CONFLICT(key) DO UPDATE SET
                    kind=excluded.kind, url=excluded.url, title=excluded.title,
                    title_source=excluded.title_source, channel=excluded.channel,
                    thumbnail_url=excluded.thumbnail_url, duration_sec=excluded.duration_sec,
                    progress_sec=excluded.progress_sec, status=excluded.status,
                    priority=excluded.priority, notes=excluded.notes,
                    resolution=excluded.resolution, added_at=excluded.added_at,
                    updated_at=excluded.updated_at, last_seen_at=excluded.last_seen_at,
                    published_at=excluded.published_at,
                    first_opened_at=excluded.first_opened_at,
                    last_viewed_at=excluded.last_viewed_at,
                    focus_sec=excluded.focus_sec, watch_sec=excluded.watch_sec,
                    snoozed_until=excluded.snoozed_until
                """,
                [_to_row(i) for i in items],
            )
            self._index.refresh(i.key for i in items)

    def touch_seen(self, keys: Iterable[str], now: datetime) -> None:
        keys = list(keys)
        for start in range(0, len(keys), 500):
            chunk = keys[start : start + 500]
            self._db.execute(
                f"UPDATE items SET last_seen_at = ? WHERE key IN ({placeholders(len(chunk))})",
                [dt_to_db(now), *chunk],
            )

    def delete_all(self) -> None:
        with self._db.transaction():
            self._db.execute("DELETE FROM items")
            self._index.rebuild()

    def mark_internal_where(self, is_internal) -> int:
        """Reclassify stored items that a newer identity rule calls internal (e.g. this
        server's own dashboard pages saved by older versions). Returns how many changed."""
        rows = self._db.query("SELECT key, url FROM items WHERE kind != 'internal'")
        keys = [r["key"] for r in rows if is_internal(r["url"] or "")]
        if keys:
            self._db.executemany(
                "UPDATE items SET kind = 'internal' WHERE key = ?", [(k,) for k in keys]
            )
        return len(keys)

    def untouched_history(self, seen_before: datetime, limit: int) -> list[str]:
        """Closed items last open before ``seen_before`` that you never curated: no tags,
        notes, priority or status change, not stashed. These are what history expiry
        forgets; anything you touched is kept."""
        rows = self._db.query(
            f"""
            SELECT i.key FROM items i
            WHERE i.kind != 'internal' AND NOT {active_sql()}
              AND coalesce(i.last_seen_at, i.added_at) < ?
              AND i.status = 'inbox' AND i.priority = 0 AND i.notes = ''
              AND NOT EXISTS (SELECT 1 FROM item_tags t WHERE t.item_key = i.key)
              AND NOT EXISTS (SELECT 1 FROM stash_items s WHERE s.item_key = i.key)
            LIMIT ?
            """,
            (dt_to_db(seen_before), limit),
        )
        return [r[0] for r in rows]

    def disposable(self, keys: list[str], added_after: datetime) -> list[str]:
        """Of ``keys``: closed items added after ``added_after`` that were never curated
        (no tags, notes, priority, status change, stash) — safe to forget (M9.7)."""
        if not keys:
            return []
        rows = self._db.query(
            f"""
            SELECT i.key FROM items i
            WHERE i.key IN ({placeholders(len(keys))}) AND NOT {active_sql()}
              AND i.added_at > ? AND i.status = 'inbox' AND i.priority = 0 AND i.notes = ''
              AND NOT EXISTS (SELECT 1 FROM item_tags t WHERE t.item_key = i.key)
              AND NOT EXISTS (SELECT 1 FROM stash_items s WHERE s.item_key = i.key)
            """,
            [*keys, dt_to_db(added_after)],
        )
        return [r[0] for r in rows]

    def delete(self, keys: list[str]) -> None:
        """Delete items; their placements, tags, vectors, captures, events … cascade."""
        if not keys:
            return
        with self._db.transaction():
            self._db.executemany("DELETE FROM items WHERE key = ?", [(k,) for k in keys])
        self._index.refresh(keys)  # removes their title-index rows

    def count(self) -> int:
        return self._db.scalar("SELECT count(*) FROM items")

    def count_by_resolution(self) -> dict[str, int]:
        rows = self._db.query("SELECT resolution, count(*) AS n FROM items GROUP BY resolution")
        return {r["resolution"]: r["n"] for r in rows}


def _to_row(item: Item) -> tuple:
    return (
        item.key,
        item.kind.value,
        item.url,
        item.title,
        item.title_source.value if item.title_source else None,
        item.channel,
        item.thumbnail_url,
        item.duration_sec,
        item.progress_sec,
        item.status.value,
        item.priority,
        item.notes,
        item.resolution.value,
        dt_to_db(item.added_at),
        dt_to_db(item.updated_at),
        dt_to_db(item.last_seen_at),
        dt_to_db(item.published_at),
        dt_to_db(item.first_opened_at),
        dt_to_db(item.last_viewed_at),
        item.focus_sec,
        item.watch_sec,
        dt_to_db(item.snoozed_until),
    )


def _from_row(row: sqlite3.Row) -> Item:
    return Item(
        key=row["key"],
        kind=ItemKind(row["kind"]),
        url=row["url"],
        title=row["title"],
        title_source=TitleSource(row["title_source"]) if row["title_source"] else None,
        channel=row["channel"],
        thumbnail_url=row["thumbnail_url"],
        duration_sec=row["duration_sec"],
        progress_sec=row["progress_sec"],
        status=ItemStatus(row["status"]),
        priority=row["priority"],
        notes=row["notes"],
        resolution=Resolution(row["resolution"]),
        added_at=dt_from_db(row["added_at"]),
        updated_at=dt_from_db(row["updated_at"]),
        last_seen_at=dt_from_db(row["last_seen_at"]),
        published_at=dt_from_db(row["published_at"]),
        first_opened_at=dt_from_db(row["first_opened_at"]),
        last_viewed_at=dt_from_db(row["last_viewed_at"]),
        focus_sec=row["focus_sec"],
        watch_sec=row["watch_sec"],
        snoozed_until=dt_from_db(row["snoozed_until"]),
    )
