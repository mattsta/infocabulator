"""Topics by meaning (M7.8): cluster item vectors, name, explain, measure stability.

Pipeline (the earlier project's swept default, ADR-0012): UMAP (cosine, min_dist 0) to a
few dimensions → HDBSCAN (min_samples 1, eom) → c-TF-IDF names over documents.
Improvements from the audit: stability per cluster (bootstrap Jaccard, noise never
counted as a cluster), and the core is unit-tested on synthetic data.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import warnings
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta

import numpy as np
from sklearn.cluster import HDBSCAN, AgglomerativeClustering, SpectralClustering
from sklearn.decomposition import PCA
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, CountVectorizer
from sklearn.metrics import silhouette_samples, silhouette_score

from ..domain.identity import site_of
from ..domain.time import Clock, utcnow
from ..storage import Store
from ..storage.topics import Topic, TopicRun

log = logging.getLogger(__name__)
_NUMBA = threading.Lock()  # numba's threading layer must not be entered twice at once
STABILITY_RUNS = 5
SUBSAMPLE = 0.8
REFRESH_OVERLAP = 0.8  # recompute when open pages share less than this with the last run
REFRESH_EVERY = timedelta(hours=1)  # at most this often
REFRESH_CHECK_SECONDS = 600
MIN_STABILITY = 0.5  # clusters that don't reappear in most resamples aren't shown as topics
# Web furniture and citation clutter (Wikipedia references, DOIs) that names nothing.
_STOP = list(
    ENGLISH_STOP_WORDS
    | {
        "www",
        "com",
        "https",
        "http",
        "html",
        "youtube",
        "video",
        "wikipedia",
        "edit",
        "bibcode",
        "doi",
        "isbn",
        "issn",
        "jstor",
        "s2cid",
        "pmc",
        "pmid",
        "arxiv",
        "oclc",
        "citeseerx",
        "retrieved",
        "archived",
        "original",
        "pdf",
        "lib",
    }
)
TITLE_WEIGHT = 2.0  # a title is the author saying what the page is about


@dataclass(frozen=True, slots=True)
class TopicDiagnostic:
    cluster: int
    name: str
    bar: float  # best-section similarity a page needs to "also fit"
    near_misses: tuple[tuple[str, float, str], ...]  # closest outside: (key, sim, section)


DETAIL = {"broad": 2.0, "auto": 1.0, "fine": 0.5}  # topic size: × the automatic minimum


@dataclass(frozen=True, slots=True)
class Params:
    dims: int = 10
    min_cluster_size: int = 0  # 0 = automatic from the number of items
    min_samples: int = 1
    reducer: str = "umap"
    detail: str = "auto"  # broad | auto | fine — scales the automatic minimum size

    def resolved_min_size(self, n: int) -> int:
        if self.min_cluster_size:
            return self.min_cluster_size
        auto = max(3, min(15, n // 40))
        return max(3, min(30, round(auto * DETAIL.get(self.detail, 1.0))))


SPLIT_MAX_PARTS = 4
SPLIT_MIN_PART = 2
SPLIT_MIN_SILHOUETTE = 0.0  # a split whose groups overlap more than they separate: not offered
SPLIT_MAX_LOOSE = 1 / 3  # share of a topic's pages a split may leave without a group


def _cuts(vectors: np.ndarray, k: int) -> list[np.ndarray]:
    """Two views of "k groups": average linkage on cosine distance (distances), and spectral
    clustering on the nearest-neighbour graph (who is whose neighbour — robust to "hub"
    pages that are a little close to everything, like near-empty pages)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # spectral warns about disconnected graphs: fine
        return [
            AgglomerativeClustering(n_clusters=k, metric="cosine", linkage="average").fit_predict(
                vectors
            ),
            SpectralClustering(
                n_clusters=k,
                affinity="nearest_neighbors",
                n_neighbors=min(5, len(vectors) - 1),
                assign_labels="cluster_qr",
                random_state=42,
            ).fit_predict(vectors),
        ]


