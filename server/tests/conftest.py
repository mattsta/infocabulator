from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from infocabulator.api.app import create_app
from infocabulator.config import Settings
from infocabulator.container import Container
from infocabulator.domain.models import Agent, ObservedTab, ObservedWindow
from infocabulator.storage import Store


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def store() -> Store:
    s = Store.open(":memory:")
    yield s
    s.close()


def tab(uid: str, url: str, title: str = "", *, index: int = 0, discarded: bool = False):
    return ObservedTab(tab_uid=uid, index=index, url=url, title=title, discarded=discarded)


def window(uid: str, *tabs: ObservedTab, focused: bool = False) -> ObservedWindow:
    return ObservedWindow(window_uid=uid, tabs=tuple(tabs), focused=focused)


def agent(clock: FakeClock, agent_id: str = "agent-1") -> Agent:
    return Agent(agent_id=agent_id, last_seen_at=clock(), browser="Firefox test")


# --- API / WebSocket helpers -------------------------------------------------------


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


def barrier(ws):
    """The server handles a socket's messages in order: an error reply proves all
    earlier messages were processed."""
    ws.send_text("{}")
    assert json.loads(ws.receive_text())["type"] == "error"


def call_while_browser_answers(ws, fn, *, ok=True, error=None, data=None):
    """Run a blocking HTTP call that sends a command, answering it as the browser."""
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(fn)
        command = json.loads(ws.receive_text())
        ws.send_text(
            json.dumps(
                {
                    "type": "command_result",
                    "command_id": command["command_id"],
                    "ok": ok,
                    "error": error,
                    "data": data,
                }
            )
        )
        return command, future.result(timeout=5)
