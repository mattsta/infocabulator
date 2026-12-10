import json

import pytest
from conftest import HELLO, SNAPSHOT, auth, barrier, call_while_browser_answers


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
        barrier(ws)

        command, response = call_while_browser_answers(
            ws,
            lambda: client.post(
                "/api/commands",
                json={"agent_id": "agent-1", "op": "activate", "tab_uid": "t1"},
                headers=auth(container),
            ),
        )
        assert (command["op"], command["tab_uid"]) == ("activate", "t1")
        assert response.json() == {"delivered": True, "ok": True, "error": None, "queued": False}

        hits = client.get("/api/search?q=xylo", headers=auth(container)).json()
        assert hits[0]["item"]["title"] == "Xylophones"
        assert hits[0]["placements"][0]["tab_uid"] == "t1"

        sessions = client.get("/api/sessions", headers=auth(container)).json()
        assert sessions[0]["connected"] is True
        assert sessions[0]["windows"][0]["tabs"][0]["title"] == "Xylophones"


def test_browser_failure_is_reported_back(client, container):
    with client.websocket_connect(f"/ws?token={container.auth.token}") as ws:
        ws.send_text(json.dumps(HELLO))
        ws.receive_text()
        _, response = call_while_browser_answers(
            ws,
            lambda: client.post(
                "/api/commands",
                json={"agent_id": "agent-1", "op": "activate", "tab_uid": "gone"},
                headers=auth(container),
            ),
            ok=False,
            error="unknown tab gone",
        )
        assert response.json() == {
            "delivered": True,
            "ok": False,
            "error": "unknown tab gone",
            "queued": False,
        }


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
    assert "is:queued" in client.get("/ui").text
    assert client.get("/ui/sessions").status_code == 200


def test_export_import_api(client, container):
    archive = client.get("/api/export", headers=auth(container)).json()
    assert archive["format"] == "infocabulator.archive"
    r = client.post("/api/import?mode=merge", json=archive, headers=auth(container))
    assert r.status_code == 200
