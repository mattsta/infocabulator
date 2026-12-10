"""Query → ranked hits, each with every place the item is (or was last) open."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from ..domain.models import Item, PlacementView
from ..domain.query import RECENT, RELEVANCE, ItemQuery, SortSpec, parse_query
from ..storage import Store


@dataclass(frozen=True, slots=True)
class SearchHit:
    item: Item
    placements: tuple[PlacementView, ...]
    stashes: tuple[tuple[int, str], ...] = ()  # (stash id, name) — M5

    @property
    def is_open(self) -> bool:
        return any(p.window_open for p in self.placements)

    @property
    def last_accessed(self) -> datetime | None:
        """When Firefox last showed this item in any tab."""
        times = [p.placement.last_accessed for p in self.placements if p.placement.last_accessed]
        return max(times, default=None)


@dataclass(frozen=True, slots=True)
class SearchPage:
    hits: list[SearchHit]
    total: int
    offset: int
    limit: int

    @property
    def has_more(self) -> bool:
        return self.offset + len(self.hits) < self.total


class SearchService:
    def __init__(self, store: Store) -> None:
        self._store = store

    def search(
        self, text: str, limit: int = 50, *, sort: SortSpec | None = None
    ) -> list[SearchHit]:
        """Search with the query language (see ``domain/query.py``)."""
        return self.run(parse_query(text).with_sort(sort), limit)

    def run(self, query: ItemQuery, limit: int = 50) -> list[SearchHit]:
        return self.page(query, limit).hits

    def page(self, query: ItemQuery, limit: int = 50, offset: int = 0) -> SearchPage:
        ranked = self._store.finder.ranked_keys(query)
        # Open tabs float up only for the two "no explicit order" sorts.
        open_first = (
            offset == 0
            and query.is_open is None
            and query.effective_sort in (RELEVANCE, RECENT)
            and query.sort is None
        )
        fetch = limit * 3 if open_first else limit
        hits = self.hydrate(self._store.finder.find(query, fetch, ranked, offset))
        if open_first:
            hits.sort(key=lambda h: not h.is_open)  # stable: keeps order within groups
        total = self._store.finder.count(query, ranked)
        return SearchPage(hits[:limit], total, offset, limit)

    def duplicates(self, limit: int = 500) -> list[SearchHit]:
        """Items open in more than one tab."""
        keys = self._store.sessions.duplicated_item_keys(limit)
        found = self._store.items.get_many(keys)
        return self.hydrate([found[k] for k in keys if k in found])

    def unavailable(self, limit: int = 500) -> list[SearchHit]:
        """Deleted / private / 404 content, still-open first."""
        hits = self.hydrate(self._store.items.with_resolution("unavailable", limit))
        hits.sort(key=lambda h: not h.is_open)
        return hits

    def get(self, key: str) -> SearchHit | None:
        item = self._store.items.get(key)
        return self.hydrate([item])[0] if item else None

    def hydrate(self, items: list[Item]) -> list[SearchHit]:
        keys = [i.key for i in items]
        placements = self._store.sessions.placements_for_items(keys)
        tags = self._store.tags.tags_for(keys)
        stashes = self._store.stashes.memberships(keys)
        return [
            SearchHit(
                item=_with_tags(item, tags.get(item.key, ())),
                placements=tuple(placements.get(item.key, ())),
                stashes=tuple(stashes.get(item.key, ())),
            )
            for item in items
        ]


def _with_tags(item: Item, tags: tuple[str, ...]) -> Item:
    return replace(item, tags=tags) if tags else item
