"""M9.2 — every journaled action round-trips: do → undo → the state before."""

import asyncio

import pytest
from conftest import window
from test_declutter import DOC, YT, FakeHub

from infocabulator.bridge.actions import BrowserActions
from infocabulator.bridge.declutter import Declutter
from infocabulator.domain.models import Agent, ObservedTab
from infocabulator.domain.query import parse_query
from infocabulator.services.journal import ActionJournal
from infocabulator.services.session_sync import SessionSync


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def env(store, clock):
    SessionSync(store, clock).apply_snapshot(
        Agent("laptop", clock(), machine="Laptop"),
        [
            window(
                "w1",
                ObservedTab("t1", 0, YT, "Song"),
                ObservedTab("t2", 1, DOC, "Doc"),
                ObservedTab("t3", 2, DOC, "Doc again"),
            )
        ],
    )
    hub = FakeHub()
    actions = BrowserActions(store, hub, clock)
    journal = ActionJournal(store, actions, clock)
    return store, hub, Declutter(store, actions, clock, journal), journal


def reopened(hub):
    return [(a, c.window_uid, c.urls, c.indexes) for a, c in hub.sent if c.op == "reopen"]


def test_close_duplicates_then_undo_reopens_at_the_old_position(env):
    _store, hub, declutter, journal = env
    closed, _ = run(declutter.close_duplicates())
    assert closed == 1 and declutter.last_action is not None
    result = run(journal.undo(declutter.last_action))
    assert result.ok and "reopened 1 tab" in result.message
    ((agent, win, urls, indexes),) = reopened(hub)
    assert (agent, win, urls) == ("laptop", "w1", [DOC]) and indexes[0] in (1, 2)
    assert not run(journal.undo(declutter.last_action)).ok  # only once


def test_stash_then_undo_reopens_and_empties_the_stash(env):
    store, hub, declutter, journal = env
    report = run(declutter.stash_matching("laptop", parse_query("kind:video"), "Videos"))
    assert report.stashed == 1 and report.action_id
    assert run(journal.undo(report.action_id)).ok
    assert reopened(hub)[0][2] == [YT]
    assert store.stashes.get(report.stash_id) is None  # emptied → removed


def test_tags_and_decisions_are_reversed(env):
    store, _hub, _declutter, journal = env
    key = "url:https://example.com/doc"
    store.tags.add_to_item(key, ["old"], store.items.get(key).added_at)
    action = journal.record("tag", "Tagged", tags=[(key, "new")], decision=("topic", ("a", "b")))
    store.tags.add_to_item(key, ["new"], store.items.get(key).added_at)
    store.discovery.decide("topic", ("a", "b"), "accepted", "x", env[0].items.get(key).added_at)
    assert run(journal.undo(action)).ok
    assert store.tags.tags_for([key])[key] == ("old",)  # only the tag the action added is gone
    assert store.discovery.decisions("topic") == {}


def test_nothing_to_undo_is_not_journaled(env):
    _, _, _declutter, journal = env
    assert journal.record("tag", "nothing") is None


def test_undo_expires_after_a_day(env, clock):
    _, _, declutter, journal = env
    run(declutter.close_duplicates())
    clock.advance(hours=25)
    result = run(journal.undo(declutter.last_action))
    assert not result.ok and "Too old" in result.message


def test_undo_over_http_and_activity_page(client, container):
    SessionSync(container.store, container.clock).apply_snapshot(
        Agent("agent-1", container.clock()),
        [window("w", ObservedTab("a", 0, DOC, "Doc"), ObservedTab("b", 1, DOC, "Doc"))],
    )
    client.cookies.set("infocab_token", container.auth.token)
    page = client.post("/ui/duplicates/close", data={})
    assert "Closed 1 duplicate" in page.text and 'action="/ui/undo"' in page.text
    activity = client.get("/ui/activity").text
    assert "Closed 1 duplicate tab" in activity and "Undo" in activity
    action_id = container.journal.recent()[0].id
    done = client.post("/ui/undo", data={"id": action_id, "back": "/ui/cleanup"})
    assert "Undid" in done.text or "Couldn" in done.text  # no browser connected in tests


def test_tabs_that_did_not_close_are_not_journaled(store, clock):
    """Regression: a browser that didn't answer left a journal entry that would reopen a
    tab that was never closed."""
    from infocabulator.bridge.hub import Outcome

    class SilentHub(FakeHub):
        async def request(self, agent_id, command, timeout=5.0):
            self.sent.append((agent_id, command))
            return Outcome(delivered=True, ok=False, error="browser did not answer in time")

    SessionSync(store, clock).apply_snapshot(
        Agent("laptop", clock()),
        [window("w", ObservedTab("a", 0, DOC, "D"), ObservedTab("b", 1, DOC, "D"))],
    )
    hub = SilentHub()
    actions = BrowserActions(store, hub, clock)
    declutter = Declutter(store, actions, clock, ActionJournal(store, actions, clock))
    closed, _ = run(declutter.close_duplicates())
    assert closed == 0 and declutter.last_action is None
