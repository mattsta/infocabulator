"""Store: one Database, all repositories. The unit the rest of the app depends on."""

from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path

from .action_log import ActionLog
from .active import ActiveItems
from .content import ContentRepository
from .database import Database
from .devices import DeviceRepository
from .discovery import DiscoveryRepository
from .events import EventRepository
from .item_query import ItemFinder
from .items import ItemRepository
from .jobs import JobRepository
from .map_positions import MapPositions
from .meta import MetaRepository
from .outbox import OutboxRepository
from .search_index import SearchIndex
from .sessions import SessionRepository
from .stashes import StashRepository
from .tags import TagRepository
from .topics import TopicRepository
from .vectors import VectorRepository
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
        self.meta = MetaRepository(db)
        self.devices = DeviceRepository(db)
        self.outbox = OutboxRepository(db)
        self.stashes = StashRepository(db)
        self.events = EventRepository(db)
        self.vectors = VectorRepository(db)
        self.discovery = DiscoveryRepository(db)
        self.topics = TopicRepository(db)
        self.content = ContentRepository(db, self.meta)
        self.finder = ItemFinder(db, self.index, self.content)
        self.positions = MapPositions(db)
        self.action_log = ActionLog(db)
        self.active = ActiveItems(db)  # the one definition of "open now"

    def forget_items(self, keys: list[str]) -> None:
        """Delete items and everything about them (each repository removes what it owns)."""
        if keys:
            self.content.forget(keys)
            self.items.delete(keys)

    def forget_history(self, seen_before: datetime, batch: int = 500) -> int:
        """Delete untouched closed items last open before ``seen_before`` (see
        ItemRepository.untouched_history). Returns how many were forgotten."""
        forgotten = 0
        while keys := self.items.untouched_history(seen_before, batch):
            self.content.forget(keys)
            self.items.delete(keys)
            forgotten += len(keys)
        return forgotten

    @classmethod
    def open(cls, path: Path | str, before_migrate=None) -> Store:
        if isinstance(path, Path):
            path.parent.mkdir(parents=True, exist_ok=True)
        return cls(Database(path, before_migrate))

    def instance_id(self) -> str:
        """Stable identity of this server's data (ADR-0006)."""
        return self.meta.get_or_create("instance_id", lambda: str(uuid.uuid4()))

    def close(self) -> None:
        self.db.close()
