"""Library table columns: what can be shown, how each one sorts, and the defaults."""

from __future__ import annotations

from dataclasses import dataclass

from ..domain.query import SortField


@dataclass(frozen=True, slots=True)
class Column:
    key: str
    label: str
    sort: SortField | None = None
    numeric: bool = False
    help: str = ""  # header tooltip: what the value means and where it comes from


COLUMNS: dict[str, Column] = {
    c.key: c
    for c in (
        Column("thumb", ""),
        Column("title", "Title", SortField.TITLE),
        Column("channel", "Channel / site", SortField.CHANNEL),
        Column("site", "Site", SortField.SITE),
        Column("status", "Status", SortField.STATUS),
        Column("priority", "Prio", SortField.PRIORITY, numeric=True),
        Column("tags", "Tags"),
        Column("length", "Length", SortField.LENGTH, numeric=True),
        Column("progress", "Watched", SortField.PROGRESS, numeric=True),
        Column("remaining", "Left", SortField.REMAINING, numeric=True),
        Column(
            "added",
            "Tracked",
            SortField.ADDED,
            numeric=True,
            help="When Infocabulator first saw it (not when you opened the tab)",
        ),
        Column(
            "opened",
            "Opened",
            SortField.OPENED,
            numeric=True,
            help="When the tab was opened — stamped by the extension; blank for tabs "
            "that already existed before stamping began",
        ),
        Column(
            "accessed",
            "Last viewed",
            SortField.ACCESSED,
            numeric=True,
            help="Last time Firefox showed it (browser lastAccessed); kept after closing",
        ),
        Column(
            "updated",
            "Updated",
            SortField.UPDATED,
            numeric=True,
            help="Last change to its title, metadata or your organization",
        ),
        Column(
            "seen",
            "Last open",
            SortField.SEEN,
            numeric=True,
            help="Last time it was open in any window",
        ),
        Column(
            "published",
            "Published",
            SortField.PUBLISHED,
            numeric=True,
            help="Publish date reported by the page (YouTube)",
        ),
        Column(
            "attention",
            "Attention",
            SortField.ATTENTION,
            numeric=True,
            help="Approximate time it was the visible tab in a focused window "
            "(stretches over 10 min count as 10 unless a video was playing)",
        ),
        Column(
            "watched",
            "Played",
            SortField.WATCHED,
            numeric=True,
            help="Real time spent playing it (from the video player)",
        ),
        Column("where", "Where"),
    )
}

DEFAULT_COLUMNS: tuple[str, ...] = (
    "thumb",
    "title",
    "channel",
    "status",
    "length",
    "added",
    "accessed",
    "where",
)
META_KEY = "ui.columns"


def parse_columns(raw: str | list[str] | tuple[str, ...] | None) -> tuple[str, ...]:
    """Comma string or list → known column keys in canonical order (title always shown)."""
    if not raw:
        return ()
    values = raw.split(",") if isinstance(raw, str) else [v for r in raw for v in r.split(",")]
    wanted = {v.strip() for v in values}
    return tuple(key for key in COLUMNS if key in wanted or key == "title")
