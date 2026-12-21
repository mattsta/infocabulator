"""Import an archive: replace the library, or merge it into the current one."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from ..domain.models import Agent, Item, Placement, SavedView, StashEntry, WindowRecord
from ..domain.time import Clock, utcnow
from ..storage import Store
from ..storage.tags import TagRecord
from .archive import Archive, ArchiveItem


class ImportMode(StrEnum):
    MERGE = "merge"
    REPLACE = "replace"


@dataclass(frozen=True, slots=True)
class ImportReport:
    items_created: int
    items_merged: int
    tags: int
    windows: int
    tabs: int


def import_archive(
    store: Store, archive: Archive, mode: ImportMode = ImportMode.MERGE, clock: Clock = utcnow
) -> ImportReport:
    now = clock()
    created = merged = tabs = windows = 0
    with store.db.transaction():
        if mode is ImportMode.REPLACE:
            store.sessions.delete_all()
            store.tags.delete_all()
            store.items.delete_all()
            store.views.delete_all()
            store.stashes.delete_all()

        for view in archive.views:
            store.views.save(
                SavedView(view.name, view.query, now, now, view.description, tuple(view.columns))
            )

        for tag in archive.tags:
            store.tags.ensure(TagRecord(tag.path, tag.color, tag.description), now)

        existing = store.items.get_many(i.key for i in archive.items)
        existing_tags = store.tags.tags_for(existing)
        to_save: list[Item] = []
        for incoming in archive.items:
            item = _to_item(incoming)
            if current := existing.get(item.key):
                current = replace(current, tags=existing_tags.get(item.key, ()))
                to_save.append(current.merged_with(item))
                merged += 1
            else:
                to_save.append(item)
                created += 1
        store.items.save(*to_save)
        for item in to_save:
            if item.tags:
                store.tags.add_to_item(item.key, item.tags, now)

        known_keys = {i.key for i in to_save} | set(existing)
        for agent in archive.agents:
            store.sessions.upsert_agent(
                Agent(
                    agent.agent_id,
                    agent.last_seen_at,
                    agent.label,
                    agent.browser,
                    machine=agent.machine,
                    platform=agent.platform,
                )
            )
            for window in agent.windows:
                # Imported layouts describe another place/time — never "open" here.
                store.sessions.upsert_window(
                    WindowRecord(
                        agent_id=agent.agent_id,
                        window_uid=window.window_uid,
                        last_seen_at=window.last_seen_at,
                        name=window.name,
                        purpose=window.purpose,
                        is_open=False,
                    ),
                    keep_names=False,
                )
                windows += 1
                placements = [
                    Placement(
                        agent_id=agent.agent_id,
                        tab_uid=tab.tab_uid,
                        window_uid=window.window_uid,
                        item_key=tab.item_key,
                        index=tab.index,
                        url=tab.url,
                        seen_at=window.last_seen_at,
                        pinned=tab.pinned,
                    )
                    for tab in window.tabs
                    if tab.item_key in known_keys
                ]
                store.sessions.insert_placements(placements)
                tabs += len(placements)

        # Stashes merge by name: entries for known items are appended once.
        for stash in archive.stashes:
            stash_id = store.stashes.get_or_create(
                stash.name, now, purpose=stash.purpose, source=stash.source
            )
            store.stashes.add(
                stash_id,
                [
                    StashEntry(e.item_key, n, e.url, e.stashed_at, e.pinned)
                    for n, e in enumerate(stash.entries)
                    if e.item_key in known_keys
                ],
                now,
            )

    return ImportReport(created, merged, len(archive.tags), windows, tabs)


def _to_item(a: ArchiveItem) -> Item:
    return Item(
        key=a.key,
        kind=a.kind,
        url=a.url,
        added_at=a.added_at,
        updated_at=a.updated_at,
        title=a.title,
        title_source=a.title_source,
        channel=a.channel,
        thumbnail_url=a.thumbnail_url,
        duration_sec=a.duration_sec,
        progress_sec=a.progress_sec,
        published_at=a.published_at,
        status=a.status,
        priority=a.priority,
        notes=a.notes,
        resolution=a.resolution,
        last_seen_at=a.last_seen_at,
        first_opened_at=a.first_opened_at,
        last_viewed_at=a.last_viewed_at,
        focus_sec=a.focus_sec,
        watch_sec=a.watch_sec,
        snoozed_until=a.snoozed_until,
        tags=tuple(a.tags),
    )
