"""Periodic upkeep: retire silent browsers' windows, drop expired queued commands, and
forget untouched history (closed items you never curated) after ``history_days``."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ..domain.time import Clock, utcnow
from ..storage import Store

log = logging.getLogger(__name__)
INTERVAL_SECONDS = 600


class Housekeeper:
    def __init__(
        self,
        store: Store,
        clock: Clock = utcnow,
        stale_agent_hours: float = 72,
        history_days: float = 30,
    ) -> None:
        self._store = store
        self._clock = clock
        self._stale_after = timedelta(hours=stale_agent_hours)
        self._history_days = history_days  # 0 = keep history forever

    def run_once(self) -> dict[str, int]:
        now = self._clock()
        closed = self._store.sessions.close_stale_agents(now - self._stale_after)
        expired = self._store.outbox.expire(now)
        forgotten = 0
        if self._history_days > 0:
            forgotten = self._store.forget_history(now - timedelta(days=self._history_days))
        if closed or expired or forgotten:
            log.info(
                "housekeeping: %d stale windows closed, %d commands expired, "
                "%d untouched history items forgotten",
                closed,
                expired,
                forgotten,
            )
        return {
            "stale_windows_closed": closed,
            "commands_expired": expired,
            "history_forgotten": forgotten,
        }

    async def run_forever(self) -> None:
        while True:
            try:
                self.run_once()
            except Exception:
                log.exception("housekeeping failed")
            await asyncio.sleep(INTERVAL_SECONDS)
