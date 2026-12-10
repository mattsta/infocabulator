"""Human organization: status, priority, notes, titles, tags, window names, saved views."""

from __future__ import annotations

from dataclasses import dataclass

from ..domain.identity import identify
from ..domain.models import Item, ItemStatus, SavedView
from ..domain.query import parse_query
from ..domain.tags import normalize_tag_path
from ..domain.time import Clock, utcnow
from ..storage import Store
from ..storage.events import Event, EventKind


class NotFound(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class ItemEdit:
    """Fields to change; ``None`` means leave alone."""

    status: ItemStatus | None = None
    priority: int | None = None
    notes: str | None = None
    title: str | None = None  # "" clears a user title
    add_tags: tuple[str, ...] = ()
    remove_tags: tuple[str, ...] = ()


class CurationService:
    def __init__(self, store: Store, clock: Clock = utcnow) -> None:
        self._store = store
        self._clock = clock

    # -- items ------------------------------------------------------------------
    def key_for_url(self, url: str) -> str:
        return identify(url).key

    def edit_item(self, key: str, edit: ItemEdit) -> Item:
        now = self._clock()
        store = self._store
        with store.db.transaction():
            item = store.items.get(key)
            if item is None:
                raise NotFound(key)
            updated = item.curate(now, status=edit.status, priority=edit.priority, notes=edit.notes)
            if edit.title is not None:
                updated = updated.rename(edit.title, now)
            if updated != item:
                store.items.save(updated)
            events = []
            if updated.status != item.status:
                events.append(Event(now, EventKind.STATUS, key, detail=updated.status.value))
            if edit.add_tags:
                before = set(store.tags.tags_for([key]).get(key, ()))
                store.tags.add_to_item(key, edit.add_tags, now)
                after = set(store.tags.tags_for([key]).get(key, ()))
                events += [
                    Event(now, EventKind.TAGGED, key, detail=t) for t in sorted(after - before)
                ]
            store.events.record(events)
            for path in edit.remove_tags:
                store.tags.remove_from_item(key, normalize_tag_path(path))
        return updated

    def edit_by_url(self, url: str, edit: ItemEdit) -> Item:
        """For actions on a tab the server may not have seen yet (e.g. a fresh tab)."""
        identity = identify(url)
        with self._store.db.transaction():
            if self._store.items.get(identity.key) is None:
                self._store.items.save(Item.discovered(identity, self._clock()))
            return self.edit_item(identity.key, edit)

    # -- tags ---------------------------------------------------------------------
    def rename_tag(self, old: str, new: str) -> int:
        return self._store.tags.rename(old, new, self._clock())

    def delete_tag(self, path: str) -> int:
        return self._store.tags.delete(path)

    # -- windows --------------------------------------------------------------------
    def name_window(self, agent_id: str, window_uid: str, name: str, purpose: str = "") -> None:
        if not self._store.sessions.rename_window(agent_id, window_uid, name, purpose):
            raise NotFound(f"{agent_id}/{window_uid}")

    # -- saved views ------------------------------------------------------------------
    def save_view(
        self, name: str, query: str, description: str = "", columns: tuple[str, ...] = ()
    ) -> SavedView:
        name = " ".join(name.split())
        if not name:
            raise ValueError("a view needs a name")
        parse_query(query)  # validates nothing raises; unknown tokens become terms
        now = self._clock()
        existing = self._store.views.get(name)
        view = SavedView(
            name=name,
            query=query.strip(),
            description=description.strip(),
            created_at=existing.created_at if existing else now,
            updated_at=now,
            columns=columns,
        )
        self._store.views.save(view)
        return view

    def delete_view(self, name: str) -> bool:
        return self._store.views.delete(name)


@dataclass(frozen=True, slots=True)
class TriageState:
    item: Item | None
    remaining: int


class TriageService:
    """One inbox item at a time: open tabs first (they cost attention now), then oldest."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def next(self, skip: frozenset[str] = frozenset()) -> TriageState:
        inbox = parse_query("is:inbox sort:oldest")
        open_inbox = parse_query("is:inbox is:open sort:oldest")
        candidates = self._store.finder.find(open_inbox, len(skip) + 1)
        candidates += self._store.finder.find(inbox, len(skip) + 1)
        item = next((i for i in candidates if i.key not in skip), None)
        remaining = self._store.db.scalar(
            "SELECT count(*) FROM items WHERE status = 'inbox' AND kind != 'internal'"
        )
        return TriageState(item, remaining)
