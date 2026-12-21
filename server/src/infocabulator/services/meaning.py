"""The meaning model (M8.2): one place that turns stored vectors into everything the
Meaning screens show — over **open pages only** (ADR-0013).

Four layers, each explainable from the one below:

1. vectors    — each page's overall vector + one per section (``VectorRepository``)
2. neighbours — similarity between pages, with the two sections that matched
3. topics     — clusters (core + "also fits") from ``TopicService``
4. yours      — tags, compared against 2–3

Python computes all of it (map layout, neighbours, placements, statistics); the browser
only draws. Results are cached per (vectors version, open set, topic run).
"""

from __future__ import annotations

import hashlib
import threading
import warnings
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
from sklearn.decomposition import PCA

from ..domain.identity import site_of
from ..domain.time import Clock, utcnow
from ..storage import Store
from .semantic import SemanticIndex
from .topics import _NUMBA, TopicService

NO_TOPIC = "(no clear topic)"
MODES = ("topic", "tag", "site")
AGE_BINS = (
    (1, "today"),
    (3, "≤ 3 days"),
    (7, "≤ a week"),
    (30, "≤ a month"),
    (float("inf"), "older"),
)


def age_bin(days: float | None) -> str:
    if days is None:
        return "unknown"
    return next(label for limit, label in AGE_BINS if days <= limit)


UNTAGGED = "(untagged)"
FOCUS_SLOTS = 3  # a scatter can only keep 3 colours apart for everyone (dataviz validator)
NEIGHBOURS = 12
QUERY_ANCHORS = 5  # a meaning query sits at the weighted centre of its top matches …
QUERY_SPREAD = 0.10  # … that are within this of the best one (weak matches don't pull it)


@dataclass(frozen=True, slots=True)
class MapPoint:
    key: str
    x: float
    y: float
    title: str
    site: str
    topics: tuple[int, ...]  # core topic first, then "also fits"
    tags: tuple[str, ...]  # top-level tag names
    age_days: float | None  # since first opened (or added)
    sections: int  # section vectors (0 = only the title/overall vector: not read yet)
    groups: dict[str, tuple[str, ...]] = field(default_factory=dict)  # mode → group ids


@dataclass(frozen=True, slots=True)
class Group:
    id: str
    label: str
    count: int


@dataclass(frozen=True, slots=True)
class TopicLabel:
    cluster: int
    name: str
    x: float
    y: float
    size: int


@dataclass(frozen=True, slots=True)
class MeaningMap:
    points: tuple[MapPoint, ...]
    groups: dict[str, tuple[Group, ...]]  # mode (topic|tag|site) → groups, largest first
    labels: tuple[TopicLabel, ...]
    run_id: int | None
    open_pages: int  # all open pages (some may have no vector yet)


@dataclass(frozen=True, slots=True)
class Neighbour:
    key: str
    score: float  # overall similarity
    mine: str  # my section that matched best ('' = the page as a whole)
    theirs: str
    section_score: float


@dataclass(frozen=True, slots=True)
class TopicMembership:
    cluster: int
    name: str
    via: str  # core | also
    section: str
    score: float


@dataclass(frozen=True, slots=True)
class PageDetail:
    key: str
    topics: tuple[TopicMembership, ...]
    neighbours: tuple[Neighbour, ...]
    sections: tuple[str, ...]
    phrases: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class QueryPlacement:
    text: str
    x: float | None
    y: float | None
    hits: tuple[tuple[str, float, str], ...]  # (key, score, matching section), open only


@dataclass(frozen=True, slots=True)
class Coverage:
    open_pages: int
    with_vector: int
    with_sections: int
    waiting: int  # open pages still waiting for a vector


@dataclass(frozen=True, slots=True)
class Outlier:
    key: str
    nearest: str | None
    score: float  # similarity to its nearest open page (low = unlike anything else)


@dataclass(frozen=True, slots=True)
class Bridge:
    key: str
    a: int
    b: int
    score_a: float
    score_b: float


