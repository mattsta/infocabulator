"""Meaning search and "similar to this" (M7.3/7.8) over stored vectors.

Queries are embedded with the model's *query* prompt and compared with every chunk
vector; an item scores its best-matching chunk (MaxP), so one relevant section of a
long page is enough.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from dataclasses import dataclass

import numpy as np

from ..embedding.runtime import EmbeddingUnavailable
from ..storage import Store
from .embedding import Embedder

log = logging.getLogger(__name__)

MEANING_FLOOR = 0.25  # cosine below this is noise for EmbeddingGemma (unrelated text ≈ 0.1)
MEANING_BAND = 0.08  # keep matches this close to the best one: a question ("how do I cancel a
# task") scores ~0.3 against the right pages, a keyword query ~0.6 — a fixed 0.35 floor
# dropped every answer to a question; a band keeps the few right pages either way
SIMILAR_FLOOR = 0.45
_QUERY_CACHE = 256


@dataclass(frozen=True, slots=True)
class MeaningHit:
    key: str
    score: float
    source: str
    label: str  # section heading of the best chunk ('' when not kept)


class SemanticIndex:
    def __init__(self, store: Store, embedder: Embedder | None) -> None:
        self._store = store
        self._embedder = embedder
        self._queries: OrderedDict[str, np.ndarray] = OrderedDict()
        self.unavailable: str | None = None

    @property
    def enabled(self) -> bool:
        return self._embedder is not None

    def _query_vector(self, text: str) -> np.ndarray | None:
        if self._embedder is None:
            return None
        if text in self._queries:
            self._queries.move_to_end(text)
            return self._queries[text]
        try:
            vector = self._embedder.query(text)
            self.unavailable = None
        except EmbeddingUnavailable as exc:
            self.unavailable = str(exc)
            return None
        if vector is not None:
            self._queries[text] = vector
            if len(self._queries) > _QUERY_CACHE:
                self._queries.popitem(last=False)
        return vector

    def search(
        self, text: str, limit: int = 200, floor: float = MEANING_FLOOR, band: float = MEANING_BAND
    ) -> list[MeaningHit]:
        """Pages by meaning: at least ``floor``, and within ``band`` of the best match."""
        query = self._query_vector(text)
        if query is None:
            return []
        matrix = self._store.vectors.matrix(self._embedder.profile_name, pooled=False)
        if not len(matrix) or matrix.vectors.shape[1] != query.shape[0]:
            return []
        scores = matrix.vectors @ query
        best: dict[str, int] = {}
        order = np.argsort(-scores)
        cut = max(floor, float(scores[order[0]]) - band) if len(order) else floor
        for row in order:
            if scores[row] < cut or len(best) >= limit:
                break
            best.setdefault(matrix.keys[row], int(row))
        return [
            MeaningHit(key, float(scores[row]), matrix.sources[row], matrix.labels[row])
            for key, row in best.items()
        ]

    def similar(
        self, item_key: str, limit: int = 10, floor: float = SIMILAR_FLOOR
    ) -> list[tuple[str, float]]:
        if self._embedder is None:
            return []
        profile = self._embedder.profile_name
        anchor = self._store.vectors.item_vector(item_key, profile)
        matrix = self._store.vectors.matrix(profile, pooled=True)
        if anchor is None or not len(matrix):
            return []
        scores = matrix.vectors @ anchor
        order = [i for i in np.argsort(-scores) if matrix.keys[i] != item_key]
        return [(matrix.keys[i], float(scores[i])) for i in order[:limit] if scores[i] >= floor]
