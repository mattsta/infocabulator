"""Discovery (M7.7/7.8): structure you didn't create by hand, offered as suggestions.

Mechanical suggestions come from browser facts and content fingerprints only; topic
suggestions come from meaning (services/topics.py). Nothing is applied until you
accept it, and a dismissed suggestion stays dismissed for the same set of items.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from ..content.fingerprint import PERMUTATIONS, similarity
from ..domain.identity import site_of
from ..domain.time import Clock, utcnow
from ..storage import Store
from ..storage.discovery import members_hash

TOGETHER_GAP = timedelta(minutes=15)
TOGETHER_MIN = 3
NEAR_DUPLICATE = 0.8  # estimated Jaccard of 5-word shingles
LINKED_MAX = 12  # a bigger web of links is too broad to be one suggestion
SCOPES = {"open": "Open tabs", "all": "Everything, including closed tabs"}
BANDS, ROWS = 16, PERMUTATIONS // 16


@dataclass(frozen=True, slots=True)
class Suggestion:
    kind: str  # together | same-content | linked | topic
    keys: tuple[str, ...]
    why: str
    score: float = 0.0
    name: str = ""  # suggested tag/group name (topics)
    ref: int | None = None  # topic cluster id
    also: tuple[tuple[str, str], ...] = ()  # topics: (key, matching section) that also fit

    @property
    def also_keys(self) -> frozenset[str]:
        return frozenset(k for k, _ in self.also)

    @property
    def id(self) -> str:
        return f"{self.kind}:{members_hash(self.keys)[:16]}"


@dataclass(frozen=True, slots=True)
class Findings:
    scope: str
    scope_size: int
    groups: dict[str, list[Suggestion]]
    broad_webs: tuple[int, ...]  # sizes of link webs too big to suggest as one group
    topics_outside: int  # topics of the latest run with < 2 members in this scope
    opening_times: tuple[int, int]  # (open tabs with a known opening time, open tabs)


class Discovery:
    def __init__(self, store: Store, clock: Clock = utcnow) -> None:
        self._store = store
        self._clock = clock

    def scope(self, name: str) -> set[str]:
        return self._store.discovery.scope(open_only=name != "all")

    def findings(self, scope_name: str = "open") -> Findings:
        scope_name = scope_name if scope_name in SCOPES else "open"
        scope = self.scope(scope_name)
        linked, webs = self._linked(scope)
        topics, outside = self._topics(scope)
        return Findings(
            scope=scope_name,
            scope_size=len(scope),
            groups={
                "topic": topics,
                "together": self.opened_together(scope),
                "same-content": self.same_content(scope),
                "linked": linked,
            },
            broad_webs=webs,
            topics_outside=outside,
            opening_times=self._store.discovery.opening_times_known(),
        )

    # -- mechanical ----------------------------------------------------------------------
    def opened_together(self, scope: set[str] | None = None) -> list[Suggestion]:
        """Tabs opened in the same window within minutes of each other."""
        out = []
        for (_agent, _window), opened in self._store.discovery.opened_in_windows().items():
            run: list[tuple] = []
            if scope is not None:
                opened = [(stamp, key) for stamp, key in opened if key in scope]
            for stamp, key in [*opened, (None, None)]:
                if run and (stamp is None or stamp - run[-1][0] > TOGETHER_GAP):
                    keys = tuple(dict.fromkeys(k for _, k in run))
                    if len(keys) >= TOGETHER_MIN:
                        minutes = (run[-1][0] - run[0][0]).total_seconds() / 60
                        out.append(
                            Suggestion(
                                "together",
                                keys,
                                f"{len(keys)} tabs opened within {max(1, round(minutes))} min "
                                f"in one window on {run[0][0]:%Y-%m-%d %H:%M}",
                            )
                        )
                    run = []
                if stamp is not None:
                    run.append((stamp, key))
        return self._undecided(out)

    def same_content(self, scope: set[str] | None = None) -> list[Suggestion]:
        """The same article behind different URLs: identical text, or near-identical."""
        groups = [set(g) for g in self._store.discovery.same_hash_groups()]
        signatures = self._store.discovery.minhashes()
        buckets: dict[tuple[int, bytes], list[int]] = defaultdict(list)
        for i, (_, sig) in enumerate(signatures):
            for band in range(BANDS):
                buckets[(band, sig[band * ROWS * 8 : (band + 1) * ROWS * 8])].append(i)
        parent = list(range(len(signatures)))

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for members in buckets.values():
            for j in members[1:]:
                a, b = members[0], j
                if (
                    find(a) != find(b)
                    and similarity(signatures[a][1], signatures[b][1]) >= NEAR_DUPLICATE
                ):
                    parent[find(b)] = find(a)
        clusters: dict[int, set[str]] = defaultdict(set)
        for i, (key, _) in enumerate(signatures):
            clusters[find(i)].add(key)
        groups += [c for c in clusters.values() if len(c) > 1]
        merged = _merge_overlapping(groups)
        if scope is not None:
            merged = [g & scope for g in merged]
            merged = [g for g in merged if len(g) > 1]
        return self._undecided(
            [
                Suggestion(
                    "same-content",
                    tuple(sorted(g)),
                    f"{len(g)} URLs with the same or nearly the same text",
                )
                for g in merged
            ]
        )

    def linked(self, scope: set[str] | None = None) -> list[Suggestion]:
        return self._linked(scope)[0]

    def _linked(self, scope: set[str] | None) -> tuple[list[Suggestion], tuple[int, ...]]:
        """Pages on different sites whose links point at each other (A links to B, B to C …),
        as small connected groups. Links within one site are skipped: they are mostly
        navigation (GitHub's header, X's sidebar), which tied whole sites together.
        A web larger than LINKED_MAX is reported by size, not suggested."""
        pairs = self._store.discovery.library_links()
        neighbours: dict[str, set[str]] = defaultdict(set)
        for a, b in pairs:
            if scope is not None and (a not in scope or b not in scope):
                continue
            if _site_of_key(a) == _site_of_key(b):
                continue
            neighbours[a].add(b)
            neighbours[b].add(a)
        webs: list[int] = []
        seen: set[str] = set()
        out = []
        for start in neighbours:
            if start in seen:
                continue
            stack, component = [start], set()
            while stack:
                node = stack.pop()
                if node in component:
                    continue
                component.add(node)
                stack.extend(neighbours[node] - component)
            seen |= component
            if len(component) > LINKED_MAX:
                webs.append(len(component))
            elif len(component) >= 2:
                out.append(
                    Suggestion(
                        "linked",
                        tuple(sorted(component)),
                        f"{len(component)} pages that link to each other",
                    )
                )
        return self._undecided(out), tuple(sorted(webs, reverse=True))

    def topics(self, scope: set[str] | None = None) -> list[Suggestion]:
        return self._topics(scope)[0]

    def _topics(self, scope: set[str] | None) -> tuple[list[Suggestion], int]:
        """Topics from the latest meaning run, as "these N look like one topic"."""
        run = self._store.topics.latest()
        if run is None:
            return [], 0
        out = []
        outside = 0
        for t in run.topics:
            core = tuple(k for k, _ in t.members if scope is None or k in scope)
            also = tuple((k, sec) for k, _, sec in t.also if scope is None or k in scope)
            if len(core) < 2:
                outside += 1
                continue
            stability = f" · stable {round(t.stability * 100)}%" if t.stability is not None else ""
            if t.cluster in run.params.get("split", ()):
                stability += " · split by you"
            extra = f" + {len(also)} that also fit" if also else ""
            out.append(
                Suggestion(
                    "topic",
                    core + tuple(k for k, _ in also),
                    f"{len(core)} items{extra} · cohesion {t.cohesion:.2f}{stability}",
                    score=t.stability or 0.0,
                    name=t.title,
                    ref=t.cluster,
                    also=also,
                )
            )
        out.sort(key=lambda s: (-len(s.keys), s.name))
        return self._undecided(out), outside

    def all(self, scope_name: str = "open") -> dict[str, list[Suggestion]]:
        return self.findings(scope_name).groups

    # -- decisions -------------------------------------------------------------------------
    def decide(self, suggestion: Suggestion, status: str, label: str = "") -> None:
        self._store.discovery.decide(suggestion.kind, suggestion.keys, status, label, self._clock())

    def find(self, suggestion_id: str, pool: list[Suggestion]) -> Suggestion | None:
        return next((s for s in pool if s.id == suggestion_id), None)

    def _undecided(self, suggestions: list[Suggestion]) -> list[Suggestion]:
        if not suggestions:
            return []
        decided = self._store.discovery.decisions(suggestions[0].kind)
        return [s for s in suggestions if members_hash(s.keys) not in decided]


def _site_of_key(key: str) -> str:
    kind, _, rest = key.partition(":")
    return (site_of(rest) or rest) if kind == "url" else "youtube.com"


def _merge_overlapping(groups: list[set[str]]) -> list[set[str]]:
    merged: list[set[str]] = []
    for group in groups:
        for existing in [m for m in merged if m & group]:
            group |= existing
            merged.remove(existing)
        merged.append(group)
    return merged
