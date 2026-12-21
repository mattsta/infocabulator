"""Command palette (M9.11): everything you can go to or do, ranked for what you typed.

Sections, saved views, tags, open pages (title, words in pages, meaning — the normal search)
and actions. Ranking is simple and predictable: prefix match beats word-start beats
substring; within a kind, the search service's order for pages.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..storage import Store
from .search import SearchService

SECTIONS = [
    ("Library", "/ui"),
    ("Explore", "/ui/explore"),
    ("Discover", "/ui/discover"),
    ("Meaning map", "/ui/meaning"),
    ("Meaning structure", "/ui/meaning/structure"),
    ("Compare pages", "/ui/meaning/compare"),
    ("Meaning model", "/ui/meaning/model"),
    ("Triage", "/ui/triage"),
    ("Plan", "/ui/plan"),
    ("Review", "/ui/review"),
    ("Tags", "/ui/tags"),
    ("Sessions", "/ui/sessions"),
    ("Stash", "/ui/stash"),
    ("Clean-up", "/ui/cleanup"),
    ("Content", "/ui/content"),
    ("Devices", "/ui/devices"),
    ("Activity", "/ui/activity"),
    ("System", "/ui/system"),
]
ACTIONS = [
    ("Find topics in open tabs", "/ui/discover/topics", "Discover"),
    ("Back up now", "/ui/backup", "System"),
    ("Re-arrange the meaning map", "/ui/meaning/rearrange", "Meaning"),
    ("Close all duplicate tabs", "/ui/duplicates/close", "Clean-up"),
]


@dataclass(frozen=True, slots=True)
class Entry:
    kind: str  # section | view | tag | page | action
    label: str
    sub: str = ""
    href: str = ""  # go there
    post: str = ""  # run it (POST)
    key: str = ""  # an item: focus its tab (or open it)


def _score(label: str, query: str) -> int | None:
    text, q = label.lower(), query.lower().strip()
    if not q:
        return 3
    if text.startswith(q):
        return 0
    if any(w.startswith(q) for w in text.replace("/", " ").replace("-", " ").split()):
        return 1
    if q in text:
        return 2
    return None


class Palette:
    def __init__(self, store: Store, search: SearchService) -> None:
        self._store = store
        self._search = search

    def find(self, query: str, limit: int = 12) -> list[Entry]:
        ranked: list[tuple[int, int, Entry]] = []

        def add(order: int, label: str, entry: Entry) -> None:
            if (score := _score(label, query)) is not None:
                ranked.append((score, order, entry))

        for label, href in SECTIONS:
            add(0, label, Entry("section", label, "go to", href=href))
        for label, post, where in ACTIONS:
            add(1, label, Entry("action", label, where, post=post))
        for view in self._store.views.all():
            add(2, view.name, Entry("view", view.name, view.query, href=f"/ui?q={view.query}"))
        for tag in self._store.tags.all():
            add(3, tag.path, Entry("tag", f"#{tag.path}", "tag", href=f"/ui?q=%23{tag.path}"))
        found = sorted(ranked, key=lambda r: (r[0], r[1]))[:limit]
        entries = [e for _, _, e in found]
        if len(query.strip()) >= 2:  # open pages, from the normal search (titles, text, meaning)
            for hit in self._search.search(query, max(3, limit - len(entries))):
                entries.append(
                    Entry(
                        "page",
                        hit.item.display_title,
                        hit.item.channel or "",
                        key=hit.item.key,
                        href=hit.item.resume_url,
                    )
                )
        return entries[: limit + 6]
