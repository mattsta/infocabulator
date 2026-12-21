"""Search query language shared by the sidebar, dashboard and saved views.

rust async            free-text terms (all must match)
#learn/rust           has tag (or any tag below it); repeatable, all must match
is:queued             status (inbox|queued|watching|done|dropped); repeatable = any of
is:open / is:closed   currently open in some window, or not
kind:video            video|playlist|page; repeatable = any of
site:example.com      host is example.com or a subdomain of it ("www." ignored)
is:stashed            kept in a stash (closed but saved)
added:7d              date within the last 7 days; added:>90d = more than 90 days ago.
                      Dates: added (first tracked), opened (tab opened — browser stamp),
                      viewed (last viewed in Firefox), published. Units d, w, mo, y.
idle:30d              same as viewed:>30d (never viewed counts from when it was added)
mode:exact            only exact (word) matches; mode:meaning — only matches by meaning.
                      Default: exact matches first, then matches by meaning.
on:studio             open on a machine whose name starts with this (spaces → "-"),
                      or a browser whose id starts with it; repeatable = any of
p:2  (priority:2)     minimum priority
sort:added            sort by a field in its natural direction (newest first for dates)
sort:-added / +added  … explicitly descending / ascending
                      fields: relevance title site channel status priority length
                      remaining progress added opened updated seen viewed published
                      aliases: recent (= -seen), oldest (= +added), accessed (= viewed)
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from .identity import ItemKind
from .models import ItemStatus
from .tags import InvalidTagPath, normalize_tag_path


class SortField(StrEnum):
    RELEVANCE = "relevance"
    TITLE = "title"
    SITE = "site"
    CHANNEL = "channel"
    STATUS = "status"
    PRIORITY = "priority"
    LENGTH = "length"
    REMAINING = "remaining"
    PROGRESS = "progress"
    ADDED = "added"
    OPENED = "opened"
    UPDATED = "updated"
    SEEN = "seen"
    ACCESSED = "viewed"  # last viewed in Firefox (lastAccessed)
    PUBLISHED = "published"
    ATTENTION = "attention"  # measured time in front of you
    WATCHED = "watched"  # real playing time


# Natural direction when no sign is given: what you most likely mean.
_DESCENDING_BY_DEFAULT = frozenset(
    {
        SortField.PRIORITY,
        SortField.PROGRESS,
        SortField.ADDED,
        SortField.OPENED,
        SortField.UPDATED,
        SortField.SEEN,
        SortField.ACCESSED,
        SortField.PUBLISHED,
        SortField.ATTENTION,
        SortField.WATCHED,
    }
)


@dataclass(frozen=True, slots=True)
class SortSpec:
    field: SortField
    descending: bool

    @classmethod
    def natural(cls, field: SortField) -> SortSpec:
        return cls(field, field in _DESCENDING_BY_DEFAULT)

    @classmethod
    def parse(cls, token: str | None) -> SortSpec | None:
        """``added`` / ``-added`` / ``+added`` / aliases → spec; anything else → None."""
        if not token:
            return None
        token = token.strip().lower()
        if token in _ALIASES:
            return _ALIASES[token]
        sign, name = (token[0], token[1:]) if token[:1] in "+-" else ("", token)
        if name not in SortField._value2member_map_:
            return None
        field = SortField(name)
        if sign:
            return cls(field, sign == "-")
        return cls.natural(field)

    @property
    def token(self) -> str:
        natural = self.field in _DESCENDING_BY_DEFAULT
        if self.descending == natural:
            return self.field.value
        return ("-" if self.descending else "+") + self.field.value

    def toggled(self) -> SortSpec:
        return SortSpec(self.field, not self.descending)


_ALIASES = {
    "accessed": SortSpec(SortField.ACCESSED, True),
    "+accessed": SortSpec(SortField.ACCESSED, False),
    "-accessed": SortSpec(SortField.ACCESSED, True),
    "recent": SortSpec(SortField.SEEN, True),
    "oldest": SortSpec(SortField.ADDED, False),
    "newest": SortSpec(SortField.ADDED, True),
}

RELEVANCE = SortSpec(SortField.RELEVANCE, False)
RECENT = _ALIASES["recent"]


class DateField(StrEnum):
    ADDED = "added"
    OPENED = "opened"
    VIEWED = "viewed"
    PUBLISHED = "published"


@dataclass(frozen=True, slots=True)
class DateFilter:
    """``field`` within the last ``days`` days, or (``older``) more than ``days`` ago."""

    field: DateField
    days: int
    older: bool = False


class Scope(StrEnum):
    """Which items a query covers. Default: only what is open now (storage/active.py)."""

    ACTIVE = "active"  # open in an open window
    CLOSED = "closed"  # history: no longer open anywhere
    ANY = "any"


@dataclass(frozen=True, slots=True)
class ItemQuery:
    terms: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    statuses: tuple[ItemStatus, ...] = ()
    kinds: tuple[ItemKind, ...] = ()
    sites: tuple[str, ...] = ()
    machines: tuple[str, ...] = ()
    is_stashed: bool | None = None
    dates: tuple[DateFilter, ...] = ()
    mode: str = "both"  # both | exact | meaning
    scope: Scope = Scope.ACTIVE  # open tabs only, unless the query asks for history
    min_priority: int | None = None
    sort: SortSpec | None = None  # None → relevance with terms, recent without

    @property
    def effective_sort(self) -> SortSpec:
        if self.sort is not None and not (
            self.sort.field is SortField.RELEVANCE and not self.terms
        ):
            return self.sort
        return RELEVANCE if self.terms else RECENT

    def with_sort(self, sort: SortSpec | None) -> ItemQuery:
        return replace(self, sort=sort) if sort else self


_SCOPE_WORDS = {
    "open": Scope.ACTIVE,
    "active": Scope.ACTIVE,
    "closed": Scope.CLOSED,
    "history": Scope.CLOSED,
    "any": Scope.ANY,
    "all": Scope.ANY,
}


def parse_query(text: str) -> ItemQuery:
    terms: list[str] = []
    tags: list[str] = []
    statuses: list[ItemStatus] = []
    kinds: list[ItemKind] = []
    sites: list[str] = []
    machines: list[str] = []
    is_stashed: bool | None = None
    dates: list[DateFilter] = []
    mode = "both"
    scope: Scope | None = None
    min_priority: int | None = None
    sort: SortSpec | None = None

    for token in text.split():
        lowered = token.lower()
        key, sep, value = lowered.partition(":")
        if token.startswith("#") and len(token) > 1:
            try:
                tags.append(normalize_tag_path(token[1:]))
                continue
            except InvalidTagPath:
                pass
        elif sep and value:
            if key == "is" and value == "stashed":
                is_stashed = True
                continue
            if key == "is" and value in _SCOPE_WORDS:
                scope = _SCOPE_WORDS[value]
                continue
            if key == "idle" and (days := _parse_days(value)) is not None:
                dates.append(DateFilter(DateField.VIEWED, days, older=True))
                continue
            if key in DateField._value2member_map_:
                older = value.startswith(">")
                if (days := _parse_days(value.lstrip("<>"))) is not None:
                    dates.append(DateFilter(DateField(key), days, older=older))
                    continue
            if key == "is" and value in ItemStatus._value2member_map_:
                statuses.append(ItemStatus(value))
                continue
            if key == "kind" and value in ItemKind._value2member_map_:
                kinds.append(ItemKind(value))
                continue
            if key == "site" and "." in value and "/" not in value:
                sites.append(value.removeprefix("www."))
                continue
            if key == "mode" and value in ("exact", "meaning", "both"):
                mode = value
                continue
            if key == "on":
                machines.append(value)
                continue
            if key in ("p", "priority") and value.isdigit():
                min_priority = min(3, int(value))
                continue
            if key == "sort" and (spec := SortSpec.parse(value)) is not None:
                sort = spec
                continue
        terms.append(token)

    return ItemQuery(
        terms=tuple(terms),
        tags=tuple(dict.fromkeys(tags)),
        statuses=tuple(dict.fromkeys(statuses)),
        kinds=tuple(dict.fromkeys(kinds)),
        sites=tuple(dict.fromkeys(sites)),
        machines=tuple(dict.fromkeys(machines)),
        is_stashed=is_stashed,
        dates=tuple(dates),
        mode=mode,
        # Stashed items are closed by definition: `is:stashed` alone means any scope.
        scope=scope or (Scope.ANY if is_stashed else Scope.ACTIVE),
        min_priority=min_priority,
        sort=sort,
    )


_DAY_UNITS = {"d": 1, "w": 7, "mo": 30, "m": 30, "y": 365}


def _parse_days(value: str) -> int | None:
    """``30d`` / ``2w`` / ``6mo`` / ``1y`` / ``30`` → days."""
    for unit in sorted(_DAY_UNITS, key=len, reverse=True):
        if value.endswith(unit) and value[: -len(unit)].isdigit():
            return int(value[: -len(unit)]) * _DAY_UNITS[unit]
    return int(value) if value.isdigit() else None
