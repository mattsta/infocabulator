"""Read-only filtered item queries.

Joins across items, tags, placements and windows, so it lives apart from the
repositories that own those tables; it never writes.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..domain.models import Item
from ..domain.query import ItemQuery, Sort
from .database import Database, placeholders
from .items import _COLUMNS, _from_row

_OPEN = (
    "EXISTS (SELECT 1 FROM placements p JOIN windows w USING (agent_id, window_uid) "
    "WHERE p.item_key = i.key AND w.is_open = 1)"
)

_ORDER = {
    Sort.RECENT: "i.last_seen_at DESC, i.added_at DESC",
    Sort.ADDED: "i.added_at DESC",
    Sort.OLDEST: "i.added_at ASC",
    Sort.PRIORITY: "i.priority DESC, i.added_at ASC",
    Sort.LENGTH: "i.duration_sec IS NULL, i.duration_sec ASC",
}


class ItemFinder:
    def __init__(self, db: Database) -> None:
        self._db = db

    def find(
        self, query: ItemQuery, limit: int, ranked_keys: Sequence[str] | None = None
    ) -> list[Item]:
        """Items matching the structured filters.

        ``ranked_keys`` (full-text hits, best first) restricts the result and, for
        relevance sorting, defines the order.
        """
        if ranked_keys is not None and not ranked_keys:
            return []
        clauses = ["i.kind != 'internal'"]
        params: list[object] = []
        if ranked_keys is not None:
            clauses.append(f"i.key IN ({placeholders(len(ranked_keys))})")
            params.extend(ranked_keys)
        if query.statuses:
            clauses.append(f"i.status IN ({placeholders(len(query.statuses))})")
            params.extend(s.value for s in query.statuses)
        if query.kinds:
            clauses.append(f"i.kind IN ({placeholders(len(query.kinds))})")
            params.extend(k.value for k in query.kinds)
        if query.min_priority is not None:
            clauses.append("i.priority >= ?")
            params.append(query.min_priority)
        for tag in query.tags:
            clauses.append(
                "EXISTS (SELECT 1 FROM item_tags t WHERE t.item_key = i.key "
                "AND (t.tag_path = ? OR substr(t.tag_path, 1, ?) = ?))"
            )
            params.extend([tag, len(tag) + 1, tag + "/"])
        if query.is_open is not None:
            clauses.append(_OPEN if query.is_open else f"NOT {_OPEN}")

        sort = query.effective_sort
        relevance = sort is Sort.RELEVANCE and ranked_keys is not None
        order = "" if relevance else f" ORDER BY {_ORDER.get(sort, _ORDER[Sort.RECENT])}"
        sql = (
            f"SELECT {_columns_prefixed(_COLUMNS)} FROM items i "
            f"WHERE {' AND '.join(clauses)}{order}"
        )
        if not relevance:
            sql += " LIMIT ?"
            params.append(limit)
        rows = self._db.query(sql, params)
        items = [_from_row(r) for r in rows]
        if relevance:
            rank = {key: i for i, key in enumerate(ranked_keys)}
            items.sort(key=lambda item: rank[item.key])
            items = items[:limit]
        return items


def _columns_prefixed(columns: str) -> str:
    return ", ".join("i." + c.strip() for c in columns.split(","))
