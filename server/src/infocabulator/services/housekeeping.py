"""Periodic upkeep: retire silent browsers' windows, drop expired queued commands."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ..domain.time import Clock, utcnow
from ..storage import Store

log = logging.getLogger(__name__)
INTERVAL_SECONDS = 600


class Housekeeper:
    def __init__(self, store: Store, clock: Clock = utcnow, stale_agent_hours: float = 72) -> None:
        self._store = store
        self._clock = clock
        self._stale_after = timedelta(hours=stale_agent_hours)

    def run_once(self) -> dict[str, int]:
        now = self._clock()
        closed = self._store.sessions.close_stale_agents(now - self._stale_after)
        expired = self._store.outbox.expire(now)
        if closed or expired:
            log.info("housekeeping: %d stale windows closed, %d commands expired", closed, expired)
        return {"stale_windows_closed": closed, "commands_expired": expired}

    async def run_forever(self) -> None:
        while True:
            try:
                self.run_once()
            except Exception:
                log.exception("housekeeping failed")
            await asyncio.sleep(INTERVAL_SECONDS)
