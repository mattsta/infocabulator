"""Owns the FTS5 table. Nobody else reads or writes ``items_fts`` (ADR-0002)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from .database import Database

_MIN_TRIGRAM = 3


class SearchIndex:
    def __init__(self, db: Database) -> None:
        self._db = db

    def refresh(self, keys: Iterable[str]) -> None:
        with self._db.transaction():
            for key in keys:
                self._db.execute("DELETE FROM items_fts WHERE key = ?", (key,))
                self._db.execute(
                    """
                    INSERT INTO items_fts (key, title, channel, url, tags, notes)
                    SELECT i.key, coalesce(i.title, ''), coalesce(i.channel, ''), i.url,
                           coalesce((SELECT group_concat(t.tag_path, ' ')
                                     FROM item_tags t WHERE t.item_key = i.key), ''),
                           i.notes
                    FROM items i WHERE i.key = ?
                    """,
                    (key,),
                )

    def rebuild(self) -> None:
        with self._db.transaction():
            self._db.execute("DELETE FROM items_fts")
            keys = [row["key"] for row in self._db.query("SELECT key FROM items")]
            self.refresh(keys)

    def search(self, terms: Sequence[str], limit: int) -> list[str]:
        """Return item keys matching *all* terms, best first."""
        long_terms = [t for t in terms if len(t) >= _MIN_TRIGRAM]
        short_terms = [t for t in terms if 0 < len(t) < _MIN_TRIGRAM]
        if not long_terms and not short_terms:
            return []

        clauses: list[str] = []
        params: list[object] = []
        if long_terms:
            clauses.append("items_fts MATCH ?")
            params.append(" AND ".join(_quote(t) for t in long_terms))
        for term in short_terms:
            like = "%" + _escape_like(term) + "%"
            clauses.append(
                "(title LIKE ? ESCAPE '\\' OR channel LIKE ? ESCAPE '\\' "
                "OR tags LIKE ? ESCAPE '\\')"
            )
            params.extend([like, like, like])
        order = "bm25(items_fts, 0.0, 10.0, 5.0, 1.0, 3.0, 2.0)" if long_terms else "rowid DESC"
        sql = f"SELECT key FROM items_fts WHERE {' AND '.join(clauses)} ORDER BY {order} LIMIT ?"
        params.append(limit)
        return [row["key"] for row in self._db.query(sql, params)]


def _quote(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
