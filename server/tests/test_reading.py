"""M7.4 — reading time and reading position for articles."""

import asyncio
import json

from conftest import HELLO, auth, barrier, snapshot_of
from test_content import ARTICLE, URL
from test_declutter import FakeHub

from infocabulator.bridge.actions import BrowserActions, reading_position
from infocabulator.bridge.declutter import Declutter
from infocabulator.domain.planning import candidates
from infocabulator.services.ingest import Capture, Ingestor, Source
from infocabulator.services.playback import PageObservation, PlaybackTracker

KEY = "url:" + URL


class Hub(FakeHub):
    def current_agent(self):
        return "laptop"


def test_long_pages_get_reading_time_short_ones_dont(store, clock):
    ingest = Ingestor(store, clock)
    ingest.process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    item = store.items.get(KEY)
    words = store.content.views(KEY)[0].capture.word_count
    assert words >= 150 and item.duration_sec == round(words / 230 * 60)
    short = "https://ex.com/login"
    ingest.process_now(Capture(short, Source.PAGE, html="<html><body><p>Sign in</p></body></html>"))
    assert store.items.get("url:" + short).duration_sec is None


def test_videos_keep_their_player_length(store, clock):
    yt = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    PlaybackTracker(store, clock).observe(PageObservation(url=yt, duration_sec=213))
    Ingestor(store, clock).process_now(Capture(yt, Source.YOUTUBE, text="word " * 500))
    assert store.items.get("yt:dQw4w9WgXcQ").duration_sec == 213


def test_scroll_position_is_reading_progress_and_planner_uses_it(store, clock):
    Ingestor(store, clock).process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    PlaybackTracker(store, clock).observe(PageObservation(url=URL, scroll_fraction=0.5))
    item = store.items.get(KEY)
    assert item.progress_ratio == 0.5 or abs(item.progress_ratio - 0.5) < 0.02
    (cand,) = candidates([item], 1.0, clock())
    assert cand.minutes >= 1 and cand.item.key == KEY
    assert 0.48 < reading_position(item) < 0.52


def test_opening_and_restoring_articles_carry_the_position(store, clock):
    Ingestor(store, clock).process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    PlaybackTracker(store, clock).observe(PageObservation(url=URL, scroll_fraction=0.4))
    hub = Hub()
    actions = BrowserActions(store, hub, clock)  # "laptop" hasn't sent a snapshot yet
    asyncio.run(actions.open_item(KEY))
    assert hub.sent[-1][1].op == "open" and 0.38 < hub.sent[-1][1].scroll_fraction < 0.42

    from conftest import agent, window

    from infocabulator.domain.models import ObservedTab
    from infocabulator.services.session_sync import SessionSync

    SessionSync(store, clock).apply_snapshot(
        agent(clock), [window("w", ObservedTab("t", 0, URL, "x"))]
    )
    declutter = Declutter(store, actions, clock)
    report = asyncio.run(declutter.stash_tabs("agent-1", ["t"], into="Read later"))
    asyncio.run(declutter.restore(report.stash_id, "laptop"))
    command = hub.sent[-1][1]
    assert command.op == "open_window" and 0.38 < command.scroll_fractions[0] < 0.42


def test_scroll_fraction_over_the_socket(client, container):
    container.ingest.process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    with client.websocket_connect(f"/ws?token={container.auth.token}") as ws:
        ws.send_text(json.dumps(HELLO))
        ws.receive_text()
        ws.send_text(json.dumps(snapshot_of(URL)))
        ws.send_text(json.dumps({"type": "page_meta", "url": URL, "scroll_fraction": 0.75}))
        barrier(ws)
    item = client.get(f"/api/items/{KEY}", headers=auth(container)).json()["item"]
    assert 0.73 < item["progress_ratio"] < 0.77
    client.cookies.set("infocab_token", container.auth.token)
    assert "min read" in client.get("/ui/plan", params={"minutes": "60"}).text
