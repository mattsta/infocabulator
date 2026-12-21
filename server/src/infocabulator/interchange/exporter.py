"""Export the library as a versioned archive (docs/interchange-format.md)."""

from __future__ import annotations

from .. import __version__
from ..domain.models import Item
from ..domain.time import Clock, utcnow
from ..storage import Store
from .archive import (
    Archive,
    ArchiveAgent,
    ArchiveItem,
    ArchiveSource,
    ArchiveStash,
    ArchiveStashEntry,
    ArchiveTab,
    ArchiveTag,
    ArchiveView,
    ArchiveWindow,
)


def build_archive(store: Store, clock: Clock = utcnow) -> Archive:
    items = list(store.items.iter_all())
    tags_by_item = store.tags.tags_for(i.key for i in items)
    return Archive(
        exported_at=clock(),
        source=ArchiveSource(app_version=__version__, instance_id=store.instance_id()),
        tags=[
            ArchiveTag(path=t.path, color=t.color, description=t.description)
            for t in store.tags.all()
        ],
        items=[_item(i, tags_by_item.get(i.key, ())) for i in items],
        stashes=[
            ArchiveStash(
                name=s.name,
                purpose=s.purpose,
                source=s.source,
                created_at=s.created_at,
                entries=[
                    ArchiveStashEntry(
                        item_key=e.item_key, url=e.url, pinned=e.pinned, stashed_at=e.stashed_at
                    )
                    for e in s.entries
                ],
            )
            for s in store.stashes.all()
        ],
        views=[
            ArchiveView(
                name=v.name, query=v.query, description=v.description, columns=list(v.columns)
            )
            for v in store.views.all()
        ],
        agents=[
            ArchiveAgent(
                agent_id=agent.agent_id,
                label=agent.label,
                browser=agent.browser,
                machine=agent.machine,
                platform=agent.platform,
                last_seen_at=agent.last_seen_at,
                windows=[
                    ArchiveWindow(
                        window_uid=w.window_uid,
                        name=w.name,
                        purpose=w.purpose,
                        is_open=w.is_open,
                        last_seen_at=w.last_seen_at,
                        tabs=[
                            ArchiveTab(
                                tab_uid=p.tab_uid,
                                index=p.index,
                                item_key=p.item_key,
                                url=p.url,
                                pinned=p.pinned,
                            )
                            for p in store.sessions.placements_in_window(
                                agent.agent_id, w.window_uid
                            )
                        ],
                    )
                    for w in store.sessions.windows(agent.agent_id)
                ],
            )
            for agent in store.sessions.agents()
        ],
    )


def _item(item: Item, tags: tuple[str, ...]) -> ArchiveItem:
    return ArchiveItem(
        key=item.key,
        kind=item.kind,
        url=item.url,
        title=item.title,
        title_source=item.title_source,
        channel=item.channel,
        thumbnail_url=item.thumbnail_url,
        duration_sec=item.duration_sec,
        progress_sec=item.progress_sec,
        published_at=item.published_at,
        status=item.status,
        priority=item.priority,
        notes=item.notes,
        tags=list(tags),
        resolution=item.resolution,
        added_at=item.added_at,
        updated_at=item.updated_at,
        last_seen_at=item.last_seen_at,
        first_opened_at=item.first_opened_at,
        last_viewed_at=item.last_viewed_at,
        focus_sec=item.focus_sec,
        watch_sec=item.watch_sec,
        snoozed_until=item.snoozed_until,
    )
