"""Read-only filtered item queries.

Joins across items, tags, placements and windows, so it lives apart from the
repositories that own those tables; it never writes.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from ..domain.models import Item
from ..domain.query import DateField, ItemQuery, SortField
from .database import Database, dt_to_db, placeholders
from .items import _COLUMNS, _from_row
from .search_index import SearchIndex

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
    SortField.ATTENTION: "nullif(i.focus_sec, 0)",
    SortField.WATCHED: "nullif(i.watch_sec, 0)",
    SortField.ADDED: "i.added_at",
    SortField.OPENED: "i.first_opened_at",
    SortField.UPDATED: "i.updated_at",
    SortField.SEEN: "i.last_seen_at",
    SortField.ACCESSED: "i.last_viewed_at",
    SortField.PUBLISHED: "i.published_at",
}


MAX_TEXT_MATCHES = 2000


# "viewed" falls back to when it was added: never viewed counts as idle since then.
_DATE_COLUMN = {
    DateField.ADDED: "i.added_at",
    DateField.OPENED: "i.first_opened_at",
    DateField.VIEWED: "coalesce(i.last_viewed_at, i.added_at)",
    DateField.PUBLISHED: "i.published_at",
}


class ItemFinder:
    """The single way to turn an ``ItemQuery`` into items — free text included.

    Free-text terms are always applied (via the FTS index), so no caller can
    accidentally act on "everything matching the filters" while ignoring the words.
    """

    def __init__(self, db: Database, index: SearchIndex, content=None) -> None:
        self._db = db
        self._index = index
        self._content = content  # ContentRepository: page text / digest (M7.3)

    def ranked_keys(self, query: ItemQuery) -> list[str] | None:
        """Full-text matches, best first; ``None`` when the query has no terms.

        Title/channel/tag matches rank above matches found only inside page content.
        """
        if not query.terms:
            return None
        keys = self._index.search(query.terms, MAX_TEXT_MATCHES)
        if self._content is not None:
            seen = set(keys)
            keys += [
                k
                for k in self._content.search(list(query.terms), MAX_TEXT_MATCHES)
                if k not in seen
            ]
        return keys

    def find(
        self,
        query: ItemQuery,
        limit: int,
        ranked_keys: Sequence[str] | None = None,
        offset: int = 0,
        now: datetime | None = None,
    ) -> list[Item]:
        """Items matching the query (terms and filters).

        ``ranked_keys`` may be passed when the caller already ran the full-text
        search; otherwise it is computed here.
        """
        if ranked_keys is None:
            ranked_keys = self.ranked_keys(query)
        if ranked_keys is not None and not ranked_keys:
            return []
        where, params = self._where(query, ranked_keys, now)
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

    def count(
        self,
        query: ItemQuery,
        ranked_keys: Sequence[str] | None = None,
        now: datetime | None = None,
    ) -> int:
        if ranked_keys is None:
            ranked_keys = self.ranked_keys(query)
        if ranked_keys is not None and not ranked_keys:
            return 0
        where, params = self._where(query, ranked_keys, now)
        return self._db.scalar(f"SELECT count(*) FROM items i WHERE {where}", params)

    @staticmethod
    def _where(
        query: ItemQuery, ranked_keys: Sequence[str] | None, now: datetime | None = None
    ) -> tuple[str, list[object]]:
        """``now`` anchors relative dates (``added:7d``); services pass their clock."""
        now = now or datetime.now(UTC)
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
        if query.is_stashed is not None:
            exists = "EXISTS (SELECT 1 FROM stash_items s WHERE s.item_key = i.key)"
            clauses.append(exists if query.is_stashed else f"NOT {exists}")
        for date in query.dates:
            cutoff = dt_to_db(now - timedelta(days=date.days))
            column = _DATE_COLUMN[date.field]
            if date.older:
                clauses.append(f"{column} < ?")
            else:
                clauses.append(f"{column} >= ?")
            params.append(cutoff)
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