def split_candidates(vectors: np.ndarray) -> list[tuple[np.ndarray, float]]:
    """Ways to split one topic's pages into 2–4 groups of at least ``SPLIT_MIN_PART`` pages.
    A page that fits another group better than its own (negative silhouette) is left without
    a group (-1, "no clear topic"), at most ``SPLIT_MAX_LOOSE`` of them. The score is the
    silhouette of the grouped pages × the share of pages grouped (dropping the hard pages
    would otherwise always look cleaner)."""
    n = len(vectors)
    out: list[tuple[np.ndarray, float]] = []
    seen: set[frozenset[frozenset[int]]] = set()
    for k in range(2, min(SPLIT_MAX_PARTS, n // SPLIT_MIN_PART) + 1):
        for cut in _cuts(vectors, k):
            if len(set(cut.tolist())) < 2:
                continue
            fit = silhouette_samples(vectors, cut, metric="cosine")
            cut = np.where(fit < 0, -1, cut)
            sizes = np.bincount(cut[cut >= 0], minlength=k)
            groups = [g for g in np.argsort(-sizes) if sizes[g] >= SPLIT_MIN_PART]
            labels = np.full(n, -1)
            for new, g in enumerate(groups):
                labels[cut == g] = new
            if len(groups) < 2 or (labels < 0).sum() > n * SPLIT_MAX_LOOSE:
                continue
            # the same groups numbered differently are the same split
            same = frozenset(
                frozenset(np.flatnonzero(labels == g).tolist()) for g in range(len(groups))
            )
            if same in seen:
                continue
            seen.add(same)
            kept = labels >= 0
            separation = float(silhouette_score(vectors[kept], labels[kept], metric="cosine"))
            out.append((labels, separation * kept.mean()))  # leaving pages out isn't free
    return out


@dataclass(frozen=True, slots=True)
class SplitOption:
    """One way to split a topic: named groups of pages, and pages left without a group."""

    groups: tuple[tuple[str, tuple[str, ...]], ...]  # (name, page keys)
    loose: tuple[str, ...]
    score: float  # silhouette of the grouped pages: higher = cleaner


@dataclass(frozen=True, slots=True)
class SplitRecord:
    """A split you chose: the topic's pages, and the groups you kept them in. Pages in none
    of the groups were left without a topic."""

    parent: frozenset[str]
    parts: tuple[frozenset[str], ...]

    def to_json(self) -> dict:
        return {"parent": sorted(self.parent), "parts": [sorted(p) for p in self.parts]}

    @classmethod
    def from_json(cls, raw: dict) -> SplitRecord:
        return cls(frozenset(raw["parent"]), tuple(frozenset(p) for p in raw["parts"]))


def apply_splits(
    labels: np.ndarray, keys: list[str], vectors: np.ndarray, splits: list[SplitRecord]
) -> tuple[np.ndarray, dict[int, int]]:
    """Re-apply the splits you chose to a fresh clustering, so a refresh keeps them.

    A cluster that is "the same topic" as a split's parent (by shared pages) is divided into
    that split's groups: pages you placed stay where you put them, pages you left out stay
    out, and pages that are new to the topic join the group whose centre is closest.
    A part you split again is handled the same way (checked again, up to 3 levels).
    Returns new labels and {child cluster: the cluster it came from}."""
    labels = labels.copy()
    parent_of: dict[int, int] = {}
    next_id = int(labels.max()) + 1 if len(labels) else 0
    pending = [(int(c), 0) for c in sorted(set(labels.tolist()) - {-1})]
    unused = list(splits)
    while pending:
        c, depth = pending.pop(0)
        rows = np.flatnonzero(labels == c)
        members = frozenset(keys[r] for r in rows)
        record = next(
            (
                r
                for r in unused
                if len(members & r.parent) / len(members | r.parent) >= SAME_TOPIC_JACCARD
            ),
            None,
        )
        if record is None or depth >= 3:
            continue
        unused.remove(record)
        placed = [np.array([r for r in rows if keys[r] in part]) for part in record.parts]
        if sum(len(p) > 0 for p in placed) < 2:
            continue  # the groups you chose aren't here any more
        centres = np.stack(
            [vectors[p].mean(axis=0) if len(p) else np.zeros(vectors.shape[1]) for p in placed]
        )
        new_ids = [c] + [None] * (len(placed) - 1)
        root = parent_of.get(c, c)
        parent_of[c] = root
        for i in range(1, len(placed)):
            new_ids[i] = next_id
            parent_of[next_id] = root
            next_id += 1
        for r in rows:
            key = keys[r]
            where = next((i for i, part in enumerate(record.parts) if key in part), None)
            if where is None and key in record.parent:
                labels[r] = -1  # you left it out
                continue
            if where is None:  # new to this topic: the closest group
                where = int(np.argmax(centres @ vectors[r]))
            labels[r] = new_ids[where]
        for cid in new_ids:
            if (labels == cid).any():
                pending.append((cid, depth + 1))
    return labels, parent_of


# --- the pure core (unit-tested) -------------------------------------------------------


def reduce(vectors: np.ndarray, dims: int, reducer: str, seed: int = 42) -> np.ndarray:
    n = len(vectors)
    if n <= dims + 2:
        return vectors
    if reducer == "umap" and n >= 20:
        with warnings.catch_warnings(), _NUMBA:
            warnings.simplefilter("ignore")
            from umap import UMAP

            return UMAP(
                n_neighbors=min(15, n - 1),
                n_components=dims,
                min_dist=0.0,
                metric="cosine",
                random_state=seed,
                n_jobs=1,
            ).fit_transform(vectors)
    return PCA(n_components=min(dims, n - 1), random_state=seed).fit_transform(vectors)


def cluster_labels(vectors: np.ndarray, params: Params, seed: int = 42) -> np.ndarray:
    """Cluster id per row (-1 = no clear topic)."""
    if len(vectors) < 6:
        return np.full(len(vectors), -1)
    reduced = reduce(vectors, params.dims, params.reducer, seed)
    return HDBSCAN(
        min_cluster_size=params.resolved_min_size(len(vectors)),
        min_samples=params.min_samples,
        cluster_selection_method="eom",
        copy=True,
    ).fit_predict(reduced)


def cluster_stability(
    vectors: np.ndarray, labels: np.ndarray, params: Params, runs: int = STABILITY_RUNS
) -> dict[int, float]:
    """Per cluster: mean best-match Jaccard against clusterings of 80% subsamples.

    Noise points are never treated as a cluster (unlike ARI with -1 as a label).
    """
    clusters = {c: set(np.flatnonzero(labels == c)) for c in set(labels.tolist()) - {-1}}
    if not clusters:
        return {}
    rng = np.random.default_rng(7)
    scores: dict[int, list[float]] = {c: [] for c in clusters}
    n = len(vectors)
    for run in range(runs):
        idx = np.sort(rng.choice(n, size=max(6, int(n * SUBSAMPLE)), replace=False))
        sub = cluster_labels(vectors[idx], params, seed=100 + run)
        sub_clusters = [set(idx[sub == c]) for c in set(sub.tolist()) - {-1}]
        for c, members in clusters.items():
            present = members & set(idx)
            if not present:
                continue
            best = max((len(present & s) / len(present | s) for s in sub_clusters), default=0.0)
            scores[c].append(best)
    return {c: float(np.mean(v)) if v else 0.0 for c, v in scores.items()}


KEEP_STABILITY = 0.35  # hysteresis: a topic that already exists survives down to this


def stable_labels(
    vectors: np.ndarray,
    params: Params,
    min_stability: float = MIN_STABILITY,
    existing: Callable[[int, np.ndarray], bool] | None = None,
) -> tuple[np.ndarray, dict[int, float]]:
    """Cluster, then demote clusters below their stability bar to "no clear topic" (-1).

    HDBSCAN with min_samples=1 finds small clumps even in random data; requiring a
    cluster to reappear across resamples removes those (tested on pure noise).
    ``existing(cluster, rows)`` says whether a cluster continues a topic from the previous
    run; those keep their place down to ``KEEP_STABILITY`` instead of ``min_stability``, so
    topics near the edge don't flicker in and out when one page changes.
    """
    labels = cluster_labels(vectors, params)
    stability = cluster_stability(vectors, labels, params)
    kept = {}
    for cluster, score in stability.items():
        bar = min_stability
        if existing is not None and existing(cluster, np.flatnonzero(labels == cluster)):
            bar = min(min_stability, KEEP_STABILITY)
        if score < bar:
            labels[labels == cluster] = -1
        else:
            kept[cluster] = score
    return labels, kept


ALSO_FLOOR_PERCENTILE = 25  # "as close as the topic's typical core member" (its lower quartile)


def overlapping_members(
    centroids: dict[int, np.ndarray],
    core: dict[int, set[str]],
    candidates: list[tuple[str, str, np.ndarray]],
    percentile: float = ALSO_FLOOR_PERCENTILE,
) -> dict[int, list[tuple[str, float, str]]]:
    """Pages that also belong to a topic besides their own (multi-topic membership).

    ``candidates`` are (item key, section label, unit vector) — each page's overall vector
    *and* its section vectors, so a page whose second half is about something else can join
    that topic too. Like is compared with like: every page (core or not) is scored by its
    *best* vector against each topic centre; a non-core page joins topic ``c`` when that
    score reaches the ``percentile`` of the core members' own best scores — "as close as a
    typical member". Returns cluster → [(key, similarity, section)], most similar first.
    """
    if not centroids or not candidates:
        return {}
    clusters = sorted(centroids)
    matrix = np.stack([centroids[c] for c in clusters])  # topics × dims
    sims = np.stack([v for _, _, v in candidates]) @ matrix.T  # candidates × topics
    best: dict[tuple[int, str], tuple[float, str]] = {}
    for row, (key, section, _) in enumerate(candidates):
        for col, c in enumerate(clusters):
            sim = float(sims[row, col])
            if sim > best.get((c, key), (-2.0, ""))[0]:
                best[(c, key)] = (sim, section)
    out: dict[int, list[tuple[str, float, str]]] = {}
    for c in clusters:
        core_scores = [best[(c, k)][0] for k in core[c] if (c, k) in best]
        if not core_scores:
            continue
        floor = float(np.percentile(core_scores, percentile))
        joined = [
            (key, round(sim, 3), section)
            for (cc, key), (sim, section) in best.items()
            if cc == c and key not in core[c] and sim >= floor
        ]
        if joined:
            out[c] = sorted(joined, key=lambda m: -m[1])
    return out


SAME_TOPIC_JACCARD = 0.25  # a new topic is "the same" as an old one sharing this much


def match_topics(
    previous: list[tuple[int, frozenset[str]]], new: list[tuple[int, frozenset[str]]]
) -> dict[int, int]:
    """Carry topic identity across runs: new cluster → previous stable id.

    Greedy on Jaccard of core members, best pairs first, each side used once; pairs under
    ``SAME_TOPIC_JACCARD`` don't match (a new topic gets a new id).
    """
    pairs = []
    for stable_id, old in previous:
        for cluster, members in new:
            union = len(old | members)
            score = len(old & members) / union if union else 0.0
            if score >= SAME_TOPIC_JACCARD:
                pairs.append((score, stable_id, cluster))
    matched: dict[int, int] = {}
    used: set[int] = set()
    for _, stable_id, cluster in sorted(pairs, reverse=True):
        if cluster not in matched and stable_id not in used:
            matched[cluster] = stable_id
            used.add(stable_id)
    return matched


def topic_terms(
    texts: list[str], labels: np.ndarray, top: int = 3, titles: list[str] | None = None
) -> dict[int, list[str]]:
    """c-TF-IDF over documents: share of members containing a term × log(1 + N / df).

    With ``titles``, a member whose *title* contains the term counts ``TITLE_WEIGHT``
    times more (verified on real pages: "parallelism" beat API words like "return").
    """
    topics = sorted(set(labels.tolist()) - {-1})
    if not topics:
        return {}
    vectorizer = CountVectorizer(
        stop_words=_STOP,
        token_pattern=r"(?u)\b[^\W\d_][\w+#-]{2,}\b",
        binary=True,
        ngram_range=(1, 2),
        max_features=20000,
    )
    try:
        present = vectorizer.fit_transform(
            [
                f"{title} {text}"
                for title, text in zip(titles or [""] * len(texts), texts, strict=True)
            ]
        )
    except ValueError:
        return {t: [] for t in topics}
    in_title = vectorizer.transform(titles) if titles else present.multiply(0)
    df = np.asarray(present.sum(axis=0)).ravel()
    idf = np.log(1 + present.shape[0] / np.maximum(df, 1))
    vocab = vectorizer.get_feature_names_out()
    out = {}
    for t in topics:
        rows = np.flatnonzero(labels == t)
        share = np.asarray(present[rows].sum(axis=0)).ravel() / max(len(rows), 1)
        title_share = np.asarray(in_title[rows].sum(axis=0)).ravel() / max(len(rows), 1)
        weights = (share + TITLE_WEIGHT * title_share) * idf
        chosen: list[str] = []
        lengths = np.array([len(v.split()) for v in vocab])
        for j in np.lexsort((-lengths, -weights))[:500]:  # by weight; ties → longer phrase
            if weights[j] <= 0:
                break
            if share[j] * len(rows) < min(2, len(rows)):
                continue  # a name must be shared by at least two members
            term = str(vocab[j])
            if any(term in c or c in term for c in chosen):  # "bin packing" vs "packing"
                continue
            chosen.append(term)
            if len(chosen) == top:
                break
        out[t] = chosen
    return out


# --- the service --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Explanation:
    sites: list[tuple[str, float]]  # top sites with share of members
    channels: list[tuple[str, float]]
    single_site: bool  # ≥ 90% from one site: maybe grouping by place, not topic


class TopicService:
    def __init__(self, store: Store, profile: str | None, clock: Clock = utcnow) -> None:
        self._store = store
        self._profile = profile
        self._clock = clock
        self.running = False
        self.last_error: str | None = None
        self._last_auto: datetime | None = None

    # -- refreshing by itself (M9.5) ---------------------------------------------------------
    def needs_refresh(self) -> str | None:
        """Why topics should be found again now, or None. Only when it's worth it: no run
        yet, the run covered more than open pages, or the open pages drifted from the run's
        (Jaccard below ``REFRESH_OVERLAP``); and at most every ``REFRESH_EVERY``."""
        if self._profile is None or self.running:
            return None
        now = self._clock()
        if self._last_auto is not None and now - self._last_auto < REFRESH_EVERY:
            return None
        pooled = self._store.vectors.matrix(self._profile, pooled=True)
        open_now = self._store.active.keys() & set(pooled.keys)
        if len(open_now) < 6:
            return None
        run = self._store.topics.latest()
        if run is None:
            return "no topics yet"
        if run.params.get("scope", "all") != "open":
            return "the last run covered closed pages too"
        then = self._store.topics.run_keys(run.id)
        overlap = len(open_now & then) / len(open_now | then) if open_now | then else 1.0
        if overlap < REFRESH_OVERLAP:
            return f"open pages changed ({overlap:.0%} overlap with the last run)"
        return None

    def refresh_if_needed(self) -> TopicRun | None:
        reason = self.needs_refresh()
        if reason is None:
            return None
        self._last_auto = self._clock()
        log.info("topics: finding them again — %s", reason)
        return self.compute()

    async def run_forever(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.refresh_if_needed)  # tens of seconds: off-loop
            except Exception:
                log.exception("automatic topic refresh failed")
            await asyncio.sleep(REFRESH_CHECK_SECONDS)

    def compute(
        self, params: Params | None = None, scope: set[str] | None = None, scope_name: str = "open"
    ) -> TopicRun | None:
        """Cluster the items (in ``scope``, if given) that have a vector; persist the run."""
        params = params or self.params()
        if self._profile is None:
            self.last_error = "meaning search is disabled"
            return None
        self.running = True
        try:
            matrix = self._store.vectors.matrix(self._profile, pooled=True)
            if scope is None:
                scope = self._store.active.keys()  # active only unless asked otherwise
            rows_in = [i for i, k in enumerate(matrix.keys) if k in scope]
            keys = [matrix.keys[i] for i in rows_in]
            if len(keys) < 6:
                self.last_error = "need at least 6 items with vectors"
                return None
            vectors = matrix.vectors[rows_in]
            previous = self._store.topics.latest()
            before = (
                [frozenset(k for k, _ in t.members) for t in previous.topics] if previous else []
            )

            def continues(cluster: int, rows: np.ndarray) -> bool:
                members = frozenset(keys[r] for r in rows)
                return any(
                    len(members & old) / len(members | old) >= SAME_TOPIC_JACCARD for old in before
                )

            labels, stability = stable_labels(vectors, params, existing=continues)
            labels, parent_of = apply_splits(labels, keys, vectors, self.splits())
            for child, parent in parent_of.items():
                stability.setdefault(child, stability.get(parent, 0.0))
            texts, titles = self._naming_texts(keys)
            names = topic_terms(texts, labels, titles=titles)
            topics = []
            centroids: dict[int, np.ndarray] = {}
            core: dict[int, set[str]] = {}
            for c in sorted(set(labels.tolist()) - {-1}):
                rows = np.flatnonzero(labels == c)
                centroid = vectors[rows].mean(axis=0)
                centroid /= np.linalg.norm(centroid) or 1.0
                typicality = vectors[rows] @ centroid
                order = np.argsort(-typicality)
                centroids[int(c)] = centroid
                core[int(c)] = {keys[r] for r in rows}
                topics.append(
                    Topic(
                        cluster=int(c),
                        # no shared naming words → the most typical page's title
                        name=" · ".join(names.get(c, []))
                        or self._title_of(keys[rows[order[0]]], f"topic {c + 1}"),
                        label="",
                        cohesion=round(float(typicality.mean()), 3),
                        stability=round(stability.get(c, 0.0), 2),
                        members=tuple(
                            (keys[rows[i]], round(float(typicality[i]), 3)) for i in order
                        ),
                    )
                )
            also = overlapping_members(centroids, core, self._candidates(keys, vectors, set(keys)))
            topics = [replace(t, also=tuple(also.get(t.cluster, ()))) for t in topics]
            topics = self._carry_identity(topics)
            noise = [keys[i] for i in np.flatnonzero(labels == -1)]
            resolved = {
                **asdict(params),
                "min_cluster_size": params.resolved_min_size(len(keys)),
                "min_stability": MIN_STABILITY,
                "scope": scope_name,
                "split": sorted(parent_of),  # clusters that came from a split you asked for
            }
            self._store.topics.save(self._clock(), self._profile, resolved, topics, noise)
            self.last_error = None
            return self._store.topics.latest()
        finally:
            self.running = False

    # --- splitting a topic you find mixed (kept across refreshes) ---------------------

    SPLITS_KEY = "topic_splits"
    MAX_SPLITS = 50

    def splits(self) -> list[SplitRecord]:
        raw = self._store.meta.get(self.SPLITS_KEY)
        try:
            return [SplitRecord.from_json(r) for r in json.loads(raw)] if raw else []
        except (KeyError, TypeError, ValueError):
            return []  # an older format: start again

    def _save_splits(self, splits: list[SplitRecord]) -> None:
        kept = splits[-self.MAX_SPLITS :]
        self._store.meta.set(self.SPLITS_KEY, json.dumps([r.to_json() for r in kept]))

    def split_options(self, cluster: int) -> tuple[Topic | None, list[SplitOption]]:
        """The ways the latest run's topic ``cluster`` can be split, cleanest first; each
        group named by the words its pages share. Deterministic for the same vectors."""
        run = self._store.topics.latest()
        topic = next((t for t in run.topics if t.cluster == cluster), None) if run else None
        if topic is None or self._profile is None:
            return None, []
        matrix = self._store.vectors.matrix(self._profile, pooled=True)
        index = {k: i for i, k in enumerate(matrix.keys)}
        keys = [k for k, _ in topic.members if k in index]
        if len(keys) < 2 * SPLIT_MIN_PART:
            return topic, []
        texts, titles = self._naming_texts(keys)
        options = []
        for labels, score in split_candidates(matrix.vectors[[index[k] for k in keys]]):
            if score < SPLIT_MIN_SILHOUETTE:
                continue
            names = topic_terms(texts, labels, titles=titles)
            groups = tuple(
                (
                    " · ".join(names.get(g, [])),
                    tuple(keys[i] for i in np.flatnonzero(labels == g)),
                )
                for g in range(int(labels.max()) + 1)
            )
            loose = tuple(keys[i] for i in np.flatnonzero(labels == -1))
            options.append(SplitOption(groups, loose, round(score, 3)))
        options.sort(key=lambda o: -o.score)
        return topic, options

    def split(self, cluster: int, parts: list[list[str]]) -> str:
        """Split the latest run's topic ``cluster`` into ``parts`` (pages of the topic in
        none of them are left without a topic), remember it, and find topics again."""
        run = self._store.topics.latest()
        topic = next((t for t in run.topics if t.cluster == cluster), None) if run else None
        if run is None or topic is None:
            return "That topic is gone — find topics again"
        members = frozenset(k for k, _ in topic.members)
        chosen = tuple(frozenset(p) & members for p in parts)
        chosen = tuple(p for p in chosen if p)
        if len(chosen) < 2:
            return "A split needs at least two groups"
        self._save_splits([*self.splits(), SplitRecord(members, chosen)])
        self.compute(None, self._store.topics.run_keys(run.id), run.params.get("scope", "open"))
        return f"Split “{topic.title}” into {len(chosen)} topics"

    def unsplit_all(self) -> int:
        n = len(self.splits())
        self._store.meta.set(self.SPLITS_KEY, "[]")
        return n

    # --- how detailed topics are ----------------------------------------------------

    def params(self) -> Params:
        detail = self._store.meta.get("topic_detail") or "auto"
        return Params(detail=detail if detail in DETAIL else "auto")

    def set_detail(self, detail: str) -> None:
        if detail in DETAIL:
            self._store.meta.set("topic_detail", detail)

    def _carry_identity(self, topics: list[Topic]) -> list[Topic]:
        """Give each topic the stable id (and any custom label) of the previous run's topic
        it shares most pages with; new topics get new ids. Keeps colours and names steady."""
        previous = self._store.topics.latest()
        before = {
            t.stable_id: t for t in (previous.topics if previous else ()) if t.stable_id is not None
        }
        matched = match_topics(
            [(sid, frozenset(k for k, _ in t.members)) for sid, t in before.items()],
            [(t.cluster, frozenset(k for k, _ in t.members)) for t in topics],
        )
        next_id = int(self._store.meta.get("topic_stable_next") or 1)
        out = []
        for t in topics:
            if t.cluster in matched:
                old = before[matched[t.cluster]]
                out.append(replace(t, stable_id=old.stable_id, label=old.label or t.label))
            else:
                out.append(replace(t, stable_id=next_id))
                next_id += 1
        self._store.meta.set("topic_stable_next", str(next_id))
        return out

    def _title_of(self, key: str, fallback: str) -> str:
        item = self._store.items.get(key)
        title = (item.display_title if item else "") or fallback
        return f"like “{title[:60]}”"

    def _candidates(
        self, keys: list[str], pooled: np.ndarray, scope: set[str]
    ) -> list[tuple[str, str, np.ndarray]]:
        """Each in-scope page's overall vector, plus its section vectors (page text,
        transcripts …) labelled with the nearest heading, for multi-topic membership."""
        out = [(k, "", pooled[i]) for i, k in enumerate(keys)]
        chunks = self._store.vectors.matrix(self._profile, pooled=False)
        for i, key in enumerate(chunks.keys):
            if key in scope and chunks.sources[i] != "title":
                out.append((key, chunks.labels[i] or "", chunks.vectors[i]))
        return out

    def centres(self, run: TopicRun) -> dict[int, np.ndarray]:
        """Each topic's centre: the mean of its core members' overall vectors."""
        matrix = self._store.vectors.matrix(self._profile, pooled=True) if self._profile else None
        if matrix is None or not len(matrix):
            return {}
        row = {k: i for i, k in enumerate(matrix.keys)}
        out = {}
        for t in run.topics:
            rows = [row[k] for k, _ in t.members if k in row]
            if rows:
                centre = matrix.vectors[rows].mean(axis=0)
                out[t.cluster] = centre / (np.linalg.norm(centre) or 1.0)
        return out

    def diagnostics(self, run: TopicRun, near: int = 3) -> list[TopicDiagnostic]:
        """Per topic: the "also fits" bar and the closest pages outside it (best section).
        Lets you check a topic: how high its bar is and what is just outside."""
        if self._profile is None:
            return []
        centres = self.centres(run)
        pooled = self._store.vectors.matrix(self._profile, pooled=True)
        scope = {k for t in run.topics for k, _ in t.members} | self._store.active.keys()
        rows = [i for i, k in enumerate(pooled.keys) if k in scope]
        keys = [pooled.keys[i] for i in rows]
        if not rows or not centres:
            return []
        candidates = self._candidates(keys, pooled.vectors[rows], set(keys))
        vectors = np.stack([v for _, _, v in candidates])
        out = []
        for t in run.topics:
            if t.cluster not in centres:
                continue
            sims = vectors @ centres[t.cluster]
            best: dict[str, tuple[float, str]] = {}
            for (key, section, _), sim in zip(candidates, sims, strict=True):
                if sim > best.get(key, (-2.0, ""))[0]:
                    best[key] = (float(sim), section)
            members = {k for k, _ in t.members}
            core_scores = [best[k][0] for k in members if k in best]
            bar = float(np.percentile(core_scores, ALSO_FLOOR_PERCENTILE)) if core_scores else 1.0
            also = {k for k, _, _ in t.also}
            outside = sorted(
                ((sim, k, sec) for k, (sim, sec) in best.items() if k not in members | also),
                reverse=True,
            )[:near]
            out.append(
                TopicDiagnostic(
                    t.cluster,
                    t.title,
                    round(bar, 3),
                    tuple((k, round(sim, 3), sec) for sim, k, sec in outside),
                )
            )
        return out

    def explain(self, topic: Topic, baseline: Counter | None = None) -> Explanation:
        """Where a topic's items come from. ``single_site`` flags a topic that is far more
        one-site than the library as a whole (then it may be grouping by place, not topic)."""
        items = self._store.items.get_many(k for k, _ in topic.members)
        sites = Counter(site_of(i.url) or "(other)" for i in items.values())
        channels = Counter(i.channel for i in items.values() if i.channel)
        n = max(len(items), 1)
        top_sites = [(s, round(c / n, 2)) for s, c in sites.most_common(3)]
        concentrated = bool(top_sites) and top_sites[0][1] >= 0.9
        if concentrated and baseline:
            overall = baseline[top_sites[0][0]] / max(sum(baseline.values()), 1)
            concentrated = overall <= 0.5  # the whole library is mostly this site: no signal
        return Explanation(
            sites=top_sites,
            channels=[(s, round(c / n, 2)) for s, c in channels.most_common(3)],
            single_site=concentrated,
        )

    def site_baseline(self, run: TopicRun) -> Counter:
        keys = [k for t in run.topics for k, _ in t.members]
        return Counter(
            site_of(i.url) or "(other)" for i in self._store.items.get_many(keys).values()
        )

    def _naming_texts(self, keys: list[str]) -> tuple[list[str], list[str]]:
        items = self._store.items.get_many(keys)
        meta = {
            r["item_key"]: " ".join(filter(None, [r["description"], r["headings"], r["phrases"]]))
            for r in self._store.db.query(
                "SELECT item_key, description, headings, phrases FROM content_meta"
            )
        }
        titles = [(items[k].title or "") if k in items else "" for k in keys]
        return [meta.get(k, "") for k in keys], titles
