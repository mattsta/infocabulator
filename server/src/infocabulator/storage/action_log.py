"""The action journal's storage (M9.2). Owns: action_log."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from .database import Database, dt_from_db, dt_to_db


@dataclass(frozen=True, slots=True)
class LoggedAction:
    id: int
    at: datetime
    kind: str
    summary: str
    payload: dict
    undone_at: datetime | None

    @property
    def undone(self) -> bool:
        return self.undone_at is not None


class ActionLog:
    def __init__(self, db: Database) -> None:
        self._db = db

    def record(self, kind: str, summary: str, payload: dict, at: datetime) -> int:
        cursor = self._db.execute(
            "INSERT INTO action_log (at, kind, summary, payload) VALUES (?, ?, ?, ?)",
            (dt_to_db(at), kind, summary, json.dumps(payload)),
        )
        return int(cursor.lastrowid)

    def get(self, action_id: int) -> LoggedAction | None:
        row = self._db.query_one("SELECT * FROM action_log WHERE id = ?", (action_id,))
        return _row(row) if row else None

    def recent(self, since: datetime, limit: int = 100) -> list[LoggedAction]:
        rows = self._db.query(
            "SELECT * FROM action_log WHERE at >= ? ORDER BY id DESC LIMIT ?",
            (dt_to_db(since), limit),
        )
        return [_row(r) for r in rows]

    def update_payload(self, action_id: int, payload: dict) -> None:
        self._db.execute(
            "UPDATE action_log SET payload = ? WHERE id = ?", (json.dumps(payload), action_id)
        )

    def mark_undone(self, action_id: int, at: datetime) -> None:
        self._db.execute(
            "UPDATE action_log SET undone_at = ? WHERE id = ?", (dt_to_db(at), action_id)
        )

    def prune(self, before: datetime) -> int:
        return self._db.execute("DELETE FROM action_log WHERE at < ?", (dt_to_db(before),)).rowcount


def _row(r) -> LoggedAction:
    return LoggedAction(
        id=r["id"],
        at=dt_from_db(r["at"]),
        kind=r["kind"],
        summary=r["summary"],
        payload=json.loads(r["payload"]),
        undone_at=dt_from_db(r["undone_at"]) if r["undone_at"] else None,
    )
