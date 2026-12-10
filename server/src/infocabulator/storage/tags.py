from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from ..domain.tags import ancestors, normalize_tag_path
from .database import Database, dt_to_db, placeholders
from .search_index import SearchIndex


@dataclass(frozen=True, slots=True)
class TagRecord:
    path: str
    color: str | None = None
    description: str = ""


class TagRepository:
    def __init__(self, db: Database, index: SearchIndex) -> None:
        self._db = db
        self._index = index

    def ensure(self, tag: TagRecord, now: datetime) -> str:
        """Create the tag (and its ancestors) if missing; returns the normalized path."""
        path = normalize_tag_path(tag.path)
        with self._db.transaction():
            for ancestor in ancestors(path):
                self._db.execute(
                    "INSERT OR IGNORE INTO tags (path, created_at) VALUES (?, ?)",
                    (ancestor, dt_to_db(now)),
                )
            self._db.execute(
                """
                INSERT INTO tags (path, color, description, created_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    color = coalesce(excluded.color, tags.color),
                    description = CASE WHEN excluded.description != ''
                                       THEN excluded.description ELSE tags.description END
                """,
                (path, tag.color, tag.description, dt_to_db(now)),
            )
        return path

    def all(self) -> list[TagRecord]:
        rows = self._db.query("SELECT path, color, description FROM tags ORDER BY path")
        return [TagRecord(r["path"], r["color"], r["description"]) for r in rows]

    def add_to_item(self, item_key: str, paths: Iterable[str], now: datetime) -> None:
        with self._db.transaction():
            for raw in paths:
                path = self.ensure(TagRecord(raw), now)
                self._db.execute(
                    "INSERT OR IGNORE INTO item_tags (item_key, tag_path) VALUES (?, ?)",
                    (item_key, path),
                )
            self._index.refresh([item_key])

    def tags_for(self, keys: Iterable[str]) -> dict[str, tuple[str, ...]]:
        keys = list(keys)
        result: dict[str, list[str]] = defaultdict(list)
        for start in range(0, len(keys), 500):
            chunk = keys[start : start + 500]
            rows = self._db.query(
                f"SELECT item_key, tag_path FROM item_tags "
                f"WHERE item_key IN ({placeholders(len(chunk))}) ORDER BY tag_path",
                chunk,
            )
            for r in rows:
                result[r["item_key"]].append(r["tag_path"])
        return {k: tuple(v) for k, v in result.items()}

    def delete_all(self) -> None:
        self._db.execute("DELETE FROM tags")
