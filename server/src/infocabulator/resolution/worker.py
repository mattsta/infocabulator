"""Background loop: due jobs → resolver chain → item updates, with backoff."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Sequence
from datetime import datetime, timedelta

from ..domain.models import Item, Resolution
from ..domain.time import Clock, utcnow
from ..storage import Store
from ..storage.jobs import Job
from .base import Outcome, Resolver, ResolveResult

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 6
BASE_DELAY = timedelta(seconds=60)
MAX_DELAY = timedelta(hours=6)
IDLE_POLL_SECONDS = 30.0


def backoff(attempts: int) -> timedelta:
    return min(BASE_DELAY * (4**attempts), MAX_DELAY)


class ResolutionWorker:
    def __init__(
        self,
        store: Store,
        resolvers: Sequence[Resolver],
        clock: Clock = utcnow,
        *,
        batch_size: int = 16,
        concurrency: int = 4,
    ) -> None:
        self._store = store
        self._resolvers = list(resolvers)
        self._clock = clock
        self._batch_size = batch_size
        self._semaphore = asyncio.Semaphore(concurrency)
        self._wake = asyncio.Event()

    def wake(self) -> None:
        self._wake.set()

    async def run_forever(self) -> None:
        requeued = self._store.jobs.enqueue_missing(self._clock())
        log.info("resolution worker started (%d pending items re-queued)", requeued)
        while True:
            try:
                processed = await self.run_once()
            except Exception:  # keep the loop alive; one bad batch must not stop resolution
                log.exception("resolution batch failed")
                processed = 0
            if processed:
                continue
            self._wake.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=self._idle_timeout())

    async def run_once(self) -> int:
        jobs = self._store.jobs.due(self._clock(), self._batch_size)
        await asyncio.gather(*(self._guarded(job) for job in jobs))
        return len(jobs)

    def _idle_timeout(self) -> float:
        next_at = self._store.jobs.next_due_at()
        if next_at is None:
            return IDLE_POLL_SECONDS
        seconds = (next_at - self._clock()).total_seconds()
        return max(0.05, min(seconds, IDLE_POLL_SECONDS))

    async def _guarded(self, job: Job) -> None:
        async with self._semaphore:
            await self._process(job)

    async def _process(self, job: Job) -> None:
        item = self._store.items.get(job.item_key)
        if item is None or not item.needs_resolution:
            self._store.jobs.complete(job)
            return

        results = await self._run_chain(item)

        now = self._clock()
        with self._store.db.transaction():
            # Re-read: a snapshot may have improved the item while we were waiting.
            item = self._store.items.get(job.item_key) or item
            updated, retry_reason = _apply(item, results, now)
            if retry_reason and job.attempts + 1 < MAX_ATTEMPTS:
                self._store.jobs.reschedule(job, now + backoff(job.attempts), retry_reason)
            else:
                if retry_reason:
                    updated = updated.mark(Resolution.FAILED, now)
                self._store.jobs.complete(job)
            if updated != item:
                self._store.items.save(updated)
        log.debug("resolved %s → %s", item.key, updated.resolution)

    async def _run_chain(self, item: Item) -> list[ResolveResult]:
        results: list[ResolveResult] = []
        current = item
        for resolver in self._resolvers:
            if not resolver.supports(current):
                continue
            result = await resolver.resolve(current)
            results.append(result)
            if result.outcome is Outcome.GONE:
                break
            if result.outcome is Outcome.FOUND and result.metadata:
                current = _merge(current, result, self._clock())
                if current.is_complete:
                    break
        return results


def _merge(item: Item, result: ResolveResult, now: datetime) -> Item:
    md = result.metadata
    assert md is not None
    return item.apply_metadata(
        now,
        title=md.title,
        title_source=md.source,
        channel=md.channel,
        thumbnail_url=md.thumbnail_url,
        duration_sec=md.duration_sec,
        published_at=md.published_at,
    )


def _apply(item: Item, results: list[ResolveResult], now: datetime) -> tuple[Item, str | None]:
    """Fold resolver results into the item. Returns (item, retry reason or None)."""
    if not results:
        return item.mark(Resolution.SKIPPED, now), None
    if any(r.outcome is Outcome.GONE for r in results):
        return item.mark(Resolution.UNAVAILABLE, now), None

    found = False
    for result in results:
        if result.outcome is Outcome.FOUND and result.metadata:
            item = _merge(item, result, now)
            found = True
    if found:
        # Best effort: partial metadata (e.g. title without channel) still counts as resolved.
        return item.mark(Resolution.RESOLVED, now), None

    retries = [r.detail for r in results if r.outcome is Outcome.RETRY]
    if retries:
        return item, "; ".join(retries)
    return item.mark(Resolution.FAILED, now), None
