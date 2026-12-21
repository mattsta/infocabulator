"""Explore: the same items arranged as trees along different hierarchies.

Each *dimension* maps an item to one or more paths (an item with two tags sits
under both). Nodes aggregate unique items below them, so counts never double.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from urllib.parse import urlsplit

from ..domain.identity import ItemKind, site_of
from ..domain.query import ItemQuery
from .search import SearchHit, SearchService

MAX_ITEMS = 5000
UNTAGGED = "(untagged)"
NOT_OPEN = "(not open)"


class Dimension(StrEnum):
    TAG = "tag"
    SITE = "site"
    CHANNEL = "channel"
    ADDED = "added"
    OPENED = "opened"
    VIEWED = "viewed"
    PUBLISHED = "published"
    TOPIC = "topic"
    STATUS = "status"
    WINDOW = "window"


DIMENSION_LABELS = {
    Dimension.TAG: "Tag hierarchy",
    Dimension.TOPIC: "Topic (by meaning — latest run on Discover)",
    Dimension.SITE: "Domain → subdomain → section (YouTube: channel)",
    Dimension.CHANNEL: "Channel",
    Dimension.VIEWED: "Last viewed (browser) — year → month → day",
    Dimension.OPENED: "Tab opened (browser stamp) — year → month → day",
    Dimension.ADDED: "First tracked — year → month → day",
    Dimension.PUBLISHED: "Published — year → month → day",
    Dimension.STATUS: "Status → priority",
    Dimension.WINDOW: "Browser → window",
}


@dataclass
class Node:
    name: str
    path: tuple[str, ...]
    children: dict[str, Node] = field(default_factory=dict)
    hits: list[SearchHit] = field(default_factory=list)  # items placed exactly here
    _keys: set[str] = field(default_factory=set)
    _durations: dict[str, int] = field(default_factory=dict)
    _open: set[str] = field(default_factory=set)

    @property
    def count(self) -> int:
        return len(self._keys)

    @property
    def total_duration(self) -> int:
        return sum(self._durations.values())

    @property
    def open_count(self) -> int:
        return len(self._open)

    @property
    def sorted_children(self) -> list[Node]:
        """Dates newest first (unknown last); everything else biggest first."""
        kids = list(self.children.values())
        if kids and all(_is_date_label(k.name) for k in kids):
            known = sorted((k for k in kids if k.name != UNKNOWN_DATE), key=lambda n: n.name)
            return known[::-1] + [k for k in kids if k.name == UNKNOWN_DATE]
        return sorted(kids, key=lambda n: (-n.count, n.name.lower()))

    def size(self, by: str) -> int:
        return self.total_duration if by == "length" else self.count

    def _add(self, hit: SearchHit) -> None:
        key = hit.item.key
        self._keys.add(key)
        if hit.item.duration_sec:
            self._durations[key] = hit.item.duration_sec
        if hit.is_open:
            self._open.add(key)


@dataclass(frozen=True, slots=True)
class Tree:
    root: Node
    dimension: Dimension
    truncated: bool


class ExploreService:
    def __init__(self, search: SearchService, topics=None) -> None:
        self._search = search
        self._topics = topics  # TopicRepository, for the topic dimension

    def tree(self, query: ItemQuery, dimension: Dimension) -> Tree:
        page = self._search.page(query, MAX_ITEMS)
        root = Node(name="All", path=())
        paths_of = _DIMENSIONS.get(dimension) or self._by_topic()
        for hit in page.hits:
            root._add(hit)
            for path in paths_of(hit):
                node = root
                for name in path:
                    node = node.children.setdefault(name, Node(name, (*node.path, name)))
                    node._add(hit)
                node.hits.append(hit)
        return Tree(root, dimension, truncated=page.total > len(page.hits))

    def _by_topic(self) -> Callable[[SearchHit], Iterable[tuple[str, ...]]]:
        run = self._topics.latest() if self._topics is not None else None
        names = {t.cluster: t.title for t in run.topics} if run else {}
        topics_of = self._topics.topics_of(run.id) if run else {}

        def paths(hit: SearchHit) -> Iterable[tuple[str, ...]]:
            clusters = topics_of.get(hit.item.key)
            if clusters is None:
                return [("(not clustered yet)",)]
            # a page is listed under every topic it belongs to
            return [(names.get(c, "(no clear topic)"),) for c in clusters]

        return paths


# --- dimensions: hit → paths ----------------------------------------------------------


def _by_tag(hit: SearchHit) -> Iterable[tuple[str, ...]]:
    tags = hit.item.tags
    return [tuple(t.split("/")) for t in tags] if tags else [(UNTAGGED,)]


def _by_site(hit: SearchHit) -> Iterable[tuple[str, ...]]:
    item = hit.item
    host = site_of(item.url)
    if host is None:
        return [("(other)",)]
    base = _base_domain(host)
    path: list[str] = [base]
    if item.kind in (ItemKind.VIDEO, ItemKind.PLAYLIST):
        path.append(item.channel or "(unknown channel)")
        return [tuple(path)]
    if host != base:
        path.append(host)
    section = next((s for s in urlsplit(item.url).path.split("/") if s), None)
    if section:
        path.append("/" + section)
    return [tuple(path)]


def _by_channel(hit: SearchHit) -> Iterable[tuple[str, ...]]:
    return [(hit.item.channel,)] if hit.item.channel else [("(no channel)",)]


UNKNOWN_DATE = "(unknown)"


def _by_date(get: Callable[[SearchHit], datetime | None]):
    def paths(hit: SearchHit) -> Iterable[tuple[str, ...]]:
        when = get(hit)
        if when is None:
            return [(UNKNOWN_DATE,)]
        return [(f"{when:%Y}", f"{when:%Y-%m}", f"{when:%Y-%m-%d}")]

    return paths


def _by_status(hit: SearchHit) -> Iterable[tuple[str, ...]]:
    priority = hit.item.priority
    return [(hit.item.status.value, f"p{priority}" if priority else "no priority")]


def _by_window(hit: SearchHit) -> Iterable[tuple[str, ...]]:
    paths = [
        (view.placement.agent_id[:8], view.window_label)
        for view in hit.placements
        if view.window_open
    ]
    return list(dict.fromkeys(paths)) or [(NOT_OPEN,)]


_DIMENSIONS: dict[Dimension, Callable[[SearchHit], Iterable[tuple[str, ...]]]] = {
    Dimension.TAG: _by_tag,
    Dimension.SITE: _by_site,
    Dimension.CHANNEL: _by_channel,
    Dimension.ADDED: _by_date(lambda h: h.item.added_at),
    Dimension.OPENED: _by_date(lambda h: h.item.first_opened_at),
    Dimension.VIEWED: _by_date(lambda h: h.item.last_viewed_at),
    Dimension.PUBLISHED: _by_date(lambda h: h.item.published_at),
    Dimension.STATUS: _by_status,
    Dimension.WINDOW: _by_window,
}

# Two-level public suffixes common enough to matter; not a full public-suffix list.
_TWO_LEVEL_SUFFIXES = frozenset(
    {
        "co.uk",
        "org.uk",
        "ac.uk",
        "gov.uk",
        "com.au",
        "net.au",
        "org.au",
        "co.jp",
        "co.nz",
        "com.br",
        "co.in",
        "github.io",
        "gitlab.io",
        "pages.dev",
        "netlify.app",
        "vercel.app",
    }
)


def _base_domain(host: str) -> str:
    """Registrable-ish domain: ``docs.example.co.uk`` → ``example.co.uk``.

    IP addresses and single-label hosts (``localhost``) are returned whole.
    """
    try:
        ipaddress.ip_address(host.strip("[]"))
        return host
    except ValueError:
        pass
    labels = host.split(".")
    if len(labels) >= 3 and ".".join(labels[-2:]) in _TWO_LEVEL_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:]) if len(labels) >= 2 else host


def _is_date_label(name: str) -> bool:
    return name == UNKNOWN_DATE or (name[:4].isdigit() and len(name) in (4, 7, 10))
