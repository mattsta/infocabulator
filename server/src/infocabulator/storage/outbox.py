"""Commands waiting for an offline browser; delivered when it reconnects, or expire."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .database import Database, dt_to_db


@dataclass(frozen=True, slots=True)
class QueuedCommand:
    command_id: str
    agent_id: str
    payload: str  # serialized protocol Command


class OutboxRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def put(
        self, command_id: str, agent_id: str, payload: str, now: datetime, expires: datetime
    ) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO outbox (command_id, agent_id, command, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (command_id, agent_id, payload, dt_to_db(now), dt_to_db(expires)),
        )

    def pending(self, agent_id: str, now: datetime) -> list[QueuedCommand]:
        rows = self._db.query(
            "SELECT command_id, agent_id, command FROM outbox "
            "WHERE agent_id = ? AND expires_at > ? ORDER BY created_at",
            (agent_id, dt_to_db(now)),
        )
        return [QueuedCommand(r["command_id"], r["agent_id"], r["command"]) for r in rows]

    def remove(self, command_id: str) -> None:
        self._db.execute("DELETE FROM outbox WHERE command_id = ?", (command_id,))

    def expire(self, now: datetime) -> int:
        return self._db.execute(
            "DELETE FROM outbox WHERE expires_at <= ?", (dt_to_db(now),)
        ).rowcount

    def count(self, agent_id: str | None = None) -> int:
        if agent_id is None:
            return self._db.scalar("SELECT count(*) FROM outbox")
        return self._db.scalar("SELECT count(*) FROM outbox WHERE agent_id = ?", (agent_id,))
