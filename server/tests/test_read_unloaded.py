"""M7.5 — read unloaded tabs now."""

import json

from conftest import HELLO, barrier, call_while_browser_answers
from test_content import ARTICLE

from infocabulator.services.ingest import Capture, Source

SNAP = {
    "type": "snapshot",
    "windows": [
        {
            "window_uid": "w",
            "focused": True,
            "tabs": [
                {
                    "tab_uid": "a",
                    "index": 0,
                    "url": "https://ex.com/a",
                    "title": "A",
                    "discarded": True,
                },
                {
                    "tab_uid": "b",
                    "index": 1,
                    "url": "https://ex.com/b",
                    "title": "B",
                    "discarded": True,
                },
                {
                    "tab_uid": "c",
                    "index": 2,
                    "url": "https://ex.com/c",
                    "title": "C",
                    "discarded": False,
                },
                {"tab_uid": "d", "index": 3, "url": "about:blank", "title": "", "discarded": True},
            ],
        }
    ],
}


def test_read_only_unloaded_never_captured_tabs(client, container):
    container.ingest.process_now(Capture("https://ex.com/b", Source.PAGE, html=ARTICLE))
    client.cookies.set("infocab_token", container.auth.token)
    with client.websocket_connect(f"/ws?token={container.auth.token}") as ws:
        ws.send_text(json.dumps(HELLO))
        ws.receive_text()
        ws.send_text(json.dumps(SNAP))
        barrier(ws)
        assert [t.tab_uid for t in container.actions.unread_tabs("agent-1")] == ["a"]
        assert "1 unloaded tab never read" in client.get("/ui/content").text

        command, response = call_while_browser_answers(
            ws, lambda: client.post("/ui/content/read", data={"agent_id": "agent-1"})
        )
        assert (command["op"], command["tab_uids"], command["concurrency"]) == (
            "read_tabs",
            ["a"],
            3,
        )
        assert "Reading unloaded tabs" in response.text

        ws.send_text(json.dumps({"type": "read_progress", "done": 0, "total": 1}))
        barrier(ws)
        html = client.get("/ui/content").text
        assert "<eva-progress" in html and "0 / 1" in html and 'http-equiv="refresh"' in html

        command, _ = call_while_browser_answers(
            ws, lambda: client.post("/ui/content/read", data={"agent_id": "agent-1", "cancel": "1"})
        )
        assert command["op"] == "read_tabs_cancel"
        ws.send_text(json.dumps({"type": "read_progress", "done": 1, "total": 1, "finished": True}))
        barrier(ws)
        html = client.get("/ui/content").text
        assert "last run: 1 read" in html and 'http-equiv="refresh"' not in html


def test_nothing_to_read(client, container):
    client.cookies.set("infocab_token", container.auth.token)
    r = client.post("/ui/content/read", data={"agent_id": "nobody"})
    assert "Not started: nothing left to read" in r.text
