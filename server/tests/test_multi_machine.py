"""M4 — many machines: auth, provenance, cross-machine actions, offline outbox."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta

import pytest
from conftest import agent, auth, barrier, call_while_browser_answers, tab, window
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from infocabulator.api.app import create_app
from infocabulator.auth import is_loopback
from infocabulator.domain.models import Agent
from infocabulator.domain.query import parse_query
from infocabulator.services.housekeeping import Housekeeper
from infocabulator.services.playback import PageObservation
from infocabulator.services.search import SearchService
from infocabulator.services.session_sync import SessionSync

YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
KEY = "yt:dQw4w9WgXcQ"


def hello(agent_id, machine="", caps=()):
    return {
        "type": "hello",
        "protocol": 1,
        "agent_id": agent_id,
        "browser": "Firefox 146",
        "machine": machine,
        "platform": "mac/aarch64",
        "capabilities": list(caps),
    }


def snapshot(window_uid, *tabs):
    return {
        "type": "snapshot",
        "windows": [
            {
                "window_uid": window_uid,
                "tabs": [
                    {"tab_uid": uid, "index": n, "url": url, "title": title}
                    for n, (uid, url, title) in enumerate(tabs)
                ],
            }
        ],
    }


@contextmanager
def join(client, token, agent_id, machine, *tabs, window_uid="w"):
    """A simulated browser connected for the duration of the ``with`` block."""
    with client.websocket_connect(f"/ws?token={token}") as ws:
        ws.send_text(json.dumps(hello(agent_id, machine)))
        assert json.loads(ws.receive_text())["type"] == "welcome"
        ws.send_text(json.dumps(snapshot(window_uid, *tabs)))
        barrier(ws)
        yield ws


@pytest.fixture
def remote(container):
    """A client that appears to come from another machine on the LAN."""
    with TestClient(create_app(container, run_worker=False), client=("192.168.1.20", 50000)) as c:
        yield c


# --- auth --------------------------------------------------------------------------------


def test_loopback_detection():
    assert is_loopback("127.0.0.1") and is_loopback("::1") and is_loopback("testclient")
    assert not is_loopback("192.168.1.20") and not is_loopback(None) and not is_loopback("evil")


def test_owner_token_only_works_locally(client, remote, container):
    owner = auth(container)
    assert client.get("/api/status", headers=owner).status_code == 200
    assert remote.get("/api/status", headers=owner).status_code == 401
    with (
        pytest.raises(WebSocketDisconnect),
        remote.websocket_connect(f"/ws?token={container.auth.token}") as ws,
    ):
        ws.receive_text()


def test_paired_device_works_remotely_until_revoked(client, remote, container):
    r = client.post("/api/devices", json={"name": "Studio  Mac"}, headers=auth(container))
    assert r.json()["name"] == "Studio Mac"
    device = {"Authorization": f"Bearer {r.json()['token']}"}
    assert remote.get("/api/status", headers=device).status_code == 200
    assert (
        client.post(
            "/api/devices", json={"name": "Studio Mac"}, headers=auth(container)
        ).status_code
        == 409
    )
    # devices cannot manage devices
    assert remote.get("/api/devices", headers=device).status_code == 403
    listed = client.get("/api/devices", headers=auth(container)).json()
    assert listed[0]["name"] == "Studio Mac" and listed[0]["last_used_at"] is not None
    assert client.delete("/api/devices/Studio Mac", headers=auth(container)).json() == {
        "revoked": True
    }
    assert remote.get("/api/status", headers=device).status_code == 401


def test_tokens_are_stored_hashed(client, container):
    token = client.post("/api/devices", json={"name": "x"}, headers=auth(container)).json()["token"]
    stored = container.store.db.scalar("SELECT token_hash FROM devices WHERE name = 'x'")
    assert token not in stored and len(stored) == 64


# --- provenance ------------------------------------------------------------------------------


def test_hello_records_machine_platform_and_address(client, remote, container):
    token = client.post("/api/devices", json={"name": "studio"}, headers=auth(container)).json()[
        "token"
    ]
    with join(remote, token, "agent-studio", "Studio Mac", ("s1", YT, "Song")):
        pass
    a = container.store.sessions.agent("agent-studio")
    assert (a.machine, a.platform, a.remote_addr) == ("Studio Mac", "mac/aarch64", "192.168.1.20")
    assert a.display_name == "Studio Mac · Firefox 146"
    (sighting,) = container.store.sessions.sightings(KEY)
    assert sighting.agent.machine == "Studio Mac"
    hit = client.get(f"/api/items/{KEY}", headers=auth(container)).json()
    assert hit["placements"][0]["where"].startswith("Studio Mac › ")


def test_on_filter_matches_machine_names(store, clock):
    sync = SessionSync(store, clock)
    sync.apply_snapshot(Agent("a1", clock(), machine="Studio Mac"), [window("w", tab("t", YT))])
    sync.apply_snapshot(
        Agent("a2", clock(), machine="Work Laptop"), [window("w", tab("u", "https://ex.com/"))]
    )
    search = SearchService(store)
    assert [h.item.key for h in search.run(parse_query("on:studio-mac"))] == [KEY]
    assert [h.item.key for h in search.run(parse_query("on:work"))] == ["url:https://ex.com/"]
    assert len(search.run(parse_query("on:studio on:work"))) == 2
    assert search.run(parse_query("on:a1")) and not search.run(parse_query("on:nowhere"))


# --- cross-machine actions ---------------------------------------------------------------------


def test_summon_moves_a_video_between_machines_with_resume_position(client, container):
    h = auth(container)
    token = container.auth.token
    with (
        join(client, token, "laptop", "Laptop") as laptop,
        join(client, token, "studio", "Studio", ("s1", YT, "Song")) as studio,
    ):
        container.playback.observe(PageObservation(url=YT, duration_sec=213, position_sec=95))
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(
                client.post,
                "/api/actions/summon",
                json={"item_key": KEY, "to_agent": "laptop", "close_elsewhere": True},
                headers=h,
            )
            opened = json.loads(laptop.receive_text())
            assert (opened["op"], opened["url"]) == ("open", YT + "&t=95s")
            laptop.send_text(
                json.dumps(
                    {"type": "command_result", "command_id": opened["command_id"], "ok": True}
                )
            )
            closed = json.loads(studio.receive_text())
            assert (closed["op"], closed["tab_uids"]) == ("close", ["s1"])
            studio.send_text(
                json.dumps(
                    {"type": "command_result", "command_id": closed["command_id"], "ok": True}
                )
            )
            report = future.result(timeout=5).json()
    assert report["opened"]["ok"] and report["closed"][0]["ok"]


def test_offline_browser_gets_queued_commands_on_reconnect(client, container):
    h = auth(container)
    token = container.auth.token
    with join(client, token, "studio", "Studio", ("s1", YT, "Song")):
        pass
    out = client.post(
        "/api/actions/tabs",
        json={"agent_id": "studio", "tab_uids": ["s1"], "op": "discard"},
        headers=h,
    ).json()
    assert out == {
        "delivered": False,
        "ok": False,
        "error": "queued until it reconnects",
        "queued": True,
    }
    assert container.store.outbox.count("studio") == 1
    # focusing can't be queued: it only makes sense right now
    out = client.post(
        "/api/commands", json={"agent_id": "studio", "op": "activate", "tab_uid": "s1"}, headers=h
    ).json()
    assert out["queued"] is False and out["delivered"] is False

    with client.websocket_connect(f"/ws?token={token}") as ws:
        ws.send_text(json.dumps(hello("studio", "Studio")))
        ws.receive_text()
        ws.send_text(json.dumps(snapshot("w", ("s1", YT, "Song"))))
        queued = json.loads(ws.receive_text())
        assert (queued["op"], queued["tab_uids"]) == ("discard", ["s1"])
        ws.send_text(
            json.dumps({"type": "command_result", "command_id": queued["command_id"], "ok": True})
        )
        barrier(ws)
    assert container.store.outbox.count("studio") == 0


def test_send_window_recreates_it_and_names_the_new_window(client, container):
    token = container.auth.token
    with join(
        client,
        token,
        "studio",
        "Studio",
        ("s1", YT, "Song"),
        ("s2", "https://ex.com/a", "A"),
        window_uid="ws",
    ):
        container.curation.name_window("studio", "ws", "Music", "")
        with join(client, token, "laptop", "Laptop") as laptop:
            command, response = call_while_browser_answers(
                laptop,
                lambda: client.post(
                    "/api/actions/send-window",
                    json={"from_agent": "studio", "window_uid": "ws", "to_agent": "laptop"},
                    headers=auth(container),
                ),
                data={"window_uid": "new-w"},
            )
    assert (command["op"], command["urls"], command["title"]) == (
        "open_window",
        [YT, "https://ex.com/a"],
        "Music",
    )
    assert response.json()["opened"]["ok"] is True
    assert container.store.sessions.window("laptop", "new-w").name == "Music"


# --- housekeeping --------------------------------------------------------------------------------


def test_stale_browsers_windows_close_and_expired_commands_drop(store, clock):
    SessionSync(store, clock).apply_snapshot(agent(clock, "old"), [window("w", tab("t", YT))])
    store.outbox.put("c1", "old", "{}", clock(), clock() + timedelta(hours=1))
    keeper = Housekeeper(store, clock, stale_agent_hours=72)
    assert keeper.run_once() == {
        "stale_windows_closed": 0,
        "commands_expired": 0,
        "history_forgotten": 0,
        "backed_up": 0,
    }
    clock.advance(hours=73)
    assert keeper.run_once() == {
        "stale_windows_closed": 1,
        "commands_expired": 1,
        "history_forgotten": 0,
        "backed_up": 0,
    }
    assert store.sessions.open_tab_count() == 0
    assert store.sessions.placements_in_window("old", "w"), "layout is kept"
