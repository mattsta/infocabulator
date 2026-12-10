"""M6 — activity log, attention and watched time."""

import asyncio
from datetime import timedelta

from conftest import agent, tab, window
from test_declutter import FakeHub

from infocabulator.bridge.actions import BrowserActions
from infocabulator.bridge.declutter import Declutter
from infocabulator.domain.models import ItemStatus, ObservedTab, ObservedWindow
from infocabulator.services.activity import FOCUS_CAP, AttentionMeter
from infocabulator.services.curation import CurationService, ItemEdit
from infocabulator.services.playback import PageObservation, PlaybackTracker
from infocabulator.services.session_sync import SessionSync
from infocabulator.storage.events import EventKind

A, B = "https://ex.com/a", "https://ex.com/b"
YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def kinds(store, url):
    key = "url:" + url if not url.startswith("https://www.youtube") else "yt:dQw4w9WgXcQ"
    return [e.kind for e in reversed(store.events.for_item(key))]


def test_session_events_added_opened_closed(store, clock):
    sync = SessionSync(store, clock)
    sync.apply_snapshot(agent(clock), [window("w", tab("t1", A), tab("t2", B, index=1))])
    sync.apply_snapshot(agent(clock), [window("w", tab("t1", A))])  # B closed
    sync.apply_snapshot(agent(clock), [window("w", tab("t1", A), tab("t3", B, index=1))])
    assert kinds(store, A) == [EventKind.ADDED, EventKind.OPENED]
    assert kinds(store, B) == [
        EventKind.ADDED,
        EventKind.OPENED,
        EventKind.CLOSED,
        EventKind.OPENED,
    ]


def test_curation_and_stash_events(store, clock):
    SessionSync(store, clock).apply_snapshot(agent(clock), [window("w", tab("t1", A))])
    CurationService(store, clock).edit_item(
        "url:" + A, ItemEdit(status=ItemStatus.DONE, add_tags=("x/y",))
    )
    asyncio.run(
        Declutter(store, BrowserActions(store, FakeHub(), clock), clock).stash_tabs(
            "agent-1", ["t1"]
        )
    )
    events = list(reversed(store.events.for_item("url:" + A)))
    assert [(e.kind, e.detail) for e in events][-3:] == [
        (EventKind.STATUS, "done"),
        (EventKind.TAGGED, "x/y"),
        (EventKind.STASHED, "Loose tabs"),
    ]


def focused(*tabs_):
    return [ObservedWindow("w", tuple(tabs_), focused=True)]


def test_attention_credits_focus_with_a_cap(store, clock):
    SessionSync(store, clock).apply_snapshot(
        agent(clock), [window("w", tab("t1", A), tab("t2", B))]
    )
    meter = AttentionMeter(store, clock)
    meter.observe("agent-1", focused(ObservedTab("t1", 0, A, active=True)))
    clock.advance(minutes=3)
    meter.observe("agent-1", focused(ObservedTab("t2", 1, B, active=True)))
    clock.advance(hours=5)  # left on B overnight
    meter.observe("agent-1", [ObservedWindow("w", (), focused=False)])  # Firefox lost focus
    assert store.items.get("url:" + A).focus_sec == 180
    assert store.items.get("url:" + B).focus_sec == int(FOCUS_CAP.total_seconds())
    clock.advance(hours=1)
    meter.disconnect("agent-1")  # nothing focused → nothing more credited
    assert store.items.get("url:" + B).focus_sec == int(FOCUS_CAP.total_seconds())


def test_attention_while_a_video_plays_is_not_capped(store, clock):
    SessionSync(store, clock).apply_snapshot(agent(clock), [window("w", tab("t1", YT))])
    meter = AttentionMeter(store, clock)
    meter.observe("agent-1", focused(ObservedTab("t1", 0, YT, active=True)))
    clock.advance(minutes=40)
    meter.note_playing("yt:dQw4w9WgXcQ", True)
    meter.disconnect("agent-1")
    assert store.items.get("yt:dQw4w9WgXcQ").focus_sec == 40 * 60


def test_watched_time_counts_only_plausible_progress(store, clock):
    tracker = PlaybackTracker(store, clock)

    def obs(pos, rate=1.0):
        return PageObservation(
            url=YT,
            duration_sec=3600,
            position_sec=pos,
            playback_rate=rate,
            paused=False,
        )

    tracker.observe(obs(100))
    clock.advance(seconds=15)
    tracker.observe(obs(115))  # +15 s in 15 s → counts
    clock.advance(seconds=15)
    tracker.observe(obs(1500))  # seek ahead → ignored
    clock.advance(seconds=10)
    tracker.observe(obs(1520, rate=2.0))  # +20 s of video in 10 s at 2x speed → 10 s of your time
    clock.advance(seconds=10)
    tracker.observe(obs(1400))  # rewind → ignored
    item = store.items.get("yt:dQw4w9WgXcQ")
    assert item.watch_sec == 25
    assert (
        sum(e.amount for e in store.events.for_item(item.key) if e.kind is EventKind.WATCHED) == 25
    )


def test_weekly_history(store, clock):
    SessionSync(store, clock).apply_snapshot(agent(clock), [window("w", tab("t1", A))])
    CurationService(store, clock).edit_item("url:" + A, ItemEdit(status=ItemStatus.DONE))
    (week,) = store.events.weekly(clock() - timedelta(days=7))
    assert (week.added, week.finished) == (1, 1)
