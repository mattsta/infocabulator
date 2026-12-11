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
from ..storage.events import Event, EventKind


@dataclass(frozen=True, slots=True)
class PageObservation:
    url: str
    title: str | None = None
    channel: str | None = None
    published_at: datetime | None = None
    duration_sec: float | None = None
    position_sec: float | None = None
    playback_rate: float | None = None
    paused: bool | None = None
    agent_id: str | None = None
    scroll_fraction: float | None = None  # pages: how far down you've read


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
        self._last: dict[str, tuple[float, object]] = {}  # item → (position, wall time)
        self.on_playing = lambda key, playing: None  # wired to AttentionMeter.note_playing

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
            watched = 0
            if observation.scroll_fraction is not None and item.duration_sec:
                # reading position: the same progress model as a video's position
                item = item.record_playback(observation.scroll_fraction * item.duration_sec, now)
            elif observation.position_sec is not None:
                watched = self._watched_seconds(identity.key, observation, now)
                item = item.record_playback(observation.position_sec, now)
                item = item.add_attention(watch_sec=watched)
            if item != original:
                self._store.items.save(item)
            if watched:
                self._store.events.record(
                    [Event(now, EventKind.WATCHED, item.key, observation.agent_id, watched)]
                )
            queued = item.needs_resolution and self._store.jobs.enqueue(item.key, now)
        if queued:
            self._on_jobs_queued()
        if observation.paused is not None:
            self.on_playing(identity.key, not observation.paused)
        return item

    def _watched_seconds(self, key: str, obs: PageObservation, now) -> int:
        """Wall-clock seconds actually spent playing since the previous report.

        Position must have advanced plausibly for the elapsed time (no credit for
        seeking ahead or for a stale report).
        """
        previous = self._last.get(key)
        self._last[key] = (obs.position_sec, now)
        if previous is None or obs.position_sec is None:
            return 0
        last_pos, last_time = previous
        advanced = obs.position_sec - last_pos
        elapsed = (now - last_time).total_seconds()
        rate = max(obs.playback_rate or 1.0, 0.25)
        if advanced <= 0 or elapsed <= 0 or advanced > elapsed * rate * 1.25 + 5:
            return 0
        return int(advanced / rate)
