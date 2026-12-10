"""Read-only filtered item queries.

Joins across items, tags, placements and windows, so it lives apart from the
repositories that own those tables; it never writes.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..domain.models import Item
from ..domain.query import ItemQuery, SortField
from .database import Database, placeholders
from .items import _COLUMNS, _from_row

_OPEN = (
    "EXISTS (SELECT 1 FROM placements p JOIN windows w USING (agent_id, window_uid) "
    "WHERE p.item_key = i.key AND w.is_open = 1)"
)

# SQL expression per sortable field. NULLs always sort last, whatever the direction.
_SORT_EXPR = {
    SortField.TITLE: "lower(coalesce(i.title, i.url))",
    SortField.SITE: "host(i.url)",
    SortField.CHANNEL: "lower(i.channel)",
    SortField.STATUS: (
        "CASE i.status WHEN 'inbox' THEN 0 WHEN 'queued' THEN 1 WHEN 'watching' THEN 2 "
        "WHEN 'done' THEN 3 ELSE 4 END"
    ),
    SortField.PRIORITY: "i.priority",
    SortField.LENGTH: "i.duration_sec",
    SortField.REMAINING: "i.duration_sec - coalesce(i.progress_sec, 0)",
    SortField.PROGRESS: "CAST(i.progress_sec AS REAL) / nullif(i.duration_sec, 0)",
    SortField.ADDED: "i.added_at",
    SortField.UPDATED: "i.updated_at",
    SortField.SEEN: "i.last_seen_at",
    SortField.ACCESSED: "(SELECT max(p.last_accessed) FROM placements p WHERE p.item_key = i.key)",
    SortField.PUBLISHED: "i.published_at",
}


class ItemFinder:
    def __init__(self, db: Database) -> None:
        self._db = db

    def find(
        self,
        query: ItemQuery,
        limit: int,
        ranked_keys: Sequence[str] | None = None,
        offset: int = 0,
    ) -> list[Item]:
        """Items matching the structured filters.

        ``ranked_keys`` (full-text hits, best first) restricts the result and, for
        relevance sorting, defines the order.
        """
        if ranked_keys is not None and not ranked_keys:
            return []
        where, params = self._where(query, ranked_keys)
        sort = query.effective_sort
        sql = f"SELECT {_columns_prefixed(_COLUMNS)} FROM items i WHERE {where}"
        if sort.field is SortField.RELEVANCE and ranked_keys is not None:
            rows = self._db.query(sql, params)
            rank = {key: n for n, key in enumerate(ranked_keys)}
            items = sorted((_from_row(r) for r in rows), key=lambda item: rank[item.key])
            return items[offset : offset + limit]

        expr = _SORT_EXPR.get(sort.field, _SORT_EXPR[SortField.SEEN])
        direction = "DESC" if sort.descending else "ASC"
        sql += f" ORDER BY ({expr}) IS NULL, ({expr}) {direction}, i.added_at DESC LIMIT ? OFFSET ?"
        return [_from_row(r) for r in self._db.query(sql, [*params, limit, offset])]

    def count(self, query: ItemQuery, ranked_keys: Sequence[str] | None = None) -> int:
        if ranked_keys is not None and not ranked_keys:
            return 0
        where, params = self._where(query, ranked_keys)
        return self._db.scalar(f"SELECT count(*) FROM items i WHERE {where}", params)

    @staticmethod
    def _where(query: ItemQuery, ranked_keys: Sequence[str] | None) -> tuple[str, list[object]]:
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
        if query.sites:
            ors = " OR ".join("(host(i.url) = ? OR host(i.url) LIKE ?)" for _ in query.sites)
            clauses.append(f"({ors})")
            for site in query.sites:
                params.extend([site, "%." + site])
        if query.machines:
            ors = " OR ".join(
                "replace(lower(a.machine), ' ', '-') LIKE ? ESCAPE '\\' "
                "OR a.agent_id LIKE ? ESCAPE '\\'"
                for _ in query.machines
            )
            clauses.append(
                "EXISTS (SELECT 1 FROM placements p JOIN windows w USING (agent_id, window_uid) "
                "JOIN agents a USING (agent_id) "
                f"WHERE p.item_key = i.key AND w.is_open = 1 AND ({ors}))"
            )
            for machine in query.machines:
                like = _escape_like(machine) + "%"
                params.extend([like, like])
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
        return " AND ".join(clauses), params


def _columns_prefixed(columns: str) -> str:
    return ", ".join("i." + c.strip() for c in columns.split(","))


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
