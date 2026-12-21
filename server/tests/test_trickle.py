"""M9.6 — background reading: only while idle, a few at a time, backs off on failures."""

import asyncio

import pytest
from conftest import window
from test_declutter import FakeHub

from infocabulator.bridge.actions import BrowserActions
from infocabulator.bridge.trickle import BACKOFF, BATCH, ReadingTrickle
from infocabulator.domain.models import Agent, ObservedTab
from infocabulator.services.session_sync import SessionSync


class IdleHub(FakeHub):
    def __init__(self):
        super().__init__()
        self.idle = {"laptop": False}

    def connected_agents(self):
        return list(self.idle)

    def is_idle(self, agent_id):
        return self.idle[agent_id]


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def env(store, clock):
    tabs = [
        ObservedTab(f"t{i}", i, f"https://ex.com/{i}", f"Page {i}", discarded=i > 0)
        for i in range(8)
    ]
    SessionSync(store, clock).apply_snapshot(Agent("laptop", clock()), [window("w", *tabs)])
    hub = IdleHub()
    actions = BrowserActions(store, hub, clock)
    return store, hub, actions, ReadingTrickle(store, actions, hub, clock)


def reads(hub):
    return [c for _, c in hub.sent if c.op == "read_tabs"]


def test_only_while_idle_and_a_few_at_a_time(env):
    _, hub, _, trickle = env
    assert "away" in run(trickle.tick())["laptop"] and not reads(hub)
    hub.idle["laptop"] = True
    assert run(trickle.tick())["laptop"] == f"reading {BATCH} tabs"
    (cmd,) = reads(hub)
    assert len(cmd.tab_uids) == BATCH and cmd.concurrency == 1


def test_no_overlapping_batches_and_backoff_on_failure(env, clock):
    _, hub, actions, trickle = env
    hub.idle["laptop"] = True
    run(trickle.tick())
    assert run(trickle.tick())["laptop"] == "reading"  # still running: no second batch
    actions.note_read_progress("laptop", 0, BATCH, BATCH, True)  # every tab failed
    assert "waiting until" in run(trickle.tick())["laptop"]
    clock.advance(seconds=BACKOFF.total_seconds() + 1)
    assert run(trickle.tick())["laptop"] == f"reading {BATCH} tabs"
    assert len(reads(hub)) == 2


def test_switch_off(env):
    _store, hub, _, trickle = env
    hub.idle["laptop"] = True
    trickle.set_enabled(False)
    assert run(trickle.tick()) == {} and not reads(hub)
    trickle.set_enabled(True)
    assert run(trickle.tick())


def test_content_page_shows_coverage_and_switch(client, container):
    client.cookies.set("infocab_token", container.auth.token)
    html = client.get("/ui/content").text
    assert "open pages read" in html and "Background reading: on" in html
    html = client.post("/ui/content/trickle", data={"on": ""}).text
    assert "Background reading off" in html and container.trickle.enabled is False
