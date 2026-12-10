"""Small key/value settings owned by the server (instance id, UI defaults, …)."""

from __future__ import annotations

from .database import Database


class MetaRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def get(self, key: str) -> str | None:
        return self._db.scalar("SELECT value FROM meta WHERE key = ?", (key,))

    def set(self, key: str, value: str) -> None:
        self._db.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def get_or_create(self, key: str, factory) -> str:
        with self._db.transaction():
            value = self.get(key)
            if value is None:
                value = factory()
                self.set(key, value)
            return value
