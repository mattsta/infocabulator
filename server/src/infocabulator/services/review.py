"""Resurface & review (M6): bring back what got forgotten; show what actually happened."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from ..domain.identity import site_of
from ..domain.models import Item, ItemStatus
from ..domain.query import parse_query
from ..domain.time import Clock, utcnow
from ..storage import Store
from ..storage.events import EventKind, WeekTotals
from .curation import CurationService, ItemEdit

FORGOTTEN_AFTER_DAYS = 30
SNOOZE = timedelta(days=30)


@dataclass(frozen=True, slots=True)
class Digest:
    new: list[Item]
    finished: list[Item]
    stalled: list[Item]  # started, not finished, not looked at for two weeks
    oldest: list[Item]  # oldest untouched inbox items
    week: WeekTotals | None


@dataclass(frozen=True, slots=True)
class Habit:
    """Per tag or channel: what you keep saving vs what you actually get through."""

    name: str
    saved: int
    finished: int
    watched_sec: int
    focused_sec: int


class ReviewService:
    def __init__(self, store: Store, curation: CurationService, clock: Clock = utcnow) -> None:
        self._store = store
        self._curation = curation
        self._clock = clock

    # -- resurfacing ------------------------------------------------------------------
    def forgotten(self, limit: int = 5) -> tuple[list[Item], int]:
        """A few long-untouched inbox/queued items (not snoozed), oldest view first."""
        query = parse_query(f"is:inbox is:queued idle:{FORGOTTEN_AFTER_DAYS}d sort:+viewed")
        now = self._clock()
        items = [
            i
            for i in self._store.finder.find(query, 2000, now=now)
            if i.snoozed_until is None or i.snoozed_until <= now
        ]
        return items[:limit], len(items)

    def keep(self, key: str) -> None:
        """ "Still want it, just not now": hide from resurfacing for a while."""
        now = self._clock()
        item = self._store.items.get(key)
        if item is not None:
            self._store.items.save(item.snooze(now + SNOOZE, now))

    def decide(self, key: str, status: ItemStatus) -> None:
        self._curation.edit_item(key, ItemEdit(status=status))

    # -- digest & history -------------------------------------------------------------------
    def digest(self) -> Digest:
        now = self._clock()
        week_ago = now - timedelta(days=7)
        finder = self._store.finder
        finished_keys = self._store.events.keys_with(EventKind.STATUS, week_ago, "done")
        finished = list(self._store.items.get_many(finished_keys).values())
        stalled = [
            i
            for i in finder.find(parse_query("viewed:>14d sort:+viewed"), 2000, now=now)
            if i.progress_ratio is not None
            and 0 < i.progress_ratio < 0.9
            and i.status not in (ItemStatus.DONE, ItemStatus.DROPPED)
        ]
        weeks = self._store.events.weekly(week_ago)
        return Digest(
            new=finder.find(parse_query("added:7d sort:added"), 15, now=now),
            finished=finished[:15],
            stalled=stalled[:15],
            oldest=finder.find(parse_query("is:inbox sort:+viewed"), 10),
            week=weeks[0] if weeks else None,
        )

    def history(self, weeks: int = 12) -> list[WeekTotals]:
        return self._store.events.weekly(self._clock() - timedelta(weeks=weeks))

    def habits(self, by: str = "tag", limit: int = 15) -> list[Habit]:
        """Saving vs consuming, grouped by top-level tag or by channel/site."""
        items = list(self._store.items.iter_all())
        tags = self._store.tags.tags_for(i.key for i in items) if by == "tag" else {}
        groups: dict[str, list[Item]] = defaultdict(list)
        for item in items:
            if item.kind.value == "internal":
                continue
            if by == "tag":
                names = {t.split("/")[0] for t in tags.get(item.key, ())} or {"(untagged)"}
            else:
                names = {item.channel or _site(item.url)}
            for name in names:
                groups[name].append(item)
        habits = [
            Habit(
                name=name,
                saved=len(members),
                finished=sum(1 for i in members if i.status is ItemStatus.DONE),
                watched_sec=sum(i.watch_sec for i in members),
                focused_sec=sum(i.focus_sec for i in members),
            )
            for name, members in groups.items()
        ]
        habits.sort(key=lambda h: (-h.saved, h.name))
        return habits[:limit]


def _site(url: str) -> str:
    return site_of(url) or "(other)"
