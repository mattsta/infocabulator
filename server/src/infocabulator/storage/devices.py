"""Paired devices: other machines' browsers / dashboards allowed to use this hub (ADR-0007).

Only a SHA-256 of each token is stored; the token itself is shown once at pairing.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime

from .database import Database, dt_from_db, dt_to_db


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Device:
    name: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None

    @property
    def active(self) -> bool:
        return self.revoked_at is None


class DeviceRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create(self, name: str, token: str, now: datetime) -> Device:
        self._db.execute(
            "INSERT INTO devices (name, token_hash, created_at) VALUES (?, ?, ?)",
            (name, token_hash(token), dt_to_db(now)),
        )
        return Device(name, now, None, None)

    def find_active(self, token: str) -> Device | None:
        row = self._db.query_one(
            "SELECT * FROM devices WHERE token_hash = ? AND revoked_at IS NULL",
            (token_hash(token),),
        )
        return _from_row(row) if row else None

    def touch(self, name: str, now: datetime) -> None:
        self._db.execute(
            "UPDATE devices SET last_used_at = ? WHERE name = ?", (dt_to_db(now), name)
        )

    def revoke(self, name: str, now: datetime) -> bool:
        cursor = self._db.execute(
            "UPDATE devices SET revoked_at = ? WHERE name = ? AND revoked_at IS NULL",
            (dt_to_db(now), name),
        )
        return cursor.rowcount > 0

    def all(self) -> list[Device]:
        return [_from_row(r) for r in self._db.query("SELECT * FROM devices ORDER BY name")]


def _from_row(row) -> Device:
    return Device(
        name=row["name"],
        created_at=dt_from_db(row["created_at"]),
        last_used_at=dt_from_db(row["last_used_at"]),
        revoked_at=dt_from_db(row["revoked_at"]),
    )
