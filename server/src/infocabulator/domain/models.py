"""Domain entities. Pure data + the rules that govern how they change."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum

from .identity import Identity, ItemKind


class ItemStatus(StrEnum):
    INBOX = "inbox"
    QUEUED = "queued"
    WATCHING = "watching"
    DONE = "done"
    DROPPED = "dropped"


class Resolution(StrEnum):
    PENDING = "pending"  # metadata still wanted; a job exists or will be created
    RESOLVED = "resolved"  # everything we look for is known
    UNAVAILABLE = "unavailable"  # content is gone (deleted / private / 404)
    FAILED = "failed"  # gave up after retries
    SKIPPED = "skipped"  # nothing to resolve (internal pages)


class TitleSource(StrEnum):
    """Where a title came from. Higher rank wins; equal rank refreshes."""

    SESSION = "session"  # Firefox's restored title for an unloaded tab
    PAGE = "page"  # fetched <title> without cookies
    LIVE_TAB = "live_tab"  # title of a loaded tab
    OEMBED = "oembed"  # YouTube's authoritative metadata
    USER = "user"  # typed by a human — never overwritten automatically

    @property
    def rank(self) -> int:
        return _TITLE_RANK[self]


_TITLE_RANK = {
    TitleSource.SESSION: 0,
    TitleSource.PAGE: 1,
    TitleSource.LIVE_TAB: 2,
    TitleSource.OEMBED: 3,
    TitleSource.USER: 4,
}


@dataclass(frozen=True, slots=True)
class Item:
    """A piece of content, independent of where (or whether) it is open."""

    key: str
    kind: ItemKind
    url: str
    added_at: datetime
    updated_at: datetime
    title: str | None = None
    title_source: TitleSource | None = None
    channel: str | None = None
    thumbnail_url: str | None = None
    duration_sec: int | None = None
    progress_sec: int | None = None
    published_at: datetime | None = None
    status: ItemStatus = ItemStatus.INBOX
    priority: int = 0
    notes: str = ""
    resolution: Resolution = Resolution.PENDING
    last_seen_at: datetime | None = None  # last time Infocabulator saw it open
    # Ground truth from the browser (M3.2): earliest tab-open stamp, latest Firefox lastAccessed.
    first_opened_at: datetime | None = None
    last_viewed_at: datetime | None = None
    # M6: measured attention (tab visible in a focused window) and real playing time.
    focus_sec: int = 0
    watch_sec: int = 0
    snoozed_until: datetime | None = None  # resurfacing: "keep, but not now"
    tags: tuple[str, ...] = field(default=(), compare=False)  # loaded on demand

    # -- construction -------------------------------------------------------
    @classmethod
    def discovered(cls, identity: Identity, now: datetime) -> Item:
        resolution = (
            Resolution.SKIPPED if identity.kind is ItemKind.INTERNAL else Resolution.PENDING
        )
        return cls(
            key=identity.key,
            kind=identity.kind,
            url=identity.canonical_url,
            added_at=now,
            updated_at=now,
            resolution=resolution,
            last_seen_at=now,
        )

    # -- queries ------------------------------------------------------------
    @property
    def display_title(self) -> str:
        return self.title or self.url

    @property
    def is_complete(self) -> bool:
        """Do we know everything the resolvers look for?"""
        if self.title is None:
            return False
        # Duration/progress/dates are *not* resolver targets: they only come from
        # pages that are actually loaded (ADR-0008).
        return self.kind is not ItemKind.VIDEO or self.channel is not None

    @property
    def progress_ratio(self) -> float | None:
        if not self.duration_sec or self.progress_sec is None:
            return None
        return min(1.0, self.progress_sec / self.duration_sec)

    @property
    def resume_url(self) -> str:
        """URL that reopens the item where you left off (videos with known progress)."""
        if self.kind is ItemKind.VIDEO and self.progress_sec:
            return f"{self.url}&t={self.progress_sec}s"
        return self.url

    @property
    def remaining_sec(self) -> int | None:
        if self.duration_sec is None:
            return None
        return max(0, self.duration_sec - (self.progress_sec or 0))

    @property
    def needs_resolution(self) -> bool:
        return self.resolution is Resolution.PENDING and not self.is_complete

    # -- transitions (all return a new Item; unchanged input → same object) ---
    def offer_title(self, title: str | None, source: TitleSource, now: datetime) -> Item:
        if not title:
            return self
        if self.title_source is not None and self.title_source.rank > source.rank:
            return self
        if title == self.title and source == self.title_source:
            return self
        return replace(self, title=title, title_source=source, updated_at=now)._settled()

    def apply_metadata(
        self,
        now: datetime,
        *,
        title: str | None = None,
        title_source: TitleSource | None = None,
        channel: str | None = None,
        thumbnail_url: str | None = None,
        duration_sec: int | None = None,
        published_at: datetime | None = None,
    ) -> Item:
        item = self.offer_title(title, title_source, now) if title_source else self
        changes = {
            name: value
            for name, value in (
                ("channel", channel),
                ("thumbnail_url", thumbnail_url),
                ("duration_sec", duration_sec),
                ("published_at", published_at),
            )
            if value is not None and getattr(item, name) != value
        }
        if changes:
            item = replace(item, updated_at=now, **changes)
        return item._settled()

    def observe_times(self, opened: datetime | None, viewed: datetime | None) -> Item:
        """Fold in browser timestamps: earliest open, latest view. Not a content change,
        so ``updated_at`` is left alone."""
        first = _min_optional(self.first_opened_at, opened)
        last = _max_optional(self.last_viewed_at, viewed)
        if first == self.first_opened_at and last == self.last_viewed_at:
            return self
        return replace(self, first_opened_at=first, last_viewed_at=last)

    def add_attention(self, *, focus_sec: int = 0, watch_sec: int = 0) -> Item:
        """Accumulate measured time. Not a content change: ``updated_at`` stays."""
        if focus_sec <= 0 and watch_sec <= 0:
            return self
        return replace(
            self,
            focus_sec=self.focus_sec + max(0, focus_sec),
            watch_sec=self.watch_sec + max(0, watch_sec),
        )

    def snooze(self, until: datetime | None, now: datetime) -> Item:
        if until == self.snoozed_until:
            return self
        return replace(self, snoozed_until=until, updated_at=now)

    def record_playback(self, position_sec: float, now: datetime) -> Item:
        """The player reported a position: that is the resume point (even after rewinding)."""
        position = max(0, int(position_sec))
        if self.duration_sec:
            position = min(position, self.duration_sec)
        if position == self.progress_sec:
            return self
        return replace(self, progress_sec=position, updated_at=now)

    def seed_progress(self, offset_sec: int | None, now: datetime) -> Item:
        """A ``&t=`` link hints where we were — only used when nothing better is known."""
        if offset_sec is None or self.progress_sec is not None:
            return self
        return self.record_playback(offset_sec, now)

    def curate(
        self,
        now: datetime,
        *,
        status: ItemStatus | None = None,
        priority: int | None = None,
        notes: str | None = None,
    ) -> Item:
        """Human organization decisions. Unspecified fields are left alone."""
        if priority is not None and not 0 <= priority <= 3:
            raise ValueError("priority must be 0-3")
        changes = {
            name: value
            for name, value in (("status", status), ("priority", priority), ("notes", notes))
            if value is not None and getattr(self, name) != value
        }
        return replace(self, updated_at=now, **changes) if changes else self

    def rename(self, title: str | None, now: datetime) -> Item:
        """A user-chosen title; an empty title hands control back to automatic sources."""
        title = (title or "").strip()
        if not title:
            if self.title_source is not TitleSource.USER:
                return self
            return replace(self, title=None, title_source=None, updated_at=now)
        return self.offer_title(title, TitleSource.USER, now)

    def mark(self, resolution: Resolution, now: datetime) -> Item:
        if resolution is self.resolution:
            return self
        return replace(self, resolution=resolution, updated_at=now)

    def merged_with(self, other: Item) -> Item:
        """Merge an imported copy of the same item into this one (see interchange docs)."""
        if other.key != self.key:
            raise ValueError("can only merge the same item")
        now = max(self.updated_at, other.updated_at)
        merged = self
        if other.title_source is not None:
            merged = merged.offer_title(other.title, other.title_source, now)
        merged = replace(
            merged,
            channel=merged.channel or other.channel,
            thumbnail_url=merged.thumbnail_url or other.thumbnail_url,
            duration_sec=merged.duration_sec or other.duration_sec,
            published_at=merged.published_at or other.published_at,
            progress_sec=_max_optional(merged.progress_sec, other.progress_sec),
            added_at=min(self.added_at, other.added_at),
            last_seen_at=_max_optional(self.last_seen_at, other.last_seen_at),
            first_opened_at=_min_optional(self.first_opened_at, other.first_opened_at),
            last_viewed_at=_max_optional(self.last_viewed_at, other.last_viewed_at),
            focus_sec=max(self.focus_sec, other.focus_sec),
            watch_sec=max(self.watch_sec, other.watch_sec),
            snoozed_until=_max_optional(self.snoozed_until, other.snoozed_until),
            tags=tuple(sorted(set(self.tags) | set(other.tags))),
        )
        if other.updated_at > self.updated_at:
            merged = replace(
                merged, status=other.status, priority=other.priority, notes=other.notes
            )
        return replace(merged, updated_at=now)._settled()

    def _settled(self) -> Item:
        # FAILED too: e.g. oEmbed refused, but the loaded tab later supplied the data.
        if self.resolution in (Resolution.PENDING, Resolution.FAILED) and self.is_complete:
            return replace(self, resolution=Resolution.RESOLVED)
        return self


def _min_optional[T: (int, datetime)](a: T | None, b: T | None) -> T | None:
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)


def _max_optional[T: (int, datetime)](a: T | None, b: T | None) -> T | None:
    if a is None:
        return b
    if b is None:
        return a
    return max(a, b)


# --- where things are --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Agent:
    """One browser profile running the extension, on some machine (ADR-0006/0007)."""

    agent_id: str
    last_seen_at: datetime
    label: str = ""
    browser: str = ""
    machine: str = ""  # user-chosen machine name, e.g. "Studio Mac"
    platform: str = ""  # e.g. "mac/aarch64"
    remote_addr: str = ""  # where it last connected from
    first_seen_at: datetime | None = None

    @property
    def display_name(self) -> str:
        """ "Studio Mac · Firefox 146" — falls back to a short id."""
        parts = [p for p in (self.machine, self.label, self.browser) if p]
        return " · ".join(parts) if parts else f"browser {self.agent_id[:8]}"

    @property
    def short_name(self) -> str:
        return self.machine or self.label or self.browser or self.agent_id[:8]


@dataclass(frozen=True, slots=True)
class Sighting:
    """An item has been open in this agent's browser between these times."""

    item_key: str
    agent: Agent
    first_seen_at: datetime
    last_seen_at: datetime


