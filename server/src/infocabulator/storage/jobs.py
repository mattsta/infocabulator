"""Persistent resolution job queue (survives server restarts)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .active import active_sql
from .database import Database, dt_from_db, dt_to_db

METADATA = "metadata"


@dataclass(frozen=True, slots=True)
class Job:
    item_key: str
    kind: str
    attempts: int
    next_at: datetime
    last_error: str | None


class JobRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def enqueue(self, item_key: str, now: datetime, kind: str = METADATA) -> bool:
        """Queue a job unless one already exists. Returns True if newly queued."""
        cursor = self._db.execute(
            "INSERT OR IGNORE INTO jobs (item_key, kind, next_at) VALUES (?, ?, ?)",
            (item_key, kind, dt_to_db(now)),
        )
        return cursor.rowcount > 0

    def enqueue_missing(self, now: datetime, kind: str = METADATA) -> int:
        """Queue every *active* pending item that has no job (self-healing after upgrades/
        imports). History is never looked up."""
        cursor = self._db.execute(
            f"""
            INSERT OR IGNORE INTO jobs (item_key, kind, next_at)
            SELECT i.key, ?, ? FROM items i
            WHERE i.resolution = 'pending' AND i.kind != 'internal' AND {active_sql()}
            """,
            (kind, dt_to_db(now)),
        )
        return cursor.rowcount

    def due(self, now: datetime, limit: int) -> list[Job]:
        rows = self._db.query(
            "SELECT * FROM jobs WHERE next_at <= ? ORDER BY next_at LIMIT ?",
            (dt_to_db(now), limit),
        )
        return [
            Job(r["item_key"], r["kind"], r["attempts"], dt_from_db(r["next_at"]), r["last_error"])
            for r in rows
        ]

    def next_due_at(self) -> datetime | None:
        value = self._db.scalar("SELECT min(next_at) FROM jobs")
        return dt_from_db(value) if value else None

    def reschedule(self, job: Job, next_at: datetime, error: str) -> None:
        self._db.execute(
            "UPDATE jobs SET attempts = attempts + 1, next_at = ?, last_error = ? "
            "WHERE item_key = ? AND kind = ?",
            (dt_to_db(next_at), error[:500], job.item_key, job.kind),
        )

    def complete(self, job: Job) -> None:
        self._db.execute(
            "DELETE FROM jobs WHERE item_key = ? AND kind = ?", (job.item_key, job.kind)
        )

    def pending_count(self) -> int:
        return self._db.scalar("SELECT count(*) FROM jobs")
