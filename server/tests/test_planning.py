"""M6 — planning maths (pure)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from infocabulator.domain.identity import identify
from infocabulator.domain.models import Item, ItemStatus
from infocabulator.domain.planning import (
    Candidate,
    Slot,
    best_fit,
    candidates,
    format_slots,
    parse_slots,
    plan_week,
    remaining_minutes,
    value_of,
)

NOW = datetime(2026, 12, 10, tzinfo=UTC)


def item(n, *, minutes=10, progress=None, priority=0, status=ItemStatus.INBOX, age_days=0):
    base = Item.discovered(identify(f"https://ex.com/{n}"), NOW - timedelta(days=age_days))
    return replace(
        base,
        duration_sec=minutes * 60 if minutes else None,
        progress_sec=progress,
        priority=priority,
        status=status,
    )


def cand(n, minutes, value):
    return Candidate(item(n, minutes=minutes), minutes, value)


def test_remaining_minutes_respects_progress_and_rate():
    assert remaining_minutes(item("a", minutes=60, progress=1800), 1.0) == 30
    assert remaining_minutes(item("a", minutes=60, progress=1800), 1.5) == 20
    assert remaining_minutes(item("a", minutes=None), 1.0) is None
    assert remaining_minutes(item("a", minutes=1), 2.0) == 1  # never 0
    assert remaining_minutes(item("a", minutes=45), 2.0) == 23  # rounds up


def test_value_prefers_priority_started_queued_and_waiting():
    plain = value_of(item("a"), NOW)
    assert value_of(item("a", priority=2), NOW) > plain
    assert value_of(item("a", progress=60), NOW) > plain
    assert value_of(item("a", status=ItemStatus.QUEUED), NOW) > plain
    assert value_of(item("a", age_days=200), NOW) > plain


def test_candidates_skip_done_unknown_and_nearly_finished():
    pool = candidates(
        [
            item("a"),
            item("b", status=ItemStatus.DONE),
            item("c", minutes=None),
            item("d", minutes=10, progress=590),
        ],
        1.0,
        NOW,
    )
    assert [c.item.key for c in pool] == ["url:https://ex.com/a"]


def test_best_fit_beats_greedy_and_never_overflows():
    # Greedy by density takes A (best ratio) and then nothing else fits;
    # the optimum is B + C.
    pool = [cand("A", 6, 7.0), cand("B", 5, 5.0), cand("C", 5, 5.0)]
    pick = best_fit(pool, 10)
    assert sorted(c.item.key[-1] for c in pick.chosen) == ["B", "C"]
    assert pick.used <= 10
    assert [c.item.key[-1] for c in pick.left_out] == ["A"]


def test_best_fit_edge_cases():
    assert best_fit([], 30).chosen == []
    assert best_fit([cand("big", 90, 9)], 30).chosen == []
    assert best_fit([cand("x", 5, 1)], 0).chosen == []


def test_week_plan_first_fit_decreasing_never_overfills():
    pool = [cand("a", 40, 9), cand("b", 30, 8), cand("c", 30, 7), cand("d", 200, 6)]
    week = plan_week(pool, [Slot("Mon", 45), Slot("Sat", 60)])
    mon, sat = week.slots
    assert [c.item.key[-1] for c in mon.items] == ["a"]
    assert [c.item.key[-1] for c in sat.items] == ["b", "c"]
    assert all(f.used <= f.slot.minutes for f in week.slots)
    assert [c.item.key[-1] for c in week.unplaced] == ["d"] and week.backlog_minutes == 200


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Mon evening 45m\nSat 2h, Sun 1h30m", [("Mon evening", 45), ("Sat", 120), ("Sun", 90)]),
        ("Lunch 20", [("Lunch", 20)]),
        ("nonsense\n45m\nX 0m", []),
    ],
)
def test_parse_slots(text, expected):
    slots = parse_slots(text)
    assert [(s.label, s.minutes) for s in slots] == expected
    assert parse_slots(format_slots(slots)) == slots
