"""Polite per-host request pacing with a circuit breaker for push-back (429/503)."""

from __future__ import annotations

import asyncio
import random
import time
from collections import defaultdict

MAX_PENALTY_SECONDS = 30 * 60


class HostThrottle:
    """At most one request per ``min_interval`` (+ jitter) per host, one at a time.

    When a host pushes back, ``penalize`` pauses *every* request to it — not just the
    one that failed — and repeated push-back doubles the pause, so we never keep
    hammering a host that is rate limiting us.
    """

    def __init__(self, min_interval: float, *, jitter: float = 0.25) -> None:
        self._min_interval = min_interval
        self._jitter = jitter
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._next_allowed: dict[str, float] = {}
        self._penalty: dict[str, float] = {}

    async def wait(self, host: str) -> None:
        async with self._locks[host]:
            delay = self._next_allowed.get(host, 0.0) - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            spacing = self._min_interval * (1 + random.uniform(0, self._jitter))
            self._next_allowed[host] = time.monotonic() + spacing

    def penalize(self, host: str, retry_after: float | None = None) -> float:
        """Pause all requests to ``host``. Returns the pause in seconds."""
        previous = self._penalty.get(host, 0.0)
        pause = retry_after if retry_after else max(60.0, previous * 2)
        pause = min(pause, MAX_PENALTY_SECONDS)
        self._penalty[host] = pause
        self._next_allowed[host] = max(self._next_allowed.get(host, 0.0), time.monotonic() + pause)
        return pause

    def succeeded(self, host: str) -> None:
        self._penalty.pop(host, None)

    def paused_for(self, host: str) -> float:
        return max(0.0, self._next_allowed.get(host, 0.0) - time.monotonic())
