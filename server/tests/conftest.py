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
from infocabulator.storage.vectors import ChunkVector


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
        Settings(
            data_dir=tmp_path, embed_profile="", allowed_hosts=("testserver",)
        ),  # never touch a real llama-server
        store=Store.open(":memory:"),
        resolvers=[],
        clock=clock,
        embedder=FakeEmbedder(),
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


# --- deterministic embeddings for tests ----------------------------------------------


class FakeEmbedder:
    """Bag-of-words random projection: texts sharing words get similar unit vectors."""

    profile_name = "fake"
    DIMS = 64

    def _vec(self, text: str):
        import hashlib

        import numpy as np

        v = np.zeros(self.DIMS, dtype=np.float32)
        for word in text.lower().split():
            seed = int.from_bytes(hashlib.blake2b(word.encode(), digest_size=4).digest())
            v += np.random.default_rng(seed).standard_normal(self.DIMS).astype(np.float32)
        n = float(np.linalg.norm(v))
        return v / n if n else None

    def document(self, source, title, head, text, headings=()):
        pieces = [head] if head.strip() else []
        pieces += [p for p in text.split("\n\n") if p.strip()][:20]
        return [
            ChunkVector(source, i, self._vec(p), None, None, "")
            for i, p in enumerate(pieces)
            if self._vec(p) is not None
        ]

    def query(self, text):
        return self._vec(text)

    def clustering(self, texts):
        return [self._vec(t) for t in texts]


def open_tabs(store: Store, clock, *urls: str, agent_id: str = "agent-tabs") -> None:
    """Make ``urls`` open tabs — the real precondition for any captured page (only active
    items appear by default)."""
    from infocabulator.services.session_sync import SessionSync

    SessionSync(store, clock).apply_snapshot(
        agent(clock, agent_id),
        [window("open-tabs", *(tab(f"o{i}", u, index=i) for i, u in enumerate(urls)))],
    )


def snapshot_of(*urls: str) -> dict:
    """Wire snapshot with ``urls`` open in one window (send after HELLO)."""
    return {
        "type": "snapshot",
        "windows": [
            {
                "window_uid": "w-open",
                "focused": True,
                "tabs": [
                    {"tab_uid": f"o{i}", "index": i, "url": u, "title": ""}
                    for i, u in enumerate(urls)
                ],
            }
        ],
    }
