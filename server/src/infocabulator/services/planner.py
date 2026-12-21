"""Plan time (M6): what fits in the next N minutes, and a week of slots."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from ..domain.planning import (
    Candidate,
    Pick,
    Slot,
    WeekPlan,
    best_fit,
    candidates,
    format_slots,
    parse_slots,
    plan_week,
)
from ..domain.query import parse_query
from ..domain.time import Clock, utcnow
from ..storage import Store

RATE_KEY = "plan.rate"
SLOTS_KEY = "plan.slots"
DEFAULT_SLOTS = "Weeknight 45m\nSaturday 2h\nSunday 1h"
POOL_LIMIT = 5000


@dataclass(frozen=True, slots=True)
class Backlog:
    known_minutes: int
    known_items: int
    unknown_items: int  # plannable but length not known (never opened since install)
    by_tag: list[tuple[str, int]]  # (tag, minutes), biggest first
    by_channel: list[tuple[str, int]]


@dataclass(frozen=True, slots=True)
class PlanResult:
    pick: Pick
    unknown_items: int


class PlannerService:
    def __init__(self, store: Store, clock: Clock = utcnow) -> None:
        self._store = store
        self._clock = clock

    # -- settings -----------------------------------------------------------------------
    @property
    def rate(self) -> float:
        try:
            return float(self._store.meta.get(RATE_KEY) or 1.0)
        except ValueError:
            return 1.0

    def set_rate(self, rate: float) -> None:
        self._store.meta.set(RATE_KEY, str(min(4.0, max(0.25, rate))))

    @property
    def slots(self) -> list[Slot]:
        return parse_slots(self._store.meta.get(SLOTS_KEY) or DEFAULT_SLOTS)

    @property
    def slots_text(self) -> str:
        return format_slots(self.slots)

    def set_slots(self, text: str) -> list[Slot]:
        slots = parse_slots(text)
        if not slots:
            raise ValueError("write one slot per line, ending in a duration like 45m or 1h30m")
        self._store.meta.set(SLOTS_KEY, format_slots(slots))
        return slots

    # -- planning -------------------------------------------------------------------------
    def _pool(self, query_text: str) -> tuple[list[Candidate], int]:
        items = self._store.finder.find(parse_query(query_text), POOL_LIMIT, now=self._clock())
        pool = candidates(items, self.rate, self._clock())
        plannable_unknown = sum(
            1
            for i in items
            if i.duration_sec is None and i.status.value in ("inbox", "queued", "watching")
        )
        return pool, plannable_unknown

    def pick(self, minutes: int, query_text: str = "") -> PlanResult:
        pool, unknown = self._pool(query_text)
        return PlanResult(best_fit(pool, minutes), unknown)

    def week(self, query_text: str = "") -> WeekPlan:
        pool, _ = self._pool(query_text)
        return plan_week(pool, self.slots)

    def backlog(self, query_text: str = "") -> Backlog:
        pool, unknown = self._pool(query_text)
        tags = self._store.tags.tags_for(c.item.key for c in pool)
        by_tag: Counter[str] = Counter()
        by_channel: Counter[str] = Counter()
        for c in pool:
            for tag in tags.get(c.item.key, ("(untagged)",)):
                by_tag[tag.split("/")[0]] += c.minutes
            by_channel[c.item.channel or "(no channel)"] += c.minutes
        return Backlog(
            known_minutes=sum(c.minutes for c in pool),
            known_items=len(pool),
            unknown_items=unknown,
            by_tag=by_tag.most_common(12),
            by_channel=by_channel.most_common(12),
        )
