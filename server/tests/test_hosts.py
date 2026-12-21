"""M9.14 — the server only answers to its own names (DNS-rebinding defence)."""

import pytest
from starlette.websockets import WebSocketDisconnect

from infocabulator.api.hosts import allowed, host_name, machine_names


@pytest.mark.parametrize(
    "header",
    [
        "127.0.0.1:8737",
        "localhost:8737",
        "[::1]:8737",
        "192.168.1.20:8737",
        "localhost",
        "LOCALHOST",
    ],
)
def test_local_and_ip_hosts_allowed(header):
    assert allowed(header)


@pytest.mark.parametrize(
    "header", ["evil.example.com", "evil.example.com:8737", "127.0.0.1.nip.io:8737", ""]
)
def test_other_names_refused(header):
    assert not allowed(header)


def test_configured_and_machine_names():
    assert allowed("hub.lan:8737", ["hub.lan"])
    assert all(allowed(f"{n}:8737") for n in machine_names())
    assert host_name("[fe80::1]:80") == "fe80::1"


def test_http_and_websocket_blocked_for_foreign_host(client):
    r = client.get("/api/health", headers={"host": "evil.example.com:8737"})
    assert r.status_code == 400 and "unknown host" in r.text
    assert client.get("/api/health", headers={"host": "127.0.0.1:8737"}).status_code == 200
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/ws", headers={"host": "evil.example.com"}) as ws,
    ):
        ws.receive_text()
