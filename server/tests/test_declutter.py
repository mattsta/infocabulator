"""M5 — declutter: stash, restore, unload, gather, forget."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from conftest import window

from infocabulator.bridge.actions import BrowserActions
from infocabulator.bridge.declutter import LOOSE, Declutter
from infocabulator.bridge.hub import AgentHub, Outcome
from infocabulator.domain.models import Agent, ObservedTab
from infocabulator.domain.query import parse_query
from infocabulator.interchange.exporter import build_archive
from infocabulator.interchange.importer import import_archive
from infocabulator.services.playback import PageObservation, PlaybackTracker
from infocabulator.services.search import SearchService
from infocabulator.services.session_sync import SessionSync
from infocabulator.storage import Store

YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
KEY = "yt:dQw4w9WgXcQ"
DOC = "https://example.com/doc"


class FakeHub(AgentHub):
    """Records commands; answers like a browser. ``offline`` agents aren't connected."""

    def __init__(self, offline=()):
        super().__init__()
        self.sent = []
        self.offline = set(offline)

    def is_connected(self, agent_id):
        return agent_id not in self.offline

    async def request(self, agent_id, command, timeout=5.0):
        if agent_id in self.offline:
            return Outcome.offline()
        self.sent.append((agent_id, command))
        data = {"window_uid": "new-w"} if command.op in ("open_window", "move_tabs") else None
        return Outcome(delivered=True, ok=True, data=data)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def setup(store, clock):
    sync = SessionSync(store, clock)
    sync.apply_snapshot(
        Agent("laptop", clock(), machine="Laptop"),
        [
            window("w1", ObservedTab("t1", 0, YT, "Song"), ObservedTab("t2", 1, DOC, "Doc")),
        ],
    )
    store.sessions.rename_window("laptop", "w1", "Music", "for the weekend")
    PlaybackTracker(store, clock).observe(
        PageObservation(url=YT, duration_sec=213, position_sec=95)
    )
    hub = FakeHub()
    actions = BrowserActions(store, hub, clock)
    return store, hub, Declutter(store, actions, clock)


def test_stash_tabs_records_before_closing(setup):
    store, hub, declutter = setup
    report = run(declutter.stash_tabs("laptop", ["t1"]))
    assert (report.name, report.stashed, report.closed.ok) == (LOOSE, 1, True)
    (stash,) = store.stashes.all()
    assert stash.source == "Laptop › Music"
    assert [e.url for e in stash.entries] == [YT + "&t=95s"]  # resume position kept
    assert [(a, c.op, c.tab_uids) for a, c in hub.sent] == [("laptop", "close", ["t1"])]
    hit = SearchService(store).get(KEY)
    assert hit.stashes == ((stash.id, LOOSE),)
    assert [h.item.key for h in SearchService(store).search("is:stashed")] == [KEY]


def test_stash_when_browser_offline_keeps_items_and_queues_close(setup):
    store, hub, declutter = setup
    hub.offline.add("laptop")
    report = run(declutter.stash_tabs("laptop", ["t1", "t2"], into="Later"))
    assert report.stashed == 2 and report.closed.queued
    assert store.outbox.count("laptop") == 1


def test_stash_window_uses_window_name_and_closes_all(setup):
    store, hub, declutter = setup
    report = run(declutter.stash_window("laptop", "w1"))
    assert (report.name, report.stashed) == ("Music", 2)
    stash = store.stashes.by_name("Music")
    assert stash.purpose == "for the weekend" and [e.index for e in stash.entries] == [0, 1]
    assert hub.sent[-1][1].tab_uids == ["t1", "t2"]


def test_restashing_into_the_same_stash_does_not_duplicate(setup):
    store, _, declutter = setup
    run(declutter.stash_tabs("laptop", ["t1"], into="A"))
    run(declutter.stash_tabs("laptop", ["t1", "t2"], into="A"))
    assert [e.item_key for e in store.stashes.by_name("A").entries] == [KEY, "url:" + DOC]


def test_stash_matching_query(setup):
    store, _, declutter = setup
    report = run(declutter.stash_matching("laptop", parse_query("kind:video"), "Videos"))
    assert report.stashed == 1 and store.stashes.by_name("Videos").entries[0].item_key == KEY


