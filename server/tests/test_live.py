"""M9.9 — the live stream sends each event once, then only what changes."""

import asyncio

from conftest import agent, tab, window

from infocabulator.api import routes_live
from infocabulator.services.session_sync import SessionSync


class FakeRequest:
    def __init__(self, rounds):
        self.rounds = rounds

    async def is_disconnected(self):
        self.rounds -= 1
        return self.rounds < 0


def collect(container, rounds, between=None):
    async def go():
        out = []
        async for chunk in routes_live.stream(FakeRequest(rounds), container):
            out.append(chunk)
            if between and chunk.startswith("event: topics"):
                between()
        return out

    return asyncio.run(go())


def test_events_once_then_only_changes(container, monkeypatch):
    monkeypatch.setattr(routes_live, "TICK", 0)
    first = collect(container, rounds=2)
    names = [c.split("\n")[0] for c in first if c.startswith("event:")]
    assert names == ["event: status", "event: reading", "event: topics"]  # 2nd round: nothing new

    def open_a_tab():
        SessionSync(container.store, container.clock).apply_snapshot(
            agent(container.clock), [window("w", tab("t", "https://ex.com/new", "New"))]
        )

    changed = collect(container, rounds=2, between=open_a_tab)
    assert [c.split("\n")[0] for c in changed if c.startswith("event:")].count("event: status") == 2
    assert '"open": 1' in changed[-1]


def test_events_require_login(client):
    assert client.get("/ui/events").status_code == 401
