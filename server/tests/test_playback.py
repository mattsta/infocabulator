import json

from conftest import agent, tab, window
from test_api import HELLO, auth, client, container  # noqa: F401 — fixtures

from infocabulator.services.playback import PageObservation, PlaybackTracker
from infocabulator.services.session_sync import SessionSync

YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
KEY = "yt:dQw4w9WgXcQ"


def test_player_report_sets_duration_progress_and_channel(store, clock):
    item = PlaybackTracker(store, clock).observe(
        PageObservation(
            url=YT,
            title="(1) Song - YouTube",
            channel="Rick",
            duration_sec=213.4,
            position_sec=61.9,
        )
    )
    assert (item.title, item.channel, item.duration_sec, item.progress_sec) == (
        "Song",
        "Rick",
        213,
        61,
    )
    assert not item.needs_resolution


def test_snapshot_t_param_seeds_progress(store, clock):
    SessionSync(store, clock).apply_snapshot(agent(clock), [window("w", tab("t", YT + "&t=95s"))])
    assert store.items.get(KEY).progress_sec == 95


def test_page_meta_over_websocket(client, container):  # noqa: F811
    with client.websocket_connect(f"/ws?token={container.auth.token}") as ws:
        ws.send_text(json.dumps(HELLO))
        ws.receive_text()
        ws.send_text(
            json.dumps(
                {
                    "type": "page_meta",
                    "tab_uid": "t1",
                    "url": YT,
                    "duration_sec": 213,
                    "published_at": "2009-10-24T23:57:33-07:00",
                    "position_sec": 100,
                    "paused": True,
                }
            )
        )
        # A command round-trip guarantees the page_meta was processed first.
        client.post(
            "/api/commands",
            json={"agent_id": "agent-1", "op": "open", "url": YT},
            headers=auth(container),
        )
        ws.receive_text()
    hit = client.get(f"/api/items/{KEY}", headers=auth(container)).json()
    assert (hit["item"]["duration_sec"], hit["item"]["progress_sec"]) == (213, 100)
    assert round(hit["item"]["progress_ratio"], 2) == 0.47
    assert hit["item"]["published_at"].startswith("2009-10-25")


def test_cleanup_lists_duplicates(store, clock):
    from infocabulator.services.search import SearchService

    SessionSync(store, clock).apply_snapshot(
        agent(clock), [window("w", tab("a", YT), tab("b", YT + "&t=5", index=1))]
    )
    (hit,) = SearchService(store).duplicates()
    assert hit.item.key == KEY and len(hit.placements) == 2


def test_page_load_without_playback_sets_length_but_not_progress(store, clock):
    item = PlaybackTracker(store, clock).observe(
        PageObservation(url=YT, title="Song", channel="Rick", duration_sec=213)
    )
    assert (item.duration_sec, item.progress_sec) == (213, None)
