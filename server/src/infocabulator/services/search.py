"""Query → ranked hits, each with every place the item is (or was last) open."""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..domain.models import Item, PlacementView
from ..domain.query import ItemQuery, Sort, parse_query
from ..storage import Store


@dataclass(frozen=True, slots=True)
class SearchHit:
    item: Item
    placements: tuple[PlacementView, ...]

    @property
    def is_open(self) -> bool:
        return any(p.window_open for p in self.placements)


class SearchService:
    def __init__(self, store: Store) -> None:
        self._store = store

    def search(self, text: str, limit: int = 50, *, sort: Sort | None = None) -> list[SearchHit]:
        """Search with the query language (see ``domain/query.py``)."""
        return self.run(parse_query(text).with_sort(sort), limit)

    def run(self, query: ItemQuery, limit: int = 50) -> list[SearchHit]:
        ranked = self._store.index.search(query.terms, 2000) if query.terms else None
        open_first = query.is_open is None and query.effective_sort in (Sort.RELEVANCE, Sort.RECENT)
        items = self._store.finder.find(query, limit * 3 if open_first else limit, ranked)
        hits = self._hydrate(items)
        if open_first:
            hits.sort(key=lambda h: not h.is_open)  # stable: keeps order within groups
        return hits[:limit]

    def duplicates(self, limit: int = 500) -> list[SearchHit]:
        """Items open in more than one tab."""
        keys = self._store.sessions.duplicated_item_keys(limit)
        found = self._store.items.get_many(keys)
        return self._hydrate([found[k] for k in keys if k in found])

    def unavailable(self, limit: int = 500) -> list[SearchHit]:
        """Deleted / private / 404 content, still-open first."""
        hits = self._hydrate(self._store.items.with_resolution("unavailable", limit))
        hits.sort(key=lambda h: not h.is_open)
        return hits

    def get(self, key: str) -> SearchHit | None:
        item = self._store.items.get(key)
        return self._hydrate([item])[0] if item else None

    def _hydrate(self, items: list[Item]) -> list[SearchHit]:
        keys = [i.key for i in items]
        placements = self._store.sessions.placements_for_items(keys)
        tags = self._store.tags.tags_for(keys)
        return [
            SearchHit(
                item=_with_tags(item, tags.get(item.key, ())),
                placements=tuple(placements.get(item.key, ())),
            )
            for item in items
        ]


def _with_tags(item: Item, tags: tuple[str, ...]) -> Item:
    return replace(item, tags=tags) if tags else item
