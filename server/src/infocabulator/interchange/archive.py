"""``infocabulator.archive`` v1 — see docs/interchange-format.md."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..domain.identity import ItemKind
from ..domain.models import ItemStatus, Resolution, TitleSource

ARCHIVE_FORMAT = "infocabulator.archive"
ARCHIVE_VERSION = 1


class _Model(BaseModel):
    # Ignore unknown fields so v1 readers can read v1.x archives.
    model_config = ConfigDict(extra="ignore")


class ArchiveSource(_Model):
    app: str = "infocabulator"
    app_version: str
    instance_id: str


class ArchiveTag(_Model):
    path: str
    color: str | None = None
    description: str = ""


class ArchiveItem(_Model):
    key: str
    kind: ItemKind
    url: str
    title: str | None = None
    title_source: TitleSource | None = None
    channel: str | None = None
    thumbnail_url: str | None = None
    duration_sec: int | None = None
    progress_sec: int | None = None
    published_at: datetime | None = None  # v1.1 (M2), optional
    status: ItemStatus = ItemStatus.INBOX
    priority: int = Field(default=0, ge=0, le=3)
    notes: str = ""
    tags: list[str] = []
    resolution: Resolution = Resolution.PENDING
    added_at: datetime
    updated_at: datetime
    last_seen_at: datetime | None = None
    first_opened_at: datetime | None = None  # v1.4, optional
    last_viewed_at: datetime | None = None  # v1.4, optional
    focus_sec: int = 0  # v1.5, optional
    watch_sec: int = 0  # v1.5, optional
    snoozed_until: datetime | None = None  # v1.5, optional


class ArchiveView(_Model):
    """Saved "point of view" (v1.1, M3): a named query in the search language."""

    name: str
    query: str
    description: str = ""
    columns: list[str] = []  # dashboard columns (M3.1); empty = default set


class ArchiveStashEntry(_Model):
    item_key: str
    url: str
    pinned: bool = False
    stashed_at: datetime


class ArchiveStash(_Model):
    """A named collection of closed tabs (v1.3, M5)."""

    name: str
    purpose: str = ""
    source: str = ""
    created_at: datetime
    entries: list[ArchiveStashEntry] = []


class ArchiveTab(_Model):
    tab_uid: str
    index: int
    item_key: str
    url: str
    pinned: bool = False


class ArchiveWindow(_Model):
    window_uid: str
    name: str = ""
    purpose: str = ""
    is_open: bool = False
    last_seen_at: datetime
    tabs: list[ArchiveTab] = []


class ArchiveAgent(_Model):
    agent_id: str
    label: str = ""
    browser: str = ""
    machine: str = ""  # v1.2 (M4), optional
    platform: str = ""  # v1.2 (M4), optional
    last_seen_at: datetime
    windows: list[ArchiveWindow] = []


class Archive(_Model):
    format: Literal["infocabulator.archive"] = ARCHIVE_FORMAT
    version: Literal[1] = ARCHIVE_VERSION
    exported_at: datetime
    source: ArchiveSource
    tags: list[ArchiveTag] = []
    items: list[ArchiveItem] = []
    agents: list[ArchiveAgent] = []
    views: list[ArchiveView] = []  # v1.1 (M3), optional
    stashes: list[ArchiveStash] = []  # v1.3 (M5), optional
