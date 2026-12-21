"""Where each page sits on the Meaning map, kept so the map stays put (M8.2).

Owns: map_positions. Positions are in [0, 1]² and only change when the map is explicitly
re-arranged; new pages are placed among their neighbours; closed pages simply vanish.
"""

from __future__ import annotations

from datetime import datetime

from .database import Database, dt_to_db


class MapPositions:
    def __init__(self, db: Database) -> None:
        self._db = db

    def all(self, profile: str) -> dict[str, tuple[float, float, str]]:
        rows = self._db.query(
            "SELECT item_key, x, y, how FROM map_positions WHERE profile = ?", (profile,)
        )
        return {r["item_key"]: (r["x"], r["y"], r["how"]) for r in rows}

    def put(self, profile: str, rows: list[tuple[str, float, float, str]], now: datetime) -> None:
        self._db.executemany(
            "INSERT INTO map_positions (profile, item_key, x, y, how, placed_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (profile, item_key) DO UPDATE SET "
            "x = excluded.x, y = excluded.y, how = excluded.how, placed_at = excluded.placed_at",
            [(profile, k, x, y, how, dt_to_db(now)) for k, x, y, how in rows],
        )
