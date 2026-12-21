"""Declutter (M5): close tabs without fear.

Every destructive browser action here *records first, then closes*: tabs go into a
named stash (item, position, resume URL, where they came from) before the close
command is sent, so a failed or offline close never loses anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from ..domain.models import Placement, StashEntry
from ..domain.query import ItemQuery
from ..domain.time import Clock, utcnow
from ..storage import Store
from ..storage.events import Event, EventKind
from .actions import BrowserActions, reading_position
from .hub import Outcome

if TYPE_CHECKING:
    from ..services.journal import ActionJournal

LOOSE = "Loose tabs"


def _really_closed(
    placements: list[Placement], by_agent: dict[str, list[str]], outcomes: list[Outcome]
) -> list[Placement]:
    """Only tabs whose close was done or queued — the journal must not reopen tabs that
    never closed (a browser that didn't answer)."""
    done = {a for a, o in zip(by_agent, outcomes, strict=True) if o.ok or o.queued}
    return [p for p in placements if p.agent_id in done]


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class StashReport:
    stash_id: int | None
    name: str
    stashed: int
    closed: Outcome | None
    action_id: int | None = None  # journal entry, for Undo (M9.2)

    @property
    def ok(self) -> bool:
        return self.stashed > 0


class Declutter:
    def __init__(
        self,
        store: Store,
        actions: BrowserActions,
        clock: Clock = utcnow,
        journal: ActionJournal | None = None,
    ) -> None:
        self._store = store
        self._actions = actions
        self._clock = clock
        self._journal = journal
        # id of the journal entry the last call recorded (one event loop: no races)
        self.last_action: int | None = None

    def _record(self, *args, **kwargs) -> int | None:
        self.last_action = self._journal.record(*args, **kwargs) if self._journal else None
        return self.last_action

    # -- stash -------------------------------------------------------------------------------
    async def stash_tabs(
        self, agent_id: str, tab_uids: list[str], *, into: str = "", purpose: str = ""
    ) -> StashReport:
        placements = self._store.sessions.placements_by_uids(agent_id, tab_uids)
        return await self._stash(agent_id, placements, into or LOOSE, purpose)

    async def stash_window(self, agent_id: str, window_uid: str) -> StashReport:
        window = self._store.sessions.window(agent_id, window_uid)
        if window is None:
            return StashReport(None, "", 0, None)
        placements = self._store.sessions.placements_in_window(agent_id, window_uid)
        agent = self._store.sessions.agent(agent_id)
        default = (
            f"{agent.short_name if agent else 'Browser'} window {self._clock():%Y-%m-%d %H:%M}"
        )
        return await self._stash(
            agent_id,
            placements,
            window.name or default,
            window.purpose,
            close=window.is_open,
        )

    async def stash_matching(self, agent_id: str, query: ItemQuery, into: str) -> StashReport:
        items = self._store.finder.find(query, 5000, now=self._clock())
        tabs = self._store.sessions.open_tabs_of_items(agent_id, [i.key for i in items])
        return await self._stash(agent_id, tabs, into or LOOSE, "")

    async def _stash(
        self,
        agent_id: str,
        placements: list[Placement],
        name: str,
        purpose: str,
        *,
        close: bool = True,
        record: bool = True,
    ) -> StashReport:
        if not placements:
            return StashReport(None, name, 0, None)
        now = self._clock()
        items = self._store.items.get_many(p.item_key for p in placements)
        source = self._describe_source(agent_id, placements)
        with self._store.db.transaction():
            stash_id = self._store.stashes.get_or_create(name, now, purpose=purpose, source=source)
            added = self._store.stashes.add(
                stash_id,
                [
                    StashEntry(
                        item_key=p.item_key,
                        index=n,
                        url=items[p.item_key].resume_url if p.item_key in items else p.url,
                        stashed_at=now,
                        pinned=p.pinned,
                    )
                    for n, p in enumerate(placements)
                ],
                now,
            )
            self._store.events.record(
                Event(now, EventKind.STASHED, p.item_key, agent_id, detail=name) for p in placements
            )
        closed = (
            await self._actions.close_tabs(agent_id, [p.tab_uid for p in placements])
            if close
            else None
        )
        stashed = added or len(placements)  # re-stashing already-stashed items still counts
        action_id = None
        if record:
            really_closed = placements if close and closed and (closed.ok or closed.queued) else []
            action_id = self._record(
                "stash",
                f"Stashed {stashed} tab{'' if stashed == 1 else 's'} in “{name}”",
                closed=really_closed,
                stash_id=stash_id,
                stashed_keys=[p.item_key for p in placements],
            )
        return StashReport(stash_id, name, stashed, closed, action_id)

    def _describe_source(self, agent_id: str, placements: list[Placement]) -> str:
        agent = self._store.sessions.agent(agent_id)
        machine = agent.short_name if agent else agent_id[:8]
        windows = {p.window_uid for p in placements}
        if len(windows) == 1:
            window = self._store.sessions.window(agent_id, next(iter(windows)))
            if window is not None:
                return f"{machine} › {window.label}"
        return f"{machine} › {len(windows)} windows"

    # -- restore ---------------------------------------------------------------------------------
    async def restore(self, stash_id: int, to_agent: str, *, keep: bool = False) -> Outcome:
        """Open a whole stash as one window; it's removed afterwards unless ``keep``."""
        stash = self._store.stashes.get(stash_id)
        if stash is None or not stash.entries:
            return Outcome(delivered=False, ok=False, error="stash is empty")
        items = self._store.items.get_many(e.item_key for e in stash.entries)
        urls = [
            items[e.item_key].resume_url if e.item_key in items else e.url for e in stash.entries
        ]
        scrolls = [reading_position(items.get(e.item_key)) for e in stash.entries]
        opened = await self._actions.open_window(to_agent, urls, stash.name, stash.purpose, scrolls)
        if opened.ok or opened.queued:
            self._store.events.record(
                Event(self._clock(), EventKind.RESTORED, e.item_key, to_agent, detail=stash.name)
                for e in stash.entries
            )
        if (opened.ok or opened.queued) and not keep:
            self._store.stashes.delete(stash_id)
        return opened

    async def restore_item(self, stash_id: int, item_key: str, to_agent: str) -> Outcome:
        stash = self._store.stashes.get(stash_id)
        entry = next((e for e in stash.entries if e.item_key == item_key), None) if stash else None
        if entry is None:
            return Outcome(delivered=False, ok=False, error="not in that stash")
        item = self._store.items.get(item_key)
        opened = await self._actions.open_url(
            to_agent,
            item.resume_url if item else entry.url,
            hold=True,
            scroll=reading_position(item),
        )
        if opened.ok or opened.queued:
            self._store.events.record(
                [Event(self._clock(), EventKind.RESTORED, item_key, to_agent, detail=stash.name)]
            )
            self._store.stashes.remove(stash_id, [item_key])
            self._store.stashes.delete_if_empty(stash_id)
        return opened

    # -- bulk ------------------------------------------------------------------------------------
    async def unload_matching(self, agent_id: str, query: ItemQuery) -> tuple[int, Outcome]:
        tabs = self._matching_tabs(agent_id, query)
        if not tabs:
            return 0, Outcome(delivered=False, ok=False, error="no open tabs match")
        return len(tabs), await self._actions.discard_tabs(agent_id, [t.tab_uid for t in tabs])

    async def gather_matching(
        self, agent_id: str, query: ItemQuery, name: str
    ) -> tuple[int, Outcome]:
        tabs = self._matching_tabs(agent_id, query)
        if not tabs:
            return 0, Outcome(delivered=False, ok=False, error="no open tabs match")
        return len(tabs), await self._actions.gather(agent_id, [t.tab_uid for t in tabs], name)

    def _matching_tabs(self, agent_id: str, query: ItemQuery) -> list[Placement]:
        items = self._store.finder.find(query, 5000, now=self._clock())
        return self._store.sessions.open_tabs_of_items(agent_id, [i.key for i in items])

    async def close_duplicates(self, item_key: str | None = None) -> tuple[int, list[Outcome]]:
        """Within each browser, keep one tab per item and close the other copies.

        The tab kept is the active one, else the most recently viewed, else the first.
        Copies on *different* machines are left alone. Returns (tabs closed, outcomes).
        """
        keys = [item_key] if item_key else self._store.sessions.duplicated_item_keys(5000)
        by_agent: dict[str, list[str]] = {}
        closing: list[Placement] = []
        for views in self._store.sessions.placements_for_items(keys).values():
            per_agent: dict[str, list[Placement]] = {}
            for v in views:
                if v.window_open:
                    per_agent.setdefault(v.placement.agent_id, []).append(v.placement)
            for agent_id, tabs in per_agent.items():
                if len(tabs) < 2:
                    continue
                keep = max(tabs, key=lambda p: (p.active, p.last_accessed or _EPOCH, -p.index))
                extra = [p for p in tabs if p.tab_uid != keep.tab_uid]
                by_agent.setdefault(agent_id, []).extend(p.tab_uid for p in extra)
                closing.extend(extra)
        outcomes = [
            await self._actions.close_tabs(agent_id, uids) for agent_id, uids in by_agent.items()
        ]
        closing = _really_closed(closing, by_agent, outcomes)
        n = len(closing)
        self._record(
            "close-duplicates", f"Closed {n} duplicate tab{'' if n == 1 else 's'}", closed=closing
        )
        return n, outcomes

    async def keep_one_of(self, keys: list[str]) -> tuple[int, list[Outcome]]:
        """Same content at different URLs: keep the most recently viewed item's tabs,
        close the open tabs of the others (in every browser)."""
        items = self._store.items.get_many(keys)
        if not items:
            return 0, []
        keep = max(items.values(), key=lambda i: (i.last_viewed_at or _EPOCH, i.added_at))
        by_agent: dict[str, list[str]] = {}
        closing: list[Placement] = []
        for views in self._store.sessions.placements_for_items(
            [k for k in keys if k != keep.key]
        ).values():
            for v in views:
                if v.window_open:
                    by_agent.setdefault(v.placement.agent_id, []).append(v.placement.tab_uid)
                    closing.append(v.placement)
        outcomes = [await self._actions.close_tabs(a, uids) for a, uids in by_agent.items()]
        closing = _really_closed(closing, by_agent, outcomes)
        self._record("keep-one", f"Kept one copy, closed {len(closing)}", closed=closing)
        return len(closing), outcomes

    async def stash_items(self, keys: list[str], into: str) -> int:
        """Stash every open tab showing any of ``keys``, in every browser."""
        by_agent: dict[str, list[str]] = {}
        for views in self._store.sessions.placements_for_items(keys).values():
            for v in views:
                if v.window_open:
                    by_agent.setdefault(v.placement.agent_id, []).append(v.placement.tab_uid)
        total = 0
        closed: list[Placement] = []
        stash_id = None
        for agent_id, uids in by_agent.items():
            placements = self._store.sessions.placements_by_uids(agent_id, uids)
            report = await self._stash(agent_id, placements, into or LOOSE, "", record=False)
            total += report.stashed
            stash_id = report.stash_id or stash_id
            closed.extend(placements)
        self._record(
            "stash",
            f"Stashed {total} tab{'' if total == 1 else 's'} in “{into or LOOSE}”",
            closed=closed,
            stash_id=stash_id,
            stashed_keys=[p.item_key for p in closed],
        )
        return total

    # -- housekeeping ------------------------------------------------------------------------------
    def forget_window(self, agent_id: str, window_uid: str) -> bool:
        window = self._store.sessions.window(agent_id, window_uid)
        if window is None or window.is_open:
            return False  # open windows are owned by the browser; close or stash them instead
        return self._store.sessions.delete_window(agent_id, window_uid)

    def forget_closed_windows(self, older_than_days: int) -> int:
        cutoff = self._clock() - timedelta(days=older_than_days)
        return self._store.sessions.forget_closed_windows(cutoff)
