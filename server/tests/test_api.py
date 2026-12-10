import json

import pytest
from fastapi.testclient import TestClient

from infocabulator.api.app import create_app
from infocabulator.config import Settings
from infocabulator.container import Container
from infocabulator.storage import Store


@pytest.fixture
def container(tmp_path, clock):
    c = Container.build(
        Settings(data_dir=tmp_path), store=Store.open(":memory:"), resolvers=[], clock=clock
    )
    return c


@pytest.fixture
def client(container):
    with TestClient(create_app(container, run_worker=False)) as client:
        yield client


def auth(container):
    return {"Authorization": f"Bearer {container.auth.token}"}


HELLO = {"type": "hello", "protocol": 1, "agent_id": "agent-1", "browser": "Firefox"}
SNAPSHOT = {
    "type": "snapshot",
    "windows": [
        {
            "window_uid": "w1",
            "focused": True,
            "tabs": [
                {
                    "tab_uid": "t1",
                    "index": 0,
                    "url": "https://example.com/x",
                    "title": "Xylophones",
                },
            ],
        }
    ],
}


def test_health_is_public_but_search_is_not(client, container):
    assert client.get("/api/health").json()["ok"] is True
    assert client.get("/api/search?q=x").status_code == 401
    assert client.get("/api/search?q=x", headers=auth(container)).status_code == 200


def test_websocket_rejects_bad_token(client):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws?token=nope") as ws:
        ws.receive_text()


def test_extension_flow_snapshot_search_and_command(client, container):
    with client.websocket_connect(f"/ws?token={container.auth.token}") as ws:
        ws.send_text(json.dumps(HELLO))
        welcome = json.loads(ws.receive_text())
        assert welcome["type"] == "welcome"
        ws.send_text(json.dumps(SNAPSHOT))

        # The server processes messages in order; a search after a command round-trip
        # is guaranteed to see the snapshot.
        sent = client.post(
            "/api/commands",
            json={"agent_id": "agent-1", "op": "activate", "tab_uid": "t1"},
            headers=auth(container),
        ).json()
        command = json.loads(ws.receive_text())
        assert sent["delivered"] and command == {
            "type": "command",
            "command_id": sent["command_id"],
            "op": "activate",
            "tab_uid": "t1",
            "url": None,
        }

        hits = client.get("/api/search?q=xylo", headers=auth(container)).json()
        assert hits[0]["item"]["title"] == "Xylophones"
        assert hits[0]["placements"][0]["tab_uid"] == "t1"

        sessions = client.get("/api/sessions", headers=auth(container)).json()
        assert sessions[0]["connected"] is True
        assert sessions[0]["windows"][0]["tabs"][0]["title"] == "Xylophones"


def test_wrong_protocol_version_is_rejected(client, container):
    with client.websocket_connect(f"/ws?token={container.auth.token}") as ws:
        ws.send_text(json.dumps({**HELLO, "protocol": 99}))
        assert json.loads(ws.receive_text())["type"] == "error"


def test_command_to_offline_agent_is_not_delivered(client, container):
    out = client.post(
        "/api/commands",
        json={"agent_id": "nobody", "op": "open", "url": "https://x.y"},
        headers=auth(container),
    ).json()
    assert out["delivered"] is False


def test_dashboard_login_and_pages(client, container):
    assert client.get("/ui").status_code == 401
    r = client.get(f"/ui/login?token={container.auth.token}", follow_redirects=False)
    assert r.status_code == 303 and "infocab_token" in r.headers["set-cookie"]
    client.cookies.set("infocab_token", container.auth.token)
    assert "Search titles" in client.get("/ui").text
    assert client.get("/ui/sessions").status_code == 200


def test_export_import_api(client, container):
    archive = client.get("/api/export", headers=auth(container)).json()
    assert archive["format"] == "infocabulator.archive"
    r = client.post("/api/import?mode=merge", json=archive, headers=auth(container))
    assert r.status_code == 200
