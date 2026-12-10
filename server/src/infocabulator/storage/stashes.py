"""Stashes: named collections of closed tabs (M5). Items stay in the library."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime

from ..domain.models import Stash, StashEntry
from .database import Database, dt_from_db, dt_to_db, placeholders


class StashRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def get_or_create(
        self, name: str, now: datetime, *, purpose: str = "", source: str = ""
    ) -> int:
        name = " ".join(name.split())
        with self._db.transaction():
            existing = self._db.scalar("SELECT id FROM stashes WHERE name = ?", (name,))
            if existing is not None:
                return existing
            cursor = self._db.execute(
                "INSERT INTO stashes (name, purpose, source, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (name, purpose, source, dt_to_db(now), dt_to_db(now)),
            )
            return cursor.lastrowid

    def add(self, stash_id: int, entries: Sequence[StashEntry], now: datetime) -> int:
        """Append entries (an item already in this stash is kept once). Returns rows added."""
        with self._db.transaction():
            start = self._db.scalar(
                "SELECT coalesce(max(idx), -1) + 1 FROM stash_items WHERE stash_id = ?", (stash_id,)
            )
            added = 0
            for offset, e in enumerate(entries):
                cursor = self._db.execute(
                    "INSERT OR IGNORE INTO stash_items "
                    "(stash_id, item_key, idx, url, pinned, stashed_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        stash_id,
                        e.item_key,
                        start + offset,
                        e.url,
                        int(e.pinned),
                        dt_to_db(e.stashed_at),
                    ),
                )
                added += cursor.rowcount
            self._db.execute(
                "UPDATE stashes SET updated_at = ? WHERE id = ?", (dt_to_db(now), stash_id)
            )
        return added

    def get(self, stash_id: int) -> Stash | None:
        row = self._db.query_one("SELECT * FROM stashes WHERE id = ?", (stash_id,))
        if row is None:
            return None
        rows = self._db.query(
            "SELECT * FROM stash_items WHERE stash_id = ? ORDER BY idx", (stash_id,)
        )
        return _stash(row, tuple(_entry(r) for r in rows))

    def by_name(self, name: str) -> Stash | None:
        stash_id = self._db.scalar("SELECT id FROM stashes WHERE name = ?", (name,))
        return self.get(stash_id) if stash_id is not None else None

    def all(self) -> list[Stash]:
        stashes = self._db.query("SELECT * FROM stashes ORDER BY updated_at DESC")
        entries: dict[int, list[StashEntry]] = defaultdict(list)
        for r in self._db.query("SELECT * FROM stash_items ORDER BY stash_id, idx"):
            entries[r["stash_id"]].append(_entry(r))
        return [_stash(row, tuple(entries[row["id"]])) for row in stashes]

    def remove(self, stash_id: int, item_keys: Iterable[str]) -> None:
        keys = list(item_keys)
        if keys:
            self._db.execute(
                f"DELETE FROM stash_items WHERE stash_id = ? "
                f"AND item_key IN ({placeholders(len(keys))})",
                [stash_id, *keys],
            )

    def delete(self, stash_id: int) -> bool:
        return self._db.execute("DELETE FROM stashes WHERE id = ?", (stash_id,)).rowcount > 0

    def delete_if_empty(self, stash_id: int) -> bool:
        return (
            self._db.execute(
                "DELETE FROM stashes WHERE id = ? AND NOT EXISTS "
                "(SELECT 1 FROM stash_items WHERE stash_id = ?)",
                (stash_id, stash_id),
            ).rowcount
            > 0
        )

    def memberships(self, keys: Iterable[str]) -> dict[str, list[tuple[int, str]]]:
        """item key → [(stash id, stash name)]."""
        keys = list(keys)
        result: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for start in range(0, len(keys), 500):
            chunk = keys[start : start + 500]
            rows = self._db.query(
                f"SELECT si.item_key, s.id, s.name FROM stash_items si "
                f"JOIN stashes s ON s.id = si.stash_id "
                f"WHERE si.item_key IN ({placeholders(len(chunk))}) ORDER BY s.name",
                chunk,
            )
            for r in rows:
                result[r["item_key"]].append((r["id"], r["name"]))
        return result

    def delete_all(self) -> None:
        self._db.execute("DELETE FROM stashes")


def _stash(row, entries: tuple[StashEntry, ...]) -> Stash:
    return Stash(
        id=row["id"],
        name=row["name"],
        purpose=row["purpose"],
        source=row["source"],
        created_at=dt_from_db(row["created_at"]),
        updated_at=dt_from_db(row["updated_at"]),
        entries=entries,
    )


def _entry(r) -> StashEntry:
    return StashEntry(
        item_key=r["item_key"],
        index=r["idx"],
        url=r["url"],
        stashed_at=dt_from_db(r["stashed_at"]),
        pinned=bool(r["pinned"]),
    )
