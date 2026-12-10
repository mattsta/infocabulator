"""Apply what a content script saw inside a loaded page (player duration, position, …)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from ..domain.identity import identify
from ..domain.models import Item, TitleSource
from ..domain.time import Clock, utcnow
from ..domain.titles import clean_title, is_meaningful_title
from ..storage import Store


@dataclass(frozen=True, slots=True)
class PageObservation:
    url: str
    title: str | None = None
    channel: str | None = None
    published_at: datetime | None = None
    duration_sec: float | None = None
    position_sec: float | None = None


class PlaybackTracker:
    def __init__(
        self,
        store: Store,
        clock: Clock = utcnow,
        on_jobs_queued: Callable[[], None] = lambda: None,
    ) -> None:
        self._store = store
        self._clock = clock
        self._on_jobs_queued = on_jobs_queued

    def observe(self, observation: PageObservation) -> Item:
        now = self._clock()
        identity = identify(observation.url)
        with self._store.db.transaction():
            original = self._store.items.get(identity.key)
            item = original or Item.discovered(identity, now)
            title = clean_title(observation.title)
            if is_meaningful_title(title, observation.url):
                item = item.offer_title(title, TitleSource.LIVE_TAB, now)
            duration = int(observation.duration_sec) if observation.duration_sec else None
            item = item.apply_metadata(
                now,
                channel=observation.channel,
                duration_sec=duration,
                published_at=observation.published_at,
            )
            if observation.position_sec is not None:
                item = item.record_playback(observation.position_sec, now)
            if item != original:
                self._store.items.save(item)
            queued = item.needs_resolution and self._store.jobs.enqueue(item.key, now)
        if queued:
            self._on_jobs_queued()
        return item
