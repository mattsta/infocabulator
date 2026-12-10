from __future__ import annotations

import asyncio
import time
from collections import defaultdict


class HostThrottle:
    """Guarantees at least ``min_interval`` seconds between requests to the same host."""

    def __init__(self, min_interval: float) -> None:
        self._min_interval = min_interval
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._last: dict[str, float] = {}

    async def wait(self, host: str) -> None:
        async with self._locks[host]:
            elapsed = time.monotonic() - self._last.get(host, 0.0)
            if elapsed < self._min_interval:
                await asyncio.sleep(self._min_interval - elapsed)
            self._last[host] = time.monotonic()
