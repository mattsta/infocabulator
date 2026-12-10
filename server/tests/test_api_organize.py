import json

from conftest import HELLO, SNAPSHOT, auth, barrier, call_while_browser_answers

KEY = "url:https://example.com/x"


def connect(client, container, capabilities=()):
    ws = client.websocket_connect(f"/ws?token={container.auth.token}").__enter__()
    ws.send_text(json.dumps({**HELLO, "capabilities": list(capabilities)}))
    ws.receive_text()  # welcome
    ws.send_text(json.dumps(SNAPSHOT))
    barrier(ws)
    return ws


def test_item_edit_tags_views_via_api(client, container):
    ws = connect(client, container)
    h = auth(container)
    r = client.patch(
        f"/api/items/{KEY}",
        json={"status": "queued", "priority": 2, "add_tags": ["Learn/Rust"]},
        headers=h,
    )
    assert r.status_code == 200
    item = r.json()["item"]
    assert (item["status"], item["priority"], item["tags"]) == ("queued", 2, ["learn/rust"])
    assert client.patch(f"/api/items/{KEY}", json={"priority": 9}, headers=h).status_code == 422
    assert client.patch("/api/items/url:nope", json={}, headers=h).status_code == 404

    assert [t["path"] for t in client.get("/api/tags", headers=h).json()] == ["learn", "learn/rust"]
    assert [t["path"] for t in client.get("/api/tags?top=5", headers=h).json()] == ["learn/rust"]
    assert client.post(
        "/api/tags/rename", json={"old": "learn", "new": "study"}, headers=h
    ).json() == {"items": 1}
    hits = client.get("/api/search", params={"q": "#study is:queued"}, headers=h).json()
    assert [x["item"]["key"] for x in hits] == [KEY]

    assert (
        client.post("/api/views", json={"name": "Q", "query": "is:queued"}, headers=h).status_code
        == 200
    )
    assert [v["name"] for v in client.get("/api/views", headers=h).json()] == ["Q"]
    assert client.delete("/api/views/Q", headers=h).json() == {"deleted": True}

    by_url = client.post(
        "/api/items/by-url", json={"url": "https://example.com/x#frag", "status": "done"}, headers=h
    ).json()
    assert (by_url["key"], by_url["status"]) == (KEY, "done")
    ws.__exit__(None, None, None)


def test_naming_a_window_pushes_its_title_to_the_browser(client, container):
    ws = connect(client, container)
    command, response = call_while_browser_answers(
        ws,
        lambda: client.post(
            "/api/windows/name",
            json={"agent_id": "agent-1", "window_uid": "w1", "name": "Rust"},
            headers=auth(container),
        ),
    )
    assert (command["op"], command["window_uid"], command["title"]) == (
        "set_window_title",
        "w1",
        "Rust",
    )
    assert response.json()["ok"] is True
    ws.__exit__(None, None, None)


def test_window_names_are_restored_after_reconnect(client, container):
    ws = connect(client, container)
    container.curation.name_window("agent-1", "w1", "Rust", "")
    ws.__exit__(None, None, None)

    ws = client.websocket_connect(f"/ws?token={container.auth.token}").__enter__()
    ws.send_text(json.dumps(HELLO))
    ws.receive_text()
    ws.send_text(json.dumps(SNAPSHOT))
    command = json.loads(ws.receive_text())
    assert (command["op"], command["title"]) == ("set_window_title", "Rust")
    ws.send_text(
        json.dumps({"type": "command_result", "command_id": command["command_id"], "ok": True})
    )
    ws.__exit__(None, None, None)


def test_grouping_needs_the_capability_and_sends_matching_tabs(client, container):
    h = auth(container)
    ws = connect(client, container)  # no capabilities
    client.patch(f"/api/items/{KEY}", json={"add_tags": ["learn/rust"]}, headers=h)
    out = client.post(
        "/api/actions/group",
        json={"agent_id": "agent-1", "query": "#learn", "title": "rust"},
        headers=h,
    ).json()
    assert out["ok"] is False and "tab-group" in out["error"]
    ws.__exit__(None, None, None)

    ws = connect(client, container, capabilities=["tab_groups"])
    command, response = call_while_browser_answers(
        ws,
        lambda: client.post(
            "/api/actions/group",
            json={"agent_id": "agent-1", "query": "#learn", "title": "rust"},
            headers=h,
        ),
    )
    assert (command["op"], command["tab_uids"], command["title"]) == ("group_tabs", ["t1"], "rust")
    assert command["color"]
    assert response.json()["ok"] is True
    ws.__exit__(None, None, None)


def test_dashboard_organize_pages_and_forms(client, container):
    connect(client, container).__exit__(None, None, None)
    client.cookies.set("infocab_token", container.auth.token)

    r = client.get("/ui/triage")
    assert "Xylophones" in r.text and 'data-key="q"' in r.text
    r = client.post(
        "/ui/triage", data={"key": KEY, "action": "queued", "add_tags": "#music, learn/rust"}
    )
    assert r.status_code == 200 and "Inbox zero" in r.text
    assert container.store.items.get(KEY).status.value == "queued"

    r = client.get("/ui/item", params={"key": KEY})
    assert "music" in r.text and "learn/rust" in r.text
    r = client.post(
        "/ui/item", data={"key": KEY, "priority": "3", "notes": "hi", "remove_tag": "music"}
    )
    assert "Saved" in r.text
    item = container.store.items.get(KEY)
    assert (item.priority, item.notes) == (3, "hi")

    r = client.post("/ui/views", data={"name": "Rusty", "query": "#learn/rust"})
    assert "Saved view" in r.text and "Rusty" in r.text
    r = client.post("/ui/tags/rename", data={"old": "learn/rust", "new": "code/rust"})
    assert "Renamed" in r.text
    assert "code" in client.get("/ui/tags").text
    r = client.post(
        "/ui/windows/name", data={"agent_id": "agent-1", "window_uid": "w1", "name": "Den"}
    )
    assert "Window named" in r.text and "title bar not updated" in r.text  # browser offline
    assert "Den" in client.get("/ui/sessions").text
    assert client.get("/ui", params={"q": "is:queued p:3", "sort": "length"}).status_code == 200
