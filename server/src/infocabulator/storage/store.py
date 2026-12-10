"""Store: one Database, all repositories. The unit the rest of the app depends on."""

from __future__ import annotations

import uuid
from pathlib import Path

from .database import Database
from .item_query import ItemFinder
from .items import ItemRepository
from .jobs import JobRepository
from .search_index import SearchIndex
from .sessions import SessionRepository
from .tags import TagRepository
from .views import ViewRepository


class Store:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.index = SearchIndex(db)
        self.items = ItemRepository(db, self.index)
        self.sessions = SessionRepository(db)
        self.tags = TagRepository(db, self.index)
        self.jobs = JobRepository(db)
        self.views = ViewRepository(db)
        self.finder = ItemFinder(db)

    @classmethod
    def open(cls, path: Path | str) -> Store:
        if isinstance(path, Path):
            path.parent.mkdir(parents=True, exist_ok=True)
        return cls(Database(path))

    def instance_id(self) -> str:
        """Stable identity of this server's data (ADR-0006)."""
        with self.db.transaction():
            row = self.db.query_one("SELECT value FROM meta WHERE key = 'instance_id'")
            if row:
                return row["value"]
            value = str(uuid.uuid4())
            self.db.execute("INSERT INTO meta (key, value) VALUES ('instance_id', ?)", (value,))
            return value

    def close(self) -> None:
        self.db.close()
