"""Saved views ("points of view"): named queries in the search language."""

from __future__ import annotations

from datetime import datetime

from ..domain.models import SavedView
from .database import Database, dt_from_db, dt_to_db


class ViewRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def save(self, view: SavedView) -> None:
        self._db.execute(
            """
            INSERT INTO views (name, query, description, created_at, updated_at, columns)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET query = excluded.query,
                description = excluded.description, updated_at = excluded.updated_at,
                columns = excluded.columns
            """,
            (
                view.name,
                view.query,
                view.description,
                dt_to_db(view.created_at),
                dt_to_db(view.updated_at),
                ",".join(view.columns),
            ),
        )

    def get(self, name: str) -> SavedView | None:
        row = self._db.query_one("SELECT * FROM views WHERE name = ?", (name,))
        return _from_row(row) if row else None

    def all(self) -> list[SavedView]:
        return [_from_row(r) for r in self._db.query("SELECT * FROM views ORDER BY name")]

    def delete(self, name: str) -> bool:
        return self._db.execute("DELETE FROM views WHERE name = ?", (name,)).rowcount > 0

    def delete_all(self) -> None:
        self._db.execute("DELETE FROM views")


def _from_row(row) -> SavedView:
    created: datetime = dt_from_db(row["created_at"])
    return SavedView(
        name=row["name"],
        query=row["query"],
        description=row["description"],
        created_at=created,
        updated_at=dt_from_db(row["updated_at"]),
        columns=tuple(c for c in row["columns"].split(",") if c),
    )
