"""Query → ranked hits, each with every place the item is (or was last) open."""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..domain.models import Item, PlacementView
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

    def search(self, query: str, limit: int = 50) -> list[SearchHit]:
        terms = query.split()
        if terms:
            # Over-fetch so open-first re-ranking still has the best closed matches.
            keys = self._store.index.search(terms, limit * 3)
            found = self._store.items.get_many(keys)
            items = [found[k] for k in keys if k in found]
        else:
            items = self._store.items.recent(limit * 3)
        hits = self._hydrate(items)
        hits.sort(key=lambda h: not h.is_open)  # stable: keeps relevance order within groups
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
