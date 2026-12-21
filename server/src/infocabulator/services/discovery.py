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
from ..domain.time import Clock, utcnow
from ..storage import Store
from ..storage.discovery import members_hash

TOGETHER_GAP = timedelta(minutes=15)
TOGETHER_MIN = 3
NEAR_DUPLICATE = 0.8  # estimated Jaccard of 5-word shingles
BANDS, ROWS = 16, PERMUTATIONS // 16


@dataclass(frozen=True, slots=True)
class Suggestion:
    kind: str  # together | same-content | linked | topic
    keys: tuple[str, ...]
    why: str
    score: float = 0.0
    name: str = ""  # suggested tag/group name (topics)
    ref: int | None = None  # topic cluster id

    @property
    def id(self) -> str:
        return f"{self.kind}:{members_hash(self.keys)[:16]}"


class Discovery:
    def __init__(self, store: Store, clock: Clock = utcnow) -> None:
        self._store = store
        self._clock = clock

    # -- mechanical ----------------------------------------------------------------------
    def opened_together(self) -> list[Suggestion]:
        """Tabs opened in the same window within minutes of each other."""
        out = []
        for (_agent, _window), opened in self._store.discovery.opened_in_windows().items():
            run: list[tuple] = []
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

    def same_content(self) -> list[Suggestion]:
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

    def linked(self) -> list[Suggestion]:
        """Items in your library that link to each other (connected groups of ≥ 2)."""
        pairs = self._store.discovery.library_links()
        neighbours: dict[str, set[str]] = defaultdict(set)
        for a, b in pairs:
            neighbours[a].add(b)
            neighbours[b].add(a)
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
            if len(component) >= 2:
                out.append(
                    Suggestion(
                        "linked",
                        tuple(sorted(component)),
                        f"{len(component)} items that link to each other",
                    )
                )
        return self._undecided(out)

    def topics(self) -> list[Suggestion]:
        """Topics from the latest meaning run, as "these N look like one topic"."""
        run = self._store.topics.latest()
        if run is None:
            return []
        out = []
        for t in run.topics:
            stability = f" · stable {round(t.stability * 100)}%" if t.stability is not None else ""
            out.append(
                Suggestion(
                    "topic",
                    tuple(k for k, _ in t.members),
                    f"{len(t.members)} items · cohesion {t.cohesion:.2f}{stability}",
                    score=t.stability or 0.0,
                    name=t.title,
                    ref=t.cluster,
                )
            )
        out.sort(key=lambda s: (-len(s.keys), s.name))
        return self._undecided(out)

    def all(self) -> dict[str, list[Suggestion]]:
        return {
            "topic": self.topics(),
            "together": self.opened_together(),
            "same-content": self.same_content(),
            "linked": self.linked(),
        }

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


def _merge_overlapping(groups: list[set[str]]) -> list[set[str]]:
    merged: list[set[str]] = []
    for group in groups:
        for existing in [m for m in merged if m & group]:
            group |= existing
            merged.remove(existing)
        merged.append(group)
    return merged