@dataclass(frozen=True, slots=True)
class Crosstab:
    by: str  # tag | site | age
    rows: tuple[tuple[int, str], ...]  # (cluster, name); -1 = no clear topic
    columns: tuple[str, ...]
    counts: dict[tuple[int, str], int]
    peak: int


@dataclass(frozen=True, slots=True)
class Comparison:
    a: str
    b: str
    overall: float
    a_sections: tuple[str, ...]
    b_sections: tuple[str, ...]
    grid: tuple[tuple[float, ...], ...]  # a_sections × b_sections similarity
    shared_phrases: tuple[str, ...]
    only_a: tuple[str, ...]
    only_b: tuple[str, ...]
    shared_topics: tuple[str, ...]
    near_both: tuple[str, ...] = ()  # open pages among both pages' nearest
    near_a: tuple[str, ...] = ()  # … only the first's
    near_b: tuple[str, ...] = ()


@dataclass
class _Vectors:
    """Open pages' vectors, indexed for the computations below."""

    keys: list[str]
    pooled: np.ndarray  # pages × dims
    section_rows: dict[str, list[int]] = field(default_factory=dict)  # key → chunk rows
    chunks: np.ndarray | None = None
    chunk_labels: list[str] = field(default_factory=list)


class MeaningService:
    def __init__(
        self,
        store: Store,
        profile: str | None,
        semantic: SemanticIndex,
        topics: TopicService,
        clock: Clock = utcnow,
    ) -> None:
        self._store = store
        self._profile = profile
        self._semantic = semantic
        self._topics = topics
        self._clock = clock
        self._lock = threading.Lock()
        self._layout_cache: tuple[str, dict[str, tuple[float, float]]] | None = None

    @property
    def enabled(self) -> bool:
        return self._profile is not None

    # -- layer 1: vectors ------------------------------------------------------------------
    def _vectors(self) -> _Vectors:
        if self._profile is None:
            return _Vectors([], np.zeros((0, 1), dtype=np.float32))
        active = self._store.active.keys()
        pooled = self._store.vectors.matrix(self._profile, pooled=True)
        rows = [i for i, k in enumerate(pooled.keys) if k in active]
        found = _Vectors([pooled.keys[i] for i in rows], pooled.vectors[rows])
        chunks = self._store.vectors.matrix(self._profile, pooled=False)
        keep = [
            i for i, k in enumerate(chunks.keys) if k in active and chunks.sources[i] != "title"
        ]
        if keep:
            found.chunks = chunks.vectors[keep]
            found.chunk_labels = [chunks.labels[i] or f"part {chunks.chunks[i] + 1}" for i in keep]
            for j, i in enumerate(keep):
                found.section_rows.setdefault(chunks.keys[i], []).append(j)
        return found

    def coverage(self) -> Coverage:
        vectors = self._vectors()
        open_pages = self._store.active.count()
        return Coverage(
            open_pages=open_pages,
            with_vector=len(vectors.keys),
            with_sections=len(vectors.section_rows),
            waiting=open_pages - len(vectors.keys),
        )

    # -- the map ---------------------------------------------------------------------------
    def map(self) -> MeaningMap:
        vectors = self._vectors()
        coords = self._layout(vectors)
        run = self._store.topics.latest()
        topics_of = self._store.topics.topics_of(run.id) if run else {}
        names = {t.cluster: t.title for t in run.topics} if run else {}
        items = self._store.items.get_many(vectors.keys)
        tags = self._store.tags.tags_for(vectors.keys)
        now = self._clock()
        points = []
        for key in vectors.keys:
            item = items.get(key)
            if item is None:
                continue
            x, y = coords.get(key, (0.5, 0.5))
            clusters = tuple(c for c in topics_of.get(key, []) if c != -1)
            first = item.first_opened_at or item.added_at
            points.append(
                MapPoint(
                    key=key,
                    x=x,
                    y=y,
                    title=item.display_title,
                    site=site_of(item.url) or "(other)",
                    topics=clusters,
                    tags=tuple(dict.fromkeys(t.split("/")[0] for t in tags.get(key, ()))),
                    age_days=_days(now, first),
                    sections=len(vectors.section_rows.get(key, ())),
                    groups={
                        "topic": tuple(names.get(c, f"topic {c}") for c in clusters) or (NO_TOPIC,),
                        "tag": tuple(dict.fromkeys(t.split("/")[0] for t in tags.get(key, ())))
                        or (UNTAGGED,),
                        "site": (site_of(item.url) or "(other)",),
                    },
                )
            )
        return MeaningMap(
            points=tuple(points),
            groups={mode: _groups(p.groups[mode] for p in points) for mode in MODES},
            labels=_topic_labels(points, names),
            run_id=run.id if run else None,
            open_pages=self._store.active.count(),
        )

    def _layout(self, vectors: _Vectors) -> dict[str, tuple[float, float]]:
        """2-D positions in [0, 1]² from the same vectors (UMAP; PCA for small sets)."""
        if not vectors.keys:
            return {}
        signature = hashlib.sha1(
            "\n".join(vectors.keys).encode() + vectors.pooled.tobytes()
        ).hexdigest()
        with self._lock:
            if self._layout_cache and self._layout_cache[0] == signature:
                return self._layout_cache[1]
        xy = _project_2d(vectors.pooled)
        lo, hi = xy.min(axis=0), xy.max(axis=0)
        span = np.where(hi - lo > 0, hi - lo, 1.0)
        xy = 0.04 + 0.92 * (xy - lo) / span
        coords = {k: (float(x), float(y)) for k, (x, y) in zip(vectors.keys, xy, strict=True)}
        with self._lock:
            self._layout_cache = (signature, coords)
        return coords

    # -- layer 2: neighbours -----------------------------------------------------------------
    def page(self, key: str) -> PageDetail | None:
        vectors = self._vectors()
        if key not in vectors.keys:
            return None
        i = vectors.keys.index(key)
        scores = vectors.pooled @ vectors.pooled[i]
        neighbours = []
        for j in np.argsort(-scores):
            if vectors.keys[j] == key:
                continue
            mine, theirs, section_score = _best_sections(vectors, key, vectors.keys[j])
            neighbours.append(
                Neighbour(vectors.keys[j], round(float(scores[j]), 3), mine, theirs, section_score)
            )
            if len(neighbours) >= NEIGHBOURS:
                break
        run = self._store.topics.latest()
        memberships = []
        if run:
            for t in run.topics:
                core = dict(t.members)
                if key in core:
                    memberships.append(TopicMembership(t.cluster, t.title, "core", "", core[key]))
                for k, sim, section in t.also:
                    if k == key:
                        memberships.append(
                            TopicMembership(t.cluster, t.title, "also", section, sim)
                        )
        views = self._store.content.views(key)
        return PageDetail(
            key=key,
            topics=tuple(memberships),
            neighbours=tuple(neighbours),
            sections=tuple(vectors.chunk_labels[r] for r in vectors.section_rows.get(key, [])),
            phrases=tuple(dict.fromkeys(p for v in views for p in v.phrases))[:12],
        )

    def place_query(self, text: str) -> QueryPlacement:
        """Where a meaning search lands among your open pages, and what it matches."""
        text = text.strip()
        if not text or not self._semantic.enabled:
            return QueryPlacement(text, None, None, ())
        active = self._store.active.keys()
        hits = [h for h in self._semantic.search(text, limit=400) if h.key in active]
        coords = self._layout(self._vectors())
        best = hits[0].score if hits else 0.0
        anchors = [
            (h, coords[h.key])
            for h in hits[:QUERY_ANCHORS]
            if h.key in coords and h.score >= best - QUERY_SPREAD
        ]
        x = y = None
        if anchors:
            weights = np.array([h.score for h, _ in anchors])
            xy = np.array([c for _, c in anchors])
            x, y = (float(v) for v in (weights @ xy) / weights.sum())
        return QueryPlacement(
            text, x, y, tuple((h.key, round(h.score, 3), h.label) for h in hits[:60])
        )

    # -- layer 3 diagnostics + operator ---------------------------------------------------
    def diagnostics(self):
        run = self._store.topics.latest()
        return self._topics.diagnostics(run) if run else []

    # -- similarity & difference -----------------------------------------------------------
    def outliers(self, limit: int = 15) -> list[Outlier]:
        """Open pages least like any other open page — easy to lose, worth a look."""
        vectors = self._vectors()
        if len(vectors.keys) < 2:
            return []
        sims = vectors.pooled @ vectors.pooled.T
        np.fill_diagonal(sims, -2.0)
        nearest = sims.argmax(axis=1)
        order = np.argsort(sims.max(axis=1))[:limit]
        return [
            Outlier(vectors.keys[i], vectors.keys[nearest[i]], round(float(sims[i, nearest[i]]), 3))
            for i in order
        ]

    def bridges(self, limit: int = 15, balance: float = 0.92) -> list[Bridge]:
        """Open pages that sit between two topics: their two closest topic centres are both
        near (the weaker at least ``balance`` × the stronger)."""
        run = self._store.topics.latest()
        if run is None or len(run.topics) < 2:
            return []
        centres = self._topics.centres(run)
        clusters = sorted(centres)
        vectors = self._vectors()
        if not vectors.keys or len(clusters) < 2:
            return []
        sims = vectors.pooled @ np.stack([centres[c] for c in clusters]).T
        found = []
        for i, key in enumerate(vectors.keys):
            top = np.argsort(-sims[i])[:2]
            first, second = float(sims[i, top[0]]), float(sims[i, top[1]])
            if first > 0 and second / first >= balance:
                found.append(
                    Bridge(
                        key, clusters[top[0]], clusters[top[1]], round(first, 3), round(second, 3)
                    )
                )
        found.sort(key=lambda b: -b.score_b)
        return found[:limit]

    def crosstab(self, by: str = "tag", columns: int = 10) -> Crosstab:
        """Topics (derived) against your tags, sites or when pages were opened (facts)."""
        meaning_map = self.map()
        run = self._store.topics.latest()
        names = {t.cluster: t.title for t in run.topics} if run else {}
        counts: Counter = Counter()
        totals: Counter = Counter()
        for p in meaning_map.points:
            if by == "tag":
                cols = p.tags or (UNTAGGED,)
            elif by == "age":
                cols = (age_bin(p.age_days),)
            else:
                cols = (p.site,)
            for c in p.topics or (-1,):
                for col in cols:
                    counts[(c, col)] += 1
                    totals[col] += 1
        if by == "age":  # time runs left to right, not by count
            order = [label for _, label in AGE_BINS] + ["unknown"]
            top = [c for c in order if c in totals]
        else:
            top = [c for c, _ in totals.most_common(columns)]
        other = "(other)"
        if len(totals) > columns:
            for (c, col), n in list(counts.items()):
                if col not in top:
                    counts[(c, other)] += n
            top.append(other)
        rows = sorted({c for c, _ in counts}, key=lambda c: (c == -1, names.get(c, "")))
        kept = {(c, col): n for (c, col), n in counts.items() if col in top}
        return Crosstab(
            by=by,
            rows=tuple((c, names.get(c, NO_TOPIC)) for c in rows),
            columns=tuple(top),
            counts=kept,
            peak=max(kept.values(), default=0),
        )

    def compare(self, a: str, b: str) -> Comparison | None:
        """Two pages side by side: overall similarity, section × section, phrases."""
        vectors = self._vectors()
        if a not in vectors.keys or b not in vectors.keys:
            return None
        ia, ib = vectors.keys.index(a), vectors.keys.index(b)
        rows_a = vectors.section_rows.get(a, [])
        rows_b = vectors.section_rows.get(b, [])
        grid: tuple[tuple[float, ...], ...] = ()
        if rows_a and rows_b and vectors.chunks is not None:
            m = vectors.chunks[rows_a[:30]] @ vectors.chunks[rows_b[:30]].T
            grid = tuple(tuple(round(float(v), 3) for v in row) for row in m)
        phrases_a = {p for v in self._store.content.views(a) for p in v.phrases}
        phrases_b = {p for v in self._store.content.views(b) for p in v.phrases}
        run = self._store.topics.latest()
        shared_topics = ()
        if run:
            topics_of = self._store.topics.topics_of(run.id)
            names = {t.cluster: t.title for t in run.topics}
            both = set(topics_of.get(a, [])) & set(topics_of.get(b, [])) - {-1}
            shared_topics = tuple(names[c] for c in sorted(both) if c in names)

        def nearest(i: int) -> list[str]:
            scores = vectors.pooled @ vectors.pooled[i]
            order = [j for j in np.argsort(-scores) if j not in (ia, ib)]
            return [vectors.keys[j] for j in order[:NEIGHBOURS]]

        near_a, near_b = nearest(ia), nearest(ib)
        return Comparison(
            near_both=tuple(k for k in near_a if k in near_b),
            near_a=tuple(k for k in near_a if k not in near_b),
            near_b=tuple(k for k in near_b if k not in near_a),
            a=a,
            b=b,
            overall=round(float(vectors.pooled[ia] @ vectors.pooled[ib]), 3),
            a_sections=tuple(vectors.chunk_labels[r] for r in rows_a[:30]),
            b_sections=tuple(vectors.chunk_labels[r] for r in rows_b[:30]),
            grid=grid,
            shared_phrases=tuple(sorted(phrases_a & phrases_b)),
            only_a=tuple(sorted(phrases_a - phrases_b))[:20],
            only_b=tuple(sorted(phrases_b - phrases_a))[:20],
            shared_topics=shared_topics,
        )


