"""Search query language shared by the sidebar, dashboard and saved views.

rust async            free-text terms (all must match)
#learn/rust           has tag (or any tag below it); repeatable, all must match
is:queued             status (inbox|queued|watching|done|dropped); repeatable = any of
is:open / is:closed   currently open in some window, or not
kind:video            video|playlist|page; repeatable = any of
p:2  (priority:2)     minimum priority
sort:added            relevance|recent|added|oldest|priority|length
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from .identity import ItemKind
from .models import ItemStatus
from .tags import InvalidTagPath, normalize_tag_path


class Sort(StrEnum):
    RELEVANCE = "relevance"
    RECENT = "recent"
    ADDED = "added"
    OLDEST = "oldest"
    PRIORITY = "priority"
    LENGTH = "length"


@dataclass(frozen=True, slots=True)
class ItemQuery:
    terms: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    statuses: tuple[ItemStatus, ...] = ()
    kinds: tuple[ItemKind, ...] = ()
    is_open: bool | None = None
    min_priority: int | None = None
    sort: Sort | None = None  # None → relevance with terms, recent without

    @property
    def effective_sort(self) -> Sort:
        if self.sort is not None:
            return self.sort
        return Sort.RELEVANCE if self.terms else Sort.RECENT

    def with_sort(self, sort: Sort | None) -> ItemQuery:
        return replace(self, sort=sort) if sort else self


def parse_query(text: str) -> ItemQuery:
    terms: list[str] = []
    tags: list[str] = []
    statuses: list[ItemStatus] = []
    kinds: list[ItemKind] = []
    is_open: bool | None = None
    min_priority: int | None = None
    sort: Sort | None = None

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
            if key == "is" and value in ("open", "closed"):
                is_open = value == "open"
                continue
            if key == "is" and value in ItemStatus._value2member_map_:
                statuses.append(ItemStatus(value))
                continue
            if key == "kind" and value in ItemKind._value2member_map_:
                kinds.append(ItemKind(value))
                continue
            if key in ("p", "priority") and value.isdigit():
                min_priority = min(3, int(value))
                continue
            if key == "sort" and value in Sort._value2member_map_:
                sort = Sort(value)
                continue
        terms.append(token)

    return ItemQuery(
        terms=tuple(terms),
        tags=tuple(dict.fromkeys(tags)),
        statuses=tuple(dict.fromkeys(statuses)),
        kinds=tuple(dict.fromkeys(kinds)),
        is_open=is_open,
        min_priority=min_priority,
        sort=sort,
    )
