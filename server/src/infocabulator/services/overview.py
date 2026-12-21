"""Read model: agents → windows → tabs with resolved titles (the 'sessions' hierarchy)."""

from __future__ import annotations

from dataclasses import dataclass

from ..domain.models import Agent, Item, Placement, WindowRecord
from ..storage import Store


@dataclass(frozen=True, slots=True)
class TabEntry:
    placement: Placement
    item: Item | None

    @property
    def title(self) -> str:
        if self.item is not None and self.item.title:
            return self.item.title
        return self.placement.raw_title or self.placement.url


@dataclass(frozen=True, slots=True)
class WindowEntry:
    window: WindowRecord
    tabs: tuple[TabEntry, ...]


@dataclass(frozen=True, slots=True)
class AgentEntry:
    agent: Agent
    windows: tuple[WindowEntry, ...]


@dataclass(frozen=True, slots=True)
class Stats:
    items: int  # active items (open now)
    history: int  # closed items kept (shown as a number only)
    open_tabs: int
    pending_jobs: int
    by_resolution: dict[str, int]


class SessionOverview:
    def __init__(self, store: Store) -> None:
        self._store = store

    def hierarchy(self, *, include_closed: bool = False) -> list[AgentEntry]:
        sessions = self._store.sessions
        result: list[AgentEntry] = []
        for agent in sessions.agents():
            windows: list[WindowEntry] = []
            for window in sessions.windows(agent.agent_id):
                if not window.is_open and not include_closed:
                    continue
                placements = sessions.placements_in_window(agent.agent_id, window.window_uid)
                items = self._store.items.get_many(p.item_key for p in placements)
                windows.append(
                    WindowEntry(
                        window, tuple(TabEntry(p, items.get(p.item_key)) for p in placements)
                    )
                )
            result.append(AgentEntry(agent, tuple(windows)))
        return result

    def stats(self) -> Stats:
        store = self._store
        return Stats(
            items=store.active.count(),
            history=store.active.history_count(),
            open_tabs=store.sessions.open_tab_count(),
            pending_jobs=store.jobs.pending_count(),
            by_resolution=store.items.count_by_resolution(),
        )
