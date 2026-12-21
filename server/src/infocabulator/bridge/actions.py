"""Browser actions: server-side decisions projected onto browsers via primitive commands.

The hierarchy, names and groupings live in Python; this module only translates a
decision ("gather everything tagged learn/rust into a group", "bring this video
from the studio machine to this laptop") into commands the extensions execute
(ADR-0009). Commands for an offline browser can wait in the outbox (M4).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ..domain.identity import ItemKind
from ..domain.models import WindowRecord
from ..domain.query import ItemQuery
from ..domain.time import Clock, utcnow
from ..storage import Store
from .hub import AgentHub, Outcome
from .protocol import Command

log = logging.getLogger(__name__)

TAB_GROUPS = "tab_groups"
GROUP_COLORS = ("blue", "cyan", "green", "yellow", "orange", "red", "pink", "purple", "grey")
QUEUEABLE = frozenset({"open", "open_window", "close", "discard"})


@dataclass(frozen=True, slots=True)
class MoveReport:
    """Result of an action that may touch several browsers."""

    opened: Outcome
    closed: list[Outcome]

    @property
    def ok(self) -> bool:
        return self.opened.ok or self.opened.queued


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class ReadJob:
    total: int
    started_at: datetime
    done: int = 0
    failed: int = 0
    finished: bool = False


@dataclass(frozen=True, slots=True)
class OpenResult:
    action: str  # "focused" | "opened" | "none"
    ok: bool
    where: str = ""
    also_open: tuple[str, ...] = ()
    error: str | None = None

    @classmethod
    def of(cls, action: str, outcome: Outcome, where: str, also_open=()) -> OpenResult:
        return cls(action, outcome.ok, where, tuple(also_open), outcome.error)


def reading_position(item) -> float | None:
    """Scroll fraction to restore for an article you've started (None for videos/unknown)."""
    if item is None or item.kind is not ItemKind.PAGE or not item.progress_sec:
        return None
    ratio = item.progress_ratio
    return round(ratio, 4) if ratio is not None and 0 < ratio < 0.98 else None


