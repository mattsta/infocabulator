from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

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