def test_restore_whole_stash_as_named_window_then_forget_it(setup):
    store, hub, declutter = setup
    run(declutter.stash_window("laptop", "w1"))
    stash = store.stashes.by_name("Music")
    outcome = run(declutter.restore(stash.id, "laptop"))
    assert outcome.ok
    _agent, command = hub.sent[-1]
    assert (command.op, command.urls, command.title) == (
        "open_window",
        [YT + "&t=95s", DOC],
        "Music",
    )
    assert store.sessions.window("laptop", "new-w").name == "Music"
    assert store.stashes.get(stash.id) is None


def test_restore_keep_copy_and_single_item(setup):
    store, hub, declutter = setup
    run(declutter.stash_window("laptop", "w1"))
    stash = store.stashes.by_name("Music")
    run(declutter.restore(stash.id, "laptop", keep=True))
    assert store.stashes.get(stash.id) is not None
    run(declutter.restore_item(stash.id, KEY, "laptop"))
    assert hub.sent[-1][1].op == "open" and hub.sent[-1][1].url == YT + "&t=95s"
    assert [e.item_key for e in store.stashes.get(stash.id).entries] == ["url:" + DOC]
    run(declutter.restore_item(stash.id, "url:" + DOC, "laptop"))
    assert store.stashes.get(stash.id) is None, "empty stashes disappear"


def test_unload_and_gather_matching(setup):
    store, hub, declutter = setup
    n, outcome = run(declutter.unload_matching("laptop", parse_query("song")))
    assert n == 1 and hub.sent[-1][1].op == "discard" and hub.sent[-1][1].tab_uids == ["t1"]
    n, outcome = run(declutter.gather_matching("laptop", parse_query(""), "Everything"))
    assert n == 2 and hub.sent[-1][1].op == "move_tabs"
    assert store.sessions.window("laptop", "new-w").name == "Everything"
    n, outcome = run(declutter.unload_matching("laptop", parse_query("nothing-matches-this")))
    assert n == 0 and not outcome.ok


def test_forget_only_closed_windows(setup, clock):
    store, _, declutter = setup
    assert declutter.forget_window("laptop", "w1") is False  # still open
    SessionSync(store, clock).apply_snapshot(Agent("laptop", clock()), [])
    assert declutter.forget_window("laptop", "w1") is True
    assert store.sessions.window("laptop", "w1") is None
    assert store.items.get(KEY) is not None, "items stay in the library"


def test_forget_closed_windows_older_than(setup, clock):
    store, _, declutter = setup
    SessionSync(store, clock).apply_snapshot(Agent("laptop", clock()), [])
    assert declutter.forget_closed_windows(30) == 0
    clock.advance(days=31)
    assert declutter.forget_closed_windows(30) == 1


def test_idle_filter_uses_last_viewed_or_added(store, clock):
    now = datetime.now(UTC)
    SessionSync(store, clock).apply_snapshot(
        Agent("a", clock()),
        [
            window(
                "w",
                ObservedTab(
                    "t1", 0, "https://ex.com/old", "Old", last_accessed=now - timedelta(days=40)
                ),
                ObservedTab(
                    "t2", 1, "https://ex.com/new", "New", last_accessed=now - timedelta(days=2)
                ),
            )
        ],
    )
    keys = [h.item.key for h in SearchService(store).search("idle:30d")]
    assert keys == ["url:https://ex.com/old"]
    assert (
        parse_query("idle:2w").dates[0].days == 14 and parse_query("idle:6mo").dates[0].days == 180
    )


def test_stashes_survive_export_import(setup, clock):
    store, _, declutter = setup
    run(declutter.stash_window("laptop", "w1"))
    target = Store.open(":memory:")
    import_archive(target, build_archive(store, clock), clock=clock)
    stash = target.stashes.by_name("Music")
    assert stash.purpose == "for the weekend" and len(stash.entries) == 2


def test_bulk_actions_respect_free_text(setup):
    """Regression: free-text terms were ignored by bulk actions (would stash *everything*)."""
    store, hub, declutter = setup
    report = run(declutter.stash_matching("laptop", parse_query("doc"), "Docs"))
    assert report.stashed == 1
    assert [e.item_key for e in store.stashes.by_name("Docs").entries] == ["url:" + DOC]
    assert hub.sent[-1][1].tab_uids == ["t2"]