# --- helpers --------------------------------------------------------------------------------


def _project_2d(vectors: np.ndarray, seed: int = 42) -> np.ndarray:
    n = len(vectors)
    if n <= 2:  # nothing to project: place them apart
        return np.array([[0.0, 0.0], [1.0, 1.0]])[:n]
    if n < 20:  # UMAP needs more neighbours than this
        return PCA(n_components=2, random_state=seed).fit_transform(vectors)
    with warnings.catch_warnings(), _NUMBA:
        warnings.simplefilter("ignore")
        from umap import UMAP

        return UMAP(
            n_neighbors=min(15, n - 1),
            n_components=2,
            min_dist=0.15,
            metric="cosine",
            random_state=seed,
            n_jobs=1,
        ).fit_transform(vectors)


def _best_sections(vectors: _Vectors, a: str, b: str) -> tuple[str, str, float]:
    rows_a, rows_b = vectors.section_rows.get(a), vectors.section_rows.get(b)
    if not rows_a or not rows_b or vectors.chunks is None:
        return "", "", 0.0
    m = vectors.chunks[rows_a] @ vectors.chunks[rows_b].T
    i, j = np.unravel_index(int(np.argmax(m)), m.shape)
    return (
        vectors.chunk_labels[rows_a[i]],
        vectors.chunk_labels[rows_b[j]],
        round(float(m[i, j]), 3),
    )


def _groups(memberships) -> tuple[Group, ...]:
    counts: Counter = Counter()
    for groups in memberships:
        for g in set(groups):
            counts[g] += 1
    return tuple(Group(g, g, n) for g, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def _topic_labels(points: list[MapPoint], names: dict[int, str]) -> tuple[TopicLabel, ...]:
    """A text label per topic at the median position of its core members."""
    where: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for p in points:
        if p.topics:
            where[p.topics[0]].append((p.x, p.y))
    out = []
    for c, xy in where.items():
        arr = np.array(xy)
        x, y = np.median(arr, axis=0)
        out.append(TopicLabel(c, names.get(c, f"topic {c}"), float(x), float(y), len(xy)))
    return tuple(sorted(out, key=lambda t: -t.size))


def _days(now: datetime, then: datetime | None) -> float | None:
    return round((now - then).total_seconds() / 86400, 2) if then else None
