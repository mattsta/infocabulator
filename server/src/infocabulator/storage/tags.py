"""Hierarchical tags and which items carry them. Owns: tags, item_tags."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from ..domain.tags import ancestors, normalize_tag_path
from .active import active_sql
from .database import Database, dt_to_db, placeholders
from .search_index import SearchIndex


@dataclass(frozen=True, slots=True)
class TagRecord:
    path: str
    color: str | None = None
    description: str = ""


@dataclass(frozen=True, slots=True)
class TagNode:
    """A tag with usage counts; ``total`` includes everything below it."""

    path: str
    direct: int
    total: int
    color: str | None = None
    description: str = ""
    children: tuple[str, ...] = field(default=())

    @property
    def depth(self) -> int:
        return self.path.count("/")

    @property
    def leaf(self) -> str:
        return self.path.rsplit("/", 1)[-1]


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

    def remove_from_item(self, item_key: str, path: str) -> None:
        with self._db.transaction():
            self._db.execute(
                "DELETE FROM item_tags WHERE item_key = ? AND tag_path = ?", (item_key, path)
            )
            self._index.refresh([item_key])

    def subtree(self, path: str) -> list[str]:
        rows = self._db.query(
            "SELECT path FROM tags WHERE path = ? OR path LIKE ? ESCAPE '\\' ORDER BY path",
            (path, _escape_like(path) + "/%"),
        )
        return [r["path"] for r in rows]

    def rename(self, old: str, new: str, now: datetime) -> int:
        """Move a tag and its whole subtree; merges into existing tags. Returns items touched."""
        old, new = normalize_tag_path(old), normalize_tag_path(new)
        if old == new or new.startswith(old + "/"):
            raise ValueError("cannot move a tag into itself")
        with self._db.transaction():
            affected = self._items_in(self.subtree(old))
            for path in self.subtree(old):
                target = self.ensure(TagRecord(new + path[len(old) :]), now)
                self._db.execute(
                    "INSERT OR IGNORE INTO item_tags (item_key, tag_path) "
                    "SELECT item_key, ? FROM item_tags WHERE tag_path = ?",
                    (target, path),
                )
            self._delete_paths(self.subtree(old))
            self._index.refresh(affected)
        return len(affected)

    def delete(self, path: str) -> int:
        """Delete a tag and everything below it (items are kept). Returns items touched."""
        with self._db.transaction():
            paths = self.subtree(normalize_tag_path(path))
            affected = self._items_in(paths)
            self._delete_paths(paths)
            self._index.refresh(affected)
        return len(affected)

    def tree(self) -> list[TagNode]:
        """All tags in path order, with direct and subtree usage counts."""
        direct = {
            r["tag_path"]: r["n"]
            for r in self._db.query(
                "SELECT tag_path, count(*) AS n FROM item_tags t "
                f"WHERE {active_sql('t', 'item_key')} GROUP BY tag_path"
            )
        }
        records = self.all()
        paths = [t.path for t in records]
        nodes = []
        for tag in records:
            below = [p for p in paths if p.startswith(tag.path + "/")]
            nodes.append(
                TagNode(
                    path=tag.path,
                    direct=direct.get(tag.path, 0),
                    total=direct.get(tag.path, 0) + sum(direct.get(p, 0) for p in below),
                    color=tag.color,
                    description=tag.description,
                    children=tuple(p for p in below if p.count("/") == tag.path.count("/") + 1),
                )
            )
        return nodes

    def most_used(self, limit: int) -> list[str]:
        rows = self._db.query(
            "SELECT tag_path FROM item_tags GROUP BY tag_path ORDER BY count(*) DESC, tag_path "
            "LIMIT ?",
            (limit,),
        )
        return [r["tag_path"] for r in rows]

    def _items_in(self, paths: list[str]) -> list[str]:
        if not paths:
            return []
        rows = self._db.query(
            "SELECT DISTINCT item_key FROM item_tags "
            f"WHERE tag_path IN ({placeholders(len(paths))})",
            paths,
        )
        return [r["item_key"] for r in rows]

    def _delete_paths(self, paths: list[str]) -> None:
        for path in sorted(paths, key=len, reverse=True):
            self._db.execute("DELETE FROM tags WHERE path = ?", (path,))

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


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
