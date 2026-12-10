"""Fitting the backlog into time you actually have (M6). Pure functions, no I/O."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

from .models import Item, ItemStatus

# How much each signal is worth when choosing what to watch.
PRIORITY_WEIGHT = 2.0
STARTED_BONUS = 2.0  # finish what you started
QUEUED_BONUS = 1.0  # you already decided you want it
AGE_BONUS_MAX = 1.0  # long-waiting items get a gentle nudge…
AGE_BONUS_DAYS = 90  # …reaching the max after this many days

PLANNABLE = frozenset({ItemStatus.INBOX, ItemStatus.QUEUED, ItemStatus.WATCHING})


@dataclass(frozen=True, slots=True)
class Candidate:
    item: Item
    minutes: int  # wall-clock minutes left at the chosen playback rate (≥ 1)
    value: float

    @property
    def density(self) -> float:
        return self.value / self.minutes


def remaining_minutes(item: Item, rate: float) -> int | None:
    """Minutes of wall-clock time left, or None if the length is unknown."""
    remaining = item.remaining_sec
    if remaining is None:
        return None
    # Round up: a plan that runs over is worse than one that ends a little early.
    return max(1, math.ceil(remaining / max(rate, 0.25) / 60))


def value_of(item: Item, now: datetime) -> float:
    value = 1.0 + PRIORITY_WEIGHT * item.priority
    if item.progress_sec:
        value += STARTED_BONUS
    if item.status in (ItemStatus.QUEUED, ItemStatus.WATCHING):
        value += QUEUED_BONUS
    waited_days = (now - (item.last_viewed_at or item.added_at)).days
    value += AGE_BONUS_MAX * min(1.0, max(0, waited_days) / AGE_BONUS_DAYS)
    return value


def candidates(items: Sequence[Item], rate: float, now: datetime) -> list[Candidate]:
    """Plannable items with a known length, finished ones excluded."""
    found = []
    for item in items:
        if item.status not in PLANNABLE:
            continue
        minutes = remaining_minutes(item, rate)
        if minutes is None or (item.progress_ratio or 0) >= 0.97:
            continue
        found.append(Candidate(item, minutes, value_of(item, now)))
    return found


@dataclass(frozen=True, slots=True)
class Pick:
    chosen: list[Candidate]
    capacity: int
    left_out: list[Candidate]  # fitted the filter but not the time, best first

    @property
    def used(self) -> int:
        return sum(c.minutes for c in self.chosen)


def best_fit(pool: Sequence[Candidate], capacity_minutes: int, *, max_items: int = 400) -> Pick:
    """0/1 knapsack on minutes: the most valuable set that fits ``capacity_minutes``.

    The pool is trimmed to the ``max_items`` best by value density first so the
    dynamic programme stays fast on huge backlogs (O(items * minutes)).
    """
    capacity = max(0, capacity_minutes)
    ranked = sorted(pool, key=lambda c: (-c.density, -c.value))
    considered = [c for c in ranked if c.minutes <= capacity][:max_items]
    best = [0.0] * (capacity + 1)
    keep = [[False] * (capacity + 1) for _ in considered]
    for i, cand in enumerate(considered):
        for minutes in range(capacity, cand.minutes - 1, -1):
            with_it = best[minutes - cand.minutes] + cand.value
            if with_it > best[minutes]:
                best[minutes] = with_it
                keep[i][minutes] = True
    chosen: list[Candidate] = []
    minutes = capacity
    for i in range(len(considered) - 1, -1, -1):
        if keep[i][minutes]:
            chosen.append(considered[i])
            minutes -= considered[i].minutes
    chosen.sort(key=lambda c: (-c.value, c.minutes))
    chosen_keys = {c.item.key for c in chosen}
    left_out = [c for c in ranked if c.item.key not in chosen_keys]
    return Pick(chosen, capacity, left_out)


@dataclass(frozen=True, slots=True)
class Slot:
    label: str
    minutes: int


@dataclass
class FilledSlot:
    slot: Slot
    items: list[Candidate] = field(default_factory=list)

    @property
    def used(self) -> int:
        return sum(c.minutes for c in self.items)

    @property
    def free(self) -> int:
        return self.slot.minutes - self.used


@dataclass(frozen=True, slots=True)
class WeekPlan:
    slots: list[FilledSlot]
    unplaced: list[Candidate]

    @property
    def backlog_minutes(self) -> int:
        return sum(c.minutes for c in self.unplaced)


def plan_week(pool: Sequence[Candidate], slots: Sequence[Slot]) -> WeekPlan:
    """First-fit decreasing by value: most valuable items claim the earliest slot they fit.

    Never overfills a slot; anything that fits nowhere is reported as unplaced.
    """
    filled = [FilledSlot(slot) for slot in slots]
    unplaced: list[Candidate] = []
    for cand in sorted(pool, key=lambda c: (-c.value, -c.minutes)):
        target = next((f for f in filled if f.free >= cand.minutes), None)
        if target is None:
            unplaced.append(cand)
        else:
            target.items.append(cand)
    return WeekPlan(filled, unplaced)


def parse_slots(text: str) -> list[Slot]:
    """One slot per line or comma: ``Mon evening 45m``, ``Sat 2h``, ``Sun 1h30m``.

    The trailing duration is required; everything before it is the label.
    """
    slots = []
    for raw in text.replace(",", "\n").splitlines():
        parts = raw.strip().rsplit(" ", 1)
        if len(parts) != 2:
            continue
        label, duration = parts[0].strip(), parts[1].strip().lower()
        minutes = _parse_minutes(duration)
        if label and minutes:
            slots.append(Slot(label, minutes))
    return slots


def format_slots(slots: Sequence[Slot]) -> str:
    return "\n".join(f"{s.label} {_format_minutes(s.minutes)}" for s in slots)


def _parse_minutes(text: str) -> int | None:
    hours, _, rest = text.partition("h")
    if not rest and not text.endswith("h"):  # no "h": plain minutes like "45m" or "45"
        digits = text.removesuffix("m")
        return int(digits) if digits.isdigit() else None
    minutes = rest.removesuffix("m") or "0"
    if not hours.isdigit() or not minutes.isdigit():
        return None
    return int(hours) * 60 + int(minutes)


def _format_minutes(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    return f"{h}h{m}m" if h and m else (f"{h}h" if h else f"{m}m")