class BrowserActions:
    def __init__(
        self, store: Store, hub: AgentHub, clock: Clock = utcnow, command_ttl_hours: float = 24
    ) -> None:
        self._store = store
        self._hub = hub
        self._clock = clock
        self._ttl = timedelta(hours=command_ttl_hours)
        self.reading: dict[str, ReadJob] = {}  # agent → last/current read_tabs job

    # -- dispatch -------------------------------------------------------------------
    async def _send(self, agent_id: str, command: Command, *, hold: bool = False) -> Outcome:
        """Deliver now, or (``hold`` and offline) keep it until the browser returns."""
        if self._hub.is_connected(agent_id) or not hold or command.op not in QUEUEABLE:
            return await self._hub.request(agent_id, command)
        now = self._clock()
        self._store.outbox.put(
            command.command_id, agent_id, command.model_dump_json(), now, now + self._ttl
        )
        return Outcome.held()

    async def on_agent_ready(self, agent_id: str) -> None:
        """After a browser's first snapshot: restore window names, flush its outbox."""
        await self.show_all_window_names(agent_id)
        for queued in self._store.outbox.pending(agent_id, self._clock()):
            command = Command.model_validate_json(queued.payload)
            outcome = await self._hub.request(agent_id, command)
            if outcome.delivered:
                self._store.outbox.remove(queued.command_id)
            if not outcome.ok:
                log.warning("queued %s for %s failed: %s", command.op, agent_id, outcome.error)

    # -- single-browser primitives ---------------------------------------------------
    async def focus_tab(self, agent_id: str, tab_uid: str) -> Outcome:
        return await self._send(agent_id, Command(op="activate", tab_uid=tab_uid))

    async def open_url(
        self, agent_id: str, url: str, *, hold: bool = False, scroll: float | None = None
    ) -> Outcome:
        return await self._send(
            agent_id, Command(op="open", url=url, scroll_fraction=scroll), hold=hold
        )

    async def close_tabs(self, agent_id: str, tab_uids: list[str], *, hold: bool = True) -> Outcome:
        return await self._send(agent_id, Command(op="close", tab_uids=tab_uids), hold=hold)

    async def discard_tabs(
        self, agent_id: str, tab_uids: list[str], *, hold: bool = True
    ) -> Outcome:
        return await self._send(agent_id, Command(op="discard", tab_uids=tab_uids), hold=hold)

    async def show_window_name(self, agent_id: str, window_uid: str) -> Outcome:
        window = self._store.sessions.window(agent_id, window_uid)
        if window is None or not window.is_open:
            return Outcome(delivered=False, ok=False, error="window is not open")
        return await self._send(
            agent_id, Command(op="set_window_title", window_uid=window_uid, title=window.name)
        )

    async def show_all_window_names(self, agent_id: str) -> None:
        """After (re)connect: browsers forget title prefixes on restart."""
        for window in self._store.sessions.windows(agent_id):
            if window.is_open and window.name:
                await self.show_window_name(agent_id, window.window_uid)

    async def group_matching(self, agent_id: str, query: ItemQuery, title: str) -> Outcome:
        """Gather this browser's open tabs matching ``query`` into one native tab group."""
        if TAB_GROUPS not in self._hub.capabilities(agent_id):
            return Outcome(delivered=False, ok=False, error="this browser has no tab-group API")
        items = self._store.finder.find(query, 1000)
        tabs = self._store.sessions.open_tabs_of_items(agent_id, [i.key for i in items])
        if not tabs:
            return Outcome(delivered=False, ok=False, error="no open tabs match")
        color = GROUP_COLORS[sum(map(ord, title)) % len(GROUP_COLORS)]
        return await self._send(
            agent_id,
            Command(op="group_tabs", tab_uids=[t.tab_uid for t in tabs], title=title, color=color),
        )

    # -- read unloaded tabs (M7.5) --------------------------------------------------------
    def unread_tabs(self, agent_id: str) -> list:
        """Unloaded tabs whose content has never been captured."""
        tabs = self._store.sessions.unloaded_tabs(agent_id)
        captured = self._store.content.captured_keys([t.item_key for t in tabs])
        return [t for t in tabs if t.item_key not in captured]

    async def read_tabs(self, agent_id: str, limit: int = 0, concurrency: int = 3) -> Outcome:
        tabs = self.unread_tabs(agent_id)
        if limit > 0:
            tabs = tabs[:limit]
        if not tabs:
            return Outcome(delivered=False, ok=False, error="nothing left to read")
        self.reading[agent_id] = ReadJob(total=len(tabs), started_at=self._clock())
        return await self._send(
            agent_id,
            Command(
                op="read_tabs",
                tab_uids=[t.tab_uid for t in tabs],
                concurrency=max(1, min(concurrency, 6)),
            ),
        )

    async def cancel_reading(self, agent_id: str) -> Outcome:
        return await self._send(agent_id, Command(op="read_tabs_cancel"))

    def note_read_progress(self, agent_id: str, done: int, total: int, failed: int, finished: bool):
        job = self.reading.get(agent_id) or ReadJob(total=total, started_at=self._clock())
        self.reading[agent_id] = ReadJob(
            total=total, started_at=job.started_at, done=done, failed=failed, finished=finished
        )

    # -- "open" without making copies (M8) ----------------------------------------------
    async def open_item(
        self, item_key: str, *, agent_id: str | None = None, tab_uid: str | None = None
    ) -> OpenResult:
        """Bring an item up without duplicating it.

        Already open in the browser you're using → focus that tab. Open only on other
        machines → open it here (videos resume) and say where else it is. No browser
        connected → ``none``: the caller falls back to an ordinary link.
        """
        if agent_id and tab_uid and self._hub.is_connected(agent_id):
            outcome = await self.focus_tab(agent_id, tab_uid)
            return OpenResult.of("focused", outcome, self._where(agent_id, tab_uid))
        item = self._store.items.get(item_key)
        if item is None:
            return OpenResult("none", ok=False, error="no such item")
        here = self._hub.current_agent()
        views = [
            v
            for v in self._store.sessions.placements_for_items([item_key]).get(item_key, [])
            if v.window_open
        ]
        mine = [v for v in views if v.placement.agent_id == here]
        if mine:
            best = max(
                mine,
                key=lambda v: (v.placement.active, v.placement.last_accessed or _EPOCH),
            )
            outcome = await self.focus_tab(here, best.placement.tab_uid)
            return OpenResult.of("focused", outcome, best.where)
        elsewhere = [v.where for v in views]
        if here is None:
            connected = [v for v in views if self._hub.is_connected(v.placement.agent_id)]
            if connected:  # nothing local to open into: focus where it is
                v = connected[0]
                outcome = await self.focus_tab(v.placement.agent_id, v.placement.tab_uid)
                return OpenResult.of("focused", outcome, v.where)
            return OpenResult("none", ok=False, error="no browser connected")
        outcome = await self.open_url(here, item.resume_url, scroll=reading_position(item))
        return OpenResult.of("opened", outcome, "", also_open=elsewhere)

    def _where(self, agent_id: str, tab_uid: str) -> str:
        placement = next(iter(self._store.sessions.placements_by_uids(agent_id, [tab_uid])), None)
        if placement is None:
            return ""
        views = self._store.sessions.placements_for_items([placement.item_key])
        return next(
            (v.where for v in views.get(placement.item_key, []) if v.placement.tab_uid == tab_uid),
            "",
        )

    async def group_items(self, agent_id: str, keys: list[str], title: str) -> Outcome:
        """Native tab group of this browser's open tabs showing any of ``keys``."""
        if TAB_GROUPS not in self._hub.capabilities(agent_id):
            return Outcome(delivered=False, ok=False, error="this browser has no tab-group API")
        tabs = self._store.sessions.open_tabs_of_items(agent_id, keys)
        if not tabs:
            return Outcome(delivered=False, ok=False, error="none of them are open here")
        color = GROUP_COLORS[sum(map(ord, title)) % len(GROUP_COLORS)]
        return await self._send(
            agent_id,
            Command(op="group_tabs", tab_uids=[t.tab_uid for t in tabs], title=title, color=color),
        )

    # -- across browsers / machines (M4) -------------------------------------------------
    async def summon(self, item_key: str, to_agent: str, *, close_elsewhere: bool) -> MoveReport:
        """Open an item in ``to_agent`` where you left off; optionally close it everywhere else."""
        item = self._store.items.get(item_key)
        if item is None:
            return MoveReport(Outcome(delivered=False, ok=False, error="no such item"), [])
        here = self._store.sessions.open_tabs_of_items(to_agent, [item_key])
        if here:  # already open in this browser: just focus it
            opened = await self.focus_tab(to_agent, here[0].tab_uid)
        else:
            opened = await self.open_url(
                to_agent, item.resume_url, hold=True, scroll=reading_position(item)
            )
        closed: list[Outcome] = []
        if close_elsewhere and (opened.ok or opened.queued):
            for view in self._store.sessions.placements_for_items([item_key]).get(item_key, []):
                p = view.placement
                if view.window_open and p.agent_id != to_agent:
                    closed.append(await self.close_tabs(p.agent_id, [p.tab_uid]))
        return MoveReport(opened, closed)

    async def open_window(
        self,
        agent_id: str,
        urls: list[str],
        name: str = "",
        purpose: str = "",
        scrolls: list[float | None] | None = None,
    ) -> Outcome:
        """Open URLs as a new window (all but the first unloaded); the window keeps ``name``.
        Pages scroll back to their reading position when they load."""
        opened = await self._send(
            agent_id,
            Command(op="open_window", urls=urls, title=name or None, scroll_fractions=scrolls),
            hold=True,
        )
        self._name_new_window(agent_id, opened, name, purpose)
        return opened

    async def reopen(
        self, agent_id: str, window_uid: str, urls: list[str], indexes: list[int]
    ) -> Outcome:
        """Put closed tabs back (undo, M9.2); a new window if ``window_uid`` is gone."""
        return await self._send(
            agent_id,
            Command(op="reopen", urls=urls, indexes=indexes, window_uid=window_uid),
            hold=True,
        )

    async def gather(self, agent_id: str, tab_uids: list[str], name: str = "") -> Outcome:
        """Move tabs of one browser into a single new window."""
        moved = await self._send(
            agent_id, Command(op="move_tabs", tab_uids=tab_uids, title=name or None)
        )
        self._name_new_window(agent_id, moved, name, "")
        return moved

    def _name_new_window(self, agent_id: str, outcome: Outcome, name: str, purpose: str) -> None:
        new_uid = (outcome.data or {}).get("window_uid")
        # The browser may not have sent its first snapshot yet (no agent row to hang
        # the window on); its next snapshot brings the window, unnamed.
        if new_uid and name and self._store.sessions.agent(agent_id) is not None:
            self._store.sessions.upsert_window(
                WindowRecord(
                    agent_id=agent_id,
                    window_uid=new_uid,
                    last_seen_at=self._clock(),
                    name=name,
                    purpose=purpose,
                )
            )

    async def send_window(
        self, from_agent: str, window_uid: str, to_agent: str, *, close_source: bool
    ) -> MoveReport:
        """Recreate a window (same tabs, same order, resume positions) in another browser."""
        window = self._store.sessions.window(from_agent, window_uid)
        placements = self._store.sessions.placements_in_window(from_agent, window_uid)
        if window is None or not placements:
            return MoveReport(Outcome(delivered=False, ok=False, error="window is empty"), [])
        items = self._store.items.get_many(p.item_key for p in placements)
        urls = [items[p.item_key].resume_url if p.item_key in items else p.url for p in placements]
        scrolls = [reading_position(items.get(p.item_key)) for p in placements]
        opened = await self.open_window(to_agent, urls, window.name, window.purpose, scrolls)
        closed: list[Outcome] = []
        if close_source and (opened.ok or opened.queued) and window.is_open:
            closed.append(await self.close_tabs(from_agent, [p.tab_uid for p in placements]))
        return MoveReport(opened, closed)
