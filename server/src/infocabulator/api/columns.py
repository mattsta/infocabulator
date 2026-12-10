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
        Column("added", "Added", SortField.ADDED, numeric=True),
        Column("updated", "Updated", SortField.UPDATED, numeric=True),
        Column("seen", "Last open", SortField.SEEN, numeric=True),
        Column("accessed", "Last viewed", SortField.ACCESSED, numeric=True),
        Column("published", "Published", SortField.PUBLISHED, numeric=True),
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