@dataclass(frozen=True, slots=True)
class WindowRecord:
    agent_id: str
    window_uid: str
    last_seen_at: datetime
    name: str = ""
    purpose: str = ""
    is_open: bool = True
    focused: bool = False
    incognito: bool = False

    @property
    def label(self) -> str:
        return self.name or f"Window {self.window_uid[:4]}"


@dataclass(frozen=True, slots=True)
class Placement:
    """Item ``item_key`` is tab ``index`` of window ``window_uid`` of agent ``agent_id``."""

    agent_id: str
    tab_uid: str
    window_uid: str
    item_key: str
    index: int
    url: str
    seen_at: datetime
    raw_title: str = ""
    pinned: bool = False
    discarded: bool = False
    active: bool = False
    last_accessed: datetime | None = None
    created_at: datetime | None = None  # tab-open stamp; None when unknown


@dataclass(frozen=True, slots=True)
class PlacementView:
    """A placement joined with its window and machine, for display."""

    placement: Placement
    window_label: str
    window_open: bool
    machine: str = ""

    @property
    def where(self) -> str:
        return f"{self.machine} › {self.window_label}" if self.machine else self.window_label


# --- what a browser reports ----------------------------------------------------


@dataclass(frozen=True, slots=True)
class ObservedTab:
    tab_uid: str
    index: int
    url: str
    title: str = ""
    pinned: bool = False
    discarded: bool = False
    active: bool = False
    last_accessed: datetime | None = None
    created_at: datetime | None = None  # stamped by the extension; None = predates stamping


@dataclass(frozen=True, slots=True)
class ObservedWindow:
    window_uid: str
    tabs: tuple[ObservedTab, ...]
    focused: bool = False
    incognito: bool = False


@dataclass(frozen=True, slots=True)
class SavedView:
    """A named "point of view": a query in the search language plus a display name."""

    name: str
    query: str
    created_at: datetime
    updated_at: datetime
    description: str = ""
    columns: tuple[str, ...] = ()  # dashboard columns; empty = the default set


@dataclass(frozen=True, slots=True)
class StashEntry:
    item_key: str
    index: int
    url: str  # where it was (resume position included for videos)
    stashed_at: datetime
    pinned: bool = False


@dataclass(frozen=True, slots=True)
class Stash:
    """A named collection of closed tabs, restorable as a window in any browser (M5)."""

    id: int
    name: str
    created_at: datetime
    updated_at: datetime
    purpose: str = ""
    source: str = ""  # e.g. "Studio Mac › Rust deep-dive"
    entries: tuple[StashEntry, ...] = ()

    @property
    def size(self) -> int:
        return len(self.entries)
