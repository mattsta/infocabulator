"""Reconcile a complete browser snapshot into items, windows and placements (ADR-0004)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta

from ..domain.durations import start_offset
from ..domain.identity import identify, same_page_new_query
from ..domain.models import Agent, Item, ObservedWindow, Placement, TitleSource, WindowRecord
from ..domain.time import Clock, utcnow
from ..domain.titles import clean_title, is_meaningful_title
from ..storage import Store
from ..storage.events import Event, EventKind


@dataclass(frozen=True, slots=True)
class SyncReport:
    windows: int
    tabs: int
    new_items: int
    updated_items: int
    queued_jobs: int
    churned: int = 0  # address-churn items forgotten (M9.7)


class SessionSync:
    def __init__(
        self,
        store: Store,
        clock: Clock = utcnow,
        on_jobs_queued: Callable[[], None] = lambda: None,
    ) -> None:
        self._store = store
        self._clock = clock
        self._on_jobs_queued = on_jobs_queued

    def _forget_churn(self, before: dict[str, str], placements: list[Placement], now) -> int:
        """A tab whose address only changed in query/fragment (map panning, filters) leaves
        its previous address behind as an item; forget it if it was brand new and untouched,
        so history doesn't fill with every intermediate URL (M9.7)."""
        candidates = _churned_keys(before, placements)
        gone = self._store.items.disposable(candidates, now - CHURN_WINDOW)
        self._store.forget_items(gone)
        return len(gone)

    def apply_snapshot(self, agent: Agent, windows: Sequence[ObservedWindow]) -> SyncReport:
        now = self._clock()
        store = self._store
        identities = {tab.tab_uid: identify(tab.url) for window in windows for tab in window.tabs}

        with store.db.transaction():
            store.sessions.upsert_agent(agent)
            before = store.sessions.open_tab_items(agent.agent_id)
            originals = store.items.get_many(i.key for i in identities.values())
            current: dict[str, Item] = dict(originals)
            placements: list[Placement] = []

            for window in windows:
                for tab in window.tabs:
                    identity = identities[tab.tab_uid]
                    item = current.get(identity.key) or Item.discovered(identity, now)
                    title = clean_title(tab.title)
                    if is_meaningful_title(title, tab.url):
                        # Unloaded tabs report whatever Firefox restored from the session.
                        source = TitleSource.SESSION if tab.discarded else TitleSource.LIVE_TAB
                        item = item.offer_title(title, source, now)
                    item = item.seed_progress(start_offset(tab.url), now)
                    item = item.observe_times(tab.created_at, tab.last_accessed)
                    current[identity.key] = item
                    placements.append(
                        Placement(
                            agent_id=agent.agent_id,
                            tab_uid=tab.tab_uid,
                            window_uid=window.window_uid,
                            item_key=identity.key,
                            index=tab.index,
                            url=tab.url,
                            seen_at=now,
                            raw_title=tab.title,
                            pinned=tab.pinned,
                            discarded=tab.discarded,
                            active=tab.active,
                            last_accessed=tab.last_accessed,
                            created_at=tab.created_at,
                        )
                    )

            changed = [item for key, item in current.items() if originals.get(key) != item]
            store.items.save(*changed)
            store.items.touch_seen(current.keys(), now)
            store.sessions.record_sightings(agent.agent_id, current.keys(), now)

            queued = sum(
                store.jobs.enqueue(item.key, now)
                for item in current.values()
                if item.needs_resolution
            )
            store.events.record(
                _session_events(agent.agent_id, before, placements, originals, current, now)
            )
            store.sessions.replace_live_state(
                agent.agent_id,
                [
                    WindowRecord(
                        agent_id=agent.agent_id,
                        window_uid=w.window_uid,
                        last_seen_at=now,
                        focused=w.focused,
                        incognito=w.incognito,
                    )
                    for w in windows
                ],
                placements,
            )

        churned = self._forget_churn(before, placements, now)
        if queued:
            self._on_jobs_queued()
        new_items = sum(1 for key in current if key not in originals)
        return SyncReport(
            churned=churned,
            windows=len(windows),
            tabs=len(placements),
            new_items=new_items,
            updated_items=len(changed) - new_items,
            queued_jobs=queued,
        )


CHURN_WINDOW = timedelta(minutes=10)


def _churned_keys(before: dict[str, str], placements: list[Placement]) -> list[str]:
    """Items a tab moved away from by changing only its address's query/fragment."""
    now_open = {p.item_key for p in placements}
    out = []
    for p in placements:
        old = before.get(p.tab_uid)
        if old and old not in now_open and same_page_new_query(old, p.item_key):
            out.append(old)
    return list(dict.fromkeys(out))


def _session_events(
    agent_id: str,
    before: dict[str, str],
    placements: list[Placement],
    originals: dict[str, Item],
    current: dict[str, Item],
    now,
) -> list[Event]:
    """added (new to the library), opened (newly in a tab here), closed (no tab here any more)."""
    events = [Event(now, EventKind.ADDED, key, agent_id) for key in current if key not in originals]
    open_before = set(before.values())
    open_now = {p.item_key for p in placements}
    events += [
        Event(now, EventKind.OPENED, p.item_key, agent_id)
        for p in placements
        if p.tab_uid not in before and p.item_key not in open_before
    ]
    events += [Event(now, EventKind.CLOSED, key, agent_id) for key in open_before - open_now]
    return events
