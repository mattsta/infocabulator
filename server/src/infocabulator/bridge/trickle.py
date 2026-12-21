"""Read unloaded tabs gradually, in the background (M9.6).

After a restart most tabs are unloaded and have never been read, so search inside pages,
meaning sections and topics can't see them. Content → *Read now* reads them on request;
this does the same a few at a time, by itself, **only while nobody is using the computer**
(the extension reports Firefox's idle state: no input for a minute, or locked):

- every ``EVERY`` seconds, for each connected browser that is idle and not already
  reading, read ``BATCH`` never-read unloaded tabs, one at a time (then unload them again);
- a run where nothing could be read backs that browser off for ``BACKOFF``;
- on by default; a switch on the Content page turns it off (meta ``trickle_reading``).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from ..domain.time import Clock, utcnow
from ..storage import Store
from .actions import BrowserActions
from .hub import AgentHub

log = logging.getLogger(__name__)
EVERY = 120
BATCH = 3
BACKOFF = timedelta(minutes=30)
SETTING = "trickle_reading"


class ReadingTrickle:
    def __init__(
        self, store: Store, actions: BrowserActions, hub: AgentHub, clock: Clock = utcnow
    ) -> None:
        self._store = store
        self._actions = actions
        self._hub = hub
        self._clock = clock
        self._started: dict[str, datetime] = {}  # agent → when we started its last batch
        self._backoff: dict[str, datetime] = {}
        self.last: dict[str, str] = {}  # agent → what the last tick did (for the Content page)

    @property
    def enabled(self) -> bool:
        return self._store.meta.get(SETTING) != "off"

    def set_enabled(self, on: bool) -> None:
        self._store.meta.set(SETTING, "on" if on else "off")

    async def tick(self) -> dict[str, str]:
        if not self.enabled:
            return {}
        now = self._clock()
        report = {}
        for agent_id in self._hub.connected_agents():
            report[agent_id] = await self._tick_agent(agent_id, now)
        self.last = report
        return report

    async def _tick_agent(self, agent_id: str, now: datetime) -> str:
        job = self._actions.reading.get(agent_id)
        ours = job is not None and self._started.get(agent_id) == job.started_at
        if ours and job is not None and job.finished and job.done == 0 and job.failed > 0:
            self._backoff[agent_id] = now + BACKOFF  # nothing could be read: wait a while
            self._started.pop(agent_id, None)
        if (until := self._backoff.get(agent_id)) and now < until:
            return f"waiting until {until:%H:%M} (the last tabs couldn't be read)"
        if job is not None and not job.finished:
            return "reading"
        if not self._hub.is_idle(agent_id):
            return "waiting until you're away from the computer"
        if not self._actions.unread_tabs(agent_id):
            return "every unloaded tab has been read"
        outcome = await self._actions.read_tabs(agent_id, limit=BATCH, concurrency=1)
        if not outcome.ok:
            return f"couldn't start: {outcome.error}"
        started = self._actions.reading.get(agent_id)
        if started is not None:
            self._started[agent_id] = started.started_at
        log.info("trickle: reading %d unloaded tabs on %s", BATCH, agent_id[:8])
        return f"reading {BATCH} tabs"

    async def run_forever(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("background reading failed")
            await asyncio.sleep(EVERY)
