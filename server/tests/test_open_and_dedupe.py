"""M8 — clicking an item never makes a copy; pruning duplicate tabs."""

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import HELLO, barrier, call_while_browser_answers, window
from test_declutter import FakeHub

from infocabulator.bridge.actions import BrowserActions
from infocabulator.bridge.declutter import Declutter
from infocabulator.domain.models import Agent, ObservedTab
from infocabulator.services.playback import PageObservation, PlaybackTracker
from infocabulator.services.session_sync import SessionSync

YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
KEY = "yt:dQw4w9WgXcQ"
T0 = datetime(2026, 12, 1, tzinfo=UTC)


class Hub(FakeHub):
    def __init__(self, current=None, offline=()):
        super().__init__(offline)
        self.current = current

    def current_agent(self):
        return self.current


def run(coro):
    return asyncio.run(coro)


def tab(uid, url, n=0, *, active=False, viewed=None):
    return ObservedTab(uid, n, url, "t", active=active, last_accessed=viewed)


@pytest.fixture
def two_machines(store, clock):
    sync = SessionSync(store, clock)
    sync.apply_snapshot(
        Agent("laptop", clock(), machine="Laptop"),
        [window("lw", tab("l1", YT, viewed=T0), tab("l2", YT, 1, viewed=T0 + timedelta(hours=1)))],
    )
    sync.apply_snapshot(Agent("studio", clock(), machine="Studio"), [window("sw", tab("s1", YT))])
    sync.apply_snapshot(
        Agent("studio", clock(), machine="Studio"),
        [window("sw", tab("s1", YT), tab("s2", "https://ex.com/only-here", 1))],
    )
    return store


def test_open_focuses_the_copy_in_the_browser_you_use(two_machines, clock):
    hub = Hub(current="laptop")
    result = run(BrowserActions(two_machines, hub, clock).open_item(KEY))
    assert (result.action, result.ok) == ("focused", True)
    agent, command = hub.sent[-1]
    assert (agent, command.op, command.tab_uid) == ("laptop", "activate", "l2")  # latest viewed
    assert result.where.startswith("Laptop › ")


def test_open_elsewhere_only_opens_here_and_says_where(two_machines, clock):
    PlaybackTracker(two_machines, clock).observe(
        PageObservation(url="https://ex.com/only-here", position_sec=None)
    )
    hub = Hub(current="laptop")
    result = run(BrowserActions(two_machines, hub, clock).open_item("url:https://ex.com/only-here"))
    assert result.action == "opened" and result.also_open[0].startswith("Studio › ")
    assert hub.sent[-1][1].op == "open"


def test_open_resumes_videos(store, clock):
    SessionSync(store, clock).apply_snapshot(Agent("laptop", clock()), [window("w")])
    PlaybackTracker(store, clock).observe(
        PageObservation(url=YT, duration_sec=213, position_sec=95)
    )
    hub = Hub(current="laptop")
    run(BrowserActions(store, hub, clock).open_item(KEY))
    assert hub.sent[-1][1].url == YT + "&t=95s"


def test_open_exact_tab_and_no_browser_fallback(two_machines, clock):
    hub = Hub(current=None)
    result = run(
        BrowserActions(two_machines, hub, clock).open_item(KEY, agent_id="studio", tab_uid="s1")
    )
    assert result.action == "focused" and hub.sent[-1][1].tab_uid == "s1"
    nobody = Hub(current=None, offline={"laptop", "studio"})
    assert run(BrowserActions(two_machines, nobody, clock).open_item(KEY)).action == "none"


def test_close_duplicates_keeps_latest_viewed_per_browser(two_machines, clock):
    hub = Hub()
    declutter = Declutter(two_machines, BrowserActions(two_machines, hub, clock), clock)
    closed, outcomes = run(declutter.close_duplicates())
    assert closed == 1 and all(o.ok for o in outcomes)
    assert [(a, c.op, c.tab_uids) for a, c in hub.sent] == [("laptop", "close", ["l1"])]


def test_hub_current_agent_is_most_recently_focused():
    from infocabulator.bridge.hub import AgentConnection, AgentHub

    hub = AgentHub()
    assert hub.current_agent() is None
    hub.register(AgentConnection("a", None))
    assert hub.current_agent() == "a"  # only one connected
    hub.register(AgentConnection("b", None))
    assert hub.current_agent() is None  # ambiguous
    hub.note_focus("a", T0)
    hub.note_focus("b", T0 + timedelta(seconds=1))
    assert hub.current_agent() == "b"


def test_open_endpoint_over_a_real_socket(client, container):
    client.cookies.set("infocab_token", container.auth.token)
    snap = {
        "type": "snapshot",
        "windows": [
            {
                "window_uid": "w",
                "focused": True,
                "tabs": [{"tab_uid": "t1", "index": 0, "url": YT, "title": "Song", "active": True}],
            }
        ],
    }
    with client.websocket_connect(f"/ws?token={container.auth.token}") as ws:
        ws.send_text(json.dumps(HELLO))
        ws.receive_text()
        ws.send_text(json.dumps(snap))
        barrier(ws)
        command, response = call_while_browser_answers(
            ws, lambda: client.post("/ui/open", data={"key": KEY})
        )
    assert (command["op"], command["tab_uid"]) == ("activate", "t1")
    assert response.json()["action"] == "focused"
    html = client.get("/ui/explore", params={"by": "site"}).text
    assert f'data-open-key="{KEY}"' in html and "/static/open.js" in html


def test_cleanup_page_offers_pruning(client, container):
    SessionSync(container.store, container.clock).apply_snapshot(
        Agent("a", container.clock()), [window("w", tab("t1", YT), tab("t2", YT, 1))]
    )
    client.cookies.set("infocab_token", container.auth.token)
    html = client.get("/ui/cleanup").text
    assert "Close all duplicate copies" in html and "Keep one" in html
    r = client.post("/ui/duplicates/close", data={"key": KEY})
    assert "Closed 1 duplicate tab(s) (1 browser(s) offline" in r.text  # queued until it returns
    assert container.store.outbox.count("a") == 1
