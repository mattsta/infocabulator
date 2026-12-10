"""Attention (M6): how long an item was actually in front of you.

A tab counts while it is the active tab of the focused window. The browser only
tells us when that changes, so each stretch is credited when the next change
arrives. To avoid counting a tab left open overnight, a stretch is capped at
``FOCUS_CAP`` — unless a video in it was playing, which the player reports.
This is an approximation and is labelled as such in the UI.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from ..domain.identity import identify
from ..domain.models import ObservedWindow
from ..domain.time import Clock, utcnow
from ..storage import Store
from ..storage.events import Event, EventKind

FOCUS_CAP = timedelta(minutes=10)
PLAYING_CAP = timedelta(hours=3)
PLAYING_FRESH = timedelta(seconds=45)


class AttentionMeter:
    def __init__(self, store: Store, clock: Clock = utcnow) -> None:
        self._store = store
        self._clock = clock
        self._current: dict[str, tuple[str, datetime]] = {}  # agent → (item key, since)
        self._playing: dict[str, datetime] = {}  # item key → last "playing" report

    def note_playing(self, item_key: str, playing: bool) -> None:
        if playing:
            self._playing[item_key] = self._clock()
        else:
            self._playing.pop(item_key, None)

    def observe(self, agent_id: str, windows: Sequence[ObservedWindow]) -> None:
        """Called after each snapshot: credit the previous stretch, start the next."""
        now = self._clock()
        self._credit(agent_id, now)
        focused = next((w for w in windows if w.focused), None)
        active = next((t for t in focused.tabs if t.active), None) if focused else None
        if active is not None:
            key = identify(active.url).key
            if not key.startswith("internal:"):
                self._current[agent_id] = (key, now)

    def disconnect(self, agent_id: str) -> None:
        self._credit(agent_id, self._clock())

    def _credit(self, agent_id: str, now: datetime) -> None:
        previous = self._current.pop(agent_id, None)
        if previous is None:
            return
        key, since = previous
        last_play = self._playing.get(key)
        playing = last_play is not None and now - last_play <= PLAYING_FRESH
        seconds = int(min(now - since, PLAYING_CAP if playing else FOCUS_CAP).total_seconds())
        if seconds < 2:
            return
        store = self._store
        with store.db.transaction():
            item = store.items.get(key)
            if item is None:
                return
            store.items.save(item.add_attention(focus_sec=seconds))
            store.events.record([Event(now, EventKind.FOCUSED, key, agent_id, seconds)])
