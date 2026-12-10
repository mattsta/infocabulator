"""Browser actions: server-side decisions projected onto a browser via primitive commands.

The hierarchy, names and groupings live in Python; this module only translates a
decision ("gather everything tagged learn/rust into a group in my browser") into
the commands the extension executes.
"""

from __future__ import annotations

from ..domain.query import ItemQuery
from ..storage import Store
from .hub import AgentHub, Outcome
from .protocol import Command

TAB_GROUPS = "tab_groups"
GROUP_COLORS = ("blue", "cyan", "green", "yellow", "orange", "red", "pink", "purple", "grey")


class BrowserActions:
    def __init__(self, store: Store, hub: AgentHub) -> None:
        self._store = store
        self._hub = hub

    async def focus_tab(self, agent_id: str, tab_uid: str) -> Outcome:
        return await self._hub.request(agent_id, Command(op="activate", tab_uid=tab_uid))

    async def open_url(self, agent_id: str, url: str) -> Outcome:
        return await self._hub.request(agent_id, Command(op="open", url=url))

    async def show_window_name(self, agent_id: str, window_uid: str) -> Outcome:
        window = self._store.sessions.window(agent_id, window_uid)
        if window is None or not window.is_open:
            return Outcome(delivered=False, ok=False, error="window is not open")
        return await self._hub.request(
            agent_id,
            Command(op="set_window_title", window_uid=window_uid, title=window.name),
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
        return await self._hub.request(
            agent_id,
            Command(op="group_tabs", tab_uids=[t.tab_uid for t in tabs], title=title, color=color),
        )
