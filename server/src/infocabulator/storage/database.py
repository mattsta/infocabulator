"""SQLite connection with re-entrant transactions and ordered migrations."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, overload

from ..domain.identity import site_of
from .migrations import MIGRATIONS

Params = Sequence[Any] | dict[str, Any]


class Database:
    def __init__(
        self,
        path: Path | str,
        before_migrate: Callable[[Database, int, int], None] | None = None,
    ) -> None:
        """``before_migrate(db, from_version, to_version)`` runs before an *existing*
        database is migrated — used to take a backup first (M9.1)."""
        self._before_migrate = before_migrate
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._depth = 0
        # SQL can sort/filter by site: host(url) → "example.com" (no "www.").
        self._conn.create_function("host", 1, site_of, deterministic=True)
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA busy_timeout = 5000")
        if str(path) != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Re-entrant: only the outermost block commits or rolls back."""
        with self._lock:
            outer = self._depth == 0
            if outer:
                self._conn.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield
            except BaseException:
                self._depth -= 1
                if outer:
                    self._conn.execute("ROLLBACK")
                raise
            else:
                self._depth -= 1
                if outer:
                    self._conn.execute("COMMIT")

    def execute(self, sql: str, params: Params = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def executemany(self, sql: str, rows: Sequence[Params]) -> None:
        with self._lock:
            self._conn.executemany(sql, rows)

    def query(self, sql: str, params: Params = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: Params = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def scalar(self, sql: str, params: Params = ()) -> Any:
        row = self.query_one(sql, params)
        return row[0] if row is not None else None

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def backup(self, target: sqlite3.Connection) -> None:
        """Copy this database into ``target`` (SQLite online backup: consistent while live)."""
        with self._lock:
            self._conn.backup(target)

    def _migrate(self) -> None:
        with self._lock:
            current = self._conn.execute("PRAGMA user_version").fetchone()[0]
            if 0 < current < len(MIGRATIONS) and self._before_migrate is not None:
                self._before_migrate(self, current, len(MIGRATIONS))
            for version, script in enumerate(MIGRATIONS[current:], start=current + 1):
                self._conn.executescript(
                    f"BEGIN;\n{script}\nPRAGMA user_version = {version};\nCOMMIT;"
                )


# --- value codecs shared by repositories ----------------------------------------


def dt_to_db(value: datetime | None) -> str | None:
    """Always UTC, so stored strings sort chronologically."""
    return value.astimezone(UTC).isoformat() if value is not None else None


@overload
def dt_from_db(value: str) -> datetime: ...
@overload
def dt_from_db(value: None) -> None: ...
def dt_from_db(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value is not None else None


def placeholders(n: int) -> str:
    return ",".join("?" * n)
