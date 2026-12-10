"""Activity log (M6): what happened to which item, when — the basis for history,
digests and "saving vs. watching" views."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from .database import Database, dt_from_db, dt_to_db


class EventKind(StrEnum):
    ADDED = "added"  # first seen anywhere
    OPENED = "opened"  # appeared in a tab
    CLOSED = "closed"  # its last tab in a browser went away
    STATUS = "status"  # detail = new status
    TAGGED = "tagged"  # detail = tag path
    STASHED = "stashed"  # detail = stash name
    RESTORED = "restored"
    WATCHED = "watched"  # amount = seconds of video played
    FOCUSED = "focused"  # amount = seconds visible in a focused window


@dataclass(frozen=True, slots=True)
class Event:
    at: datetime
    kind: EventKind
    item_key: str | None
    agent_id: str | None = None
    amount: int = 0
    detail: str = ""


@dataclass(frozen=True, slots=True)
class WeekTotals:
    week: str  # ISO year-week, e.g. "2026-W50"
    added: int
    finished: int  # status → done
    dropped: int
    watched_sec: int
    focused_sec: int


class EventRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def record(self, events: Iterable[Event]) -> None:
        self._db.executemany(
            "INSERT INTO events (at, kind, item_key, agent_id, amount, detail) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                (dt_to_db(e.at), e.kind.value, e.item_key, e.agent_id, e.amount, e.detail)
                for e in events
            ],
        )

    def for_item(self, item_key: str, limit: int = 50) -> list[Event]:
        rows = self._db.query(
            "SELECT * FROM events WHERE item_key = ? ORDER BY at DESC, id DESC LIMIT ?",
            (item_key, limit),
        )
        return [_event(r) for r in rows]

    def weekly(self, since: datetime) -> list[WeekTotals]:
        rows = self._db.query(
            """
            SELECT strftime('%Y-W%W', at) AS week,
                   sum(kind = 'added') AS added,
                   sum(kind = 'status' AND detail = 'done') AS finished,
                   sum(kind = 'status' AND detail = 'dropped') AS dropped,
                   sum(CASE WHEN kind = 'watched' THEN amount ELSE 0 END) AS watched,
                   sum(CASE WHEN kind = 'focused' THEN amount ELSE 0 END) AS focused
            FROM events WHERE at >= ? GROUP BY week ORDER BY week DESC
            """,
            (dt_to_db(since),),
        )
        return [
            WeekTotals(
                r["week"], r["added"], r["finished"], r["dropped"], r["watched"], r["focused"]
            )
            for r in rows
        ]

    def keys_with(self, kind: EventKind, since: datetime, detail: str | None = None) -> list[str]:
        sql = "SELECT DISTINCT item_key FROM events WHERE kind = ? AND at >= ?"
        params: list[object] = [kind.value, dt_to_db(since)]
        if detail is not None:
            sql += " AND detail = ?"
            params.append(detail)
        return [r["item_key"] for r in self._db.query(sql, params) if r["item_key"]]


def _event(r) -> Event:
    return Event(
        at=dt_from_db(r["at"]),
        kind=EventKind(r["kind"]),
        item_key=r["item_key"],
        agent_id=r["agent_id"],
        amount=r["amount"],
        detail=r["detail"],
    )
