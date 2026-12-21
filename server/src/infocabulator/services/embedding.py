"""Turning content into vectors (M7.6): chunk → embed → store; plus query vectors.

The ``Embedder`` protocol lets tests use a deterministic fake; production uses
``LlamaEmbedder`` over the local llama-server.
"""

from __future__ import annotations

import asyncio
import bisect
import logging
from collections.abc import Sequence
from typing import Protocol

import numpy as np

from ..embedding.chunking import split
from ..embedding.profiles import EmbeddingProfile
from ..embedding.runtime import EmbeddingUnavailable, LlamaServer
from ..storage import Store
from ..storage.vectors import ChunkVector

log = logging.getLogger(__name__)

PIPELINE_VERSION = 1
MAX_CHUNKS = 64  # per document; the rest of a very long page isn't embedded
BACKFILL_BATCH = 32


class Embedder(Protocol):
    profile_name: str

    def document(
        self, source: str, title: str | None, head: str, text: str, headings: Sequence[str] = ()
    ) -> list[ChunkVector]: ...

    def query(self, text: str) -> np.ndarray | None: ...


class LlamaEmbedder:
    """Embeds through a profile's llama-server with the model's own prompts."""

    def __init__(self, server: LlamaServer) -> None:
        self.server = server
        self.profile: EmbeddingProfile = server.profile
        self.profile_name = server.profile.name

    def document(
        self, source: str, title: str | None, head: str, text: str, headings: Sequence[str] = ()
    ) -> list[ChunkVector]:
        """Chunk 0 is the head (title + description); body chunks follow, in order."""
        prompt = self.profile.prompt("document", title)
        budget = self.profile.chunk_budget
        pieces: list[tuple[int | None, int | None, str, str]] = []
        if head.strip():
            pieces.append((None, None, head.strip(), ""))
        if text.strip():
            spans = split(text, self.server.count_tokens, budget)[: MAX_CHUNKS - len(pieces)]
            marks = _heading_marks(text, headings)
            for span in spans:
                pieces.append(
                    (
                        span.start,
                        span.end,
                        text[span.start : span.end],
                        _label_at(marks, span.start),
                    )
                )
        if not pieces:
            return []
        vectors = self.server.embed([prompt + body for _, _, body, _ in pieces])
        return [
            ChunkVector(source, n, vector, start, end, label)
            for n, ((start, end, _, label), vector) in enumerate(zip(pieces, vectors, strict=True))
            if vector is not None
        ]

    def query(self, text: str) -> np.ndarray | None:
        (vector,) = self.server.embed([self.profile.prompt("query") + text])
        return vector

    def clustering(self, texts: list[str]) -> list[np.ndarray | None]:
        prompt = self.profile.prompt("clustering")
        return self.server.embed([prompt + t for t in texts])


def _heading_marks(text: str, headings: Sequence[str]) -> list[tuple[int, str]]:
    marks = []
    cursor = 0
    for heading in headings:
        at = text.find(heading, cursor)
        if at >= 0:
            marks.append((at, heading))
            cursor = at + len(heading)
    return marks


def _label_at(marks: list[tuple[int, str]], position: int) -> str:
    i = bisect.bisect_right([m[0] for m in marks], position) - 1
    return marks[i][1] if i >= 0 else ""


class Backfill:
    """Gives every item a vector: title-only items get a `title` vector until captured."""

    def __init__(self, store: Store, embedder: Embedder | None) -> None:
        self._store = store
        self._embedder = embedder
        self.done = 0
        self.unavailable: str | None = None
        self._catching_up = 0  # items embedded since the backlog was last empty

    def run_once(self) -> int:
        if self._embedder is None:
            return 0
        profile = self._embedder.profile_name
        keys = self._store.vectors.missing_items(profile, BACKFILL_BATCH)
        items = self._store.items.get_many(keys)
        done = 0
        for key in keys:
            item = items.get(key)
            if item is None:
                continue
            head = item.title or item.url
            chunks = self._embedder.document("title", item.title, head, "")
            if chunks:
                self._store.vectors.replace(key, "title", profile, PIPELINE_VERSION, chunks)
                done += 1
        self.done += done
        return done

    async def run_forever(self) -> None:
        while True:
            try:
                done = await asyncio.to_thread(self.run_once)
                self.unavailable = None
            except EmbeddingUnavailable as exc:
                self.unavailable = str(exc)
                done = 0
            except Exception:
                log.exception("embedding backfill failed")
                done = 0
            if done:
                self._catching_up += done
            elif self._catching_up:
                log.info("embedding: caught up — %d items got vectors", self._catching_up)
                self._catching_up = 0
            await asyncio.sleep(0.5 if done else 30)


def verify(store: Store, embedder: LlamaEmbedder, sample: int = 25) -> dict[str, object]:
    """Self-checks we can run without the multi-GB reference stack:

    - every stored vector is finite and unit length;
    - every pooled item vector equals the mean of its chunk vectors (recomputed);
    - re-embedding a sample of stored title heads reproduces the stored vectors.

    (Reference agreement with sentence-transformers for these exact GGUF files was
    audited in the earlier project: 0 mismatches across 43,056 vectors.)
    """
    profile = embedder.profile_name
    chunks = store.vectors.matrix(profile, pooled=False)
    pooled = store.vectors.matrix(profile, pooled=True)
    norms = np.linalg.norm(chunks.vectors, axis=1) if len(chunks) else np.array([])
    bad_vectors = int(np.sum(~np.isfinite(norms) | (np.abs(norms - 1) > 1e-3)))
    by_item: dict[str, list[int]] = {}
    for row, key in enumerate(chunks.keys):
        by_item.setdefault(key, []).append(row)
    pool_mismatch = 0
    for row, key in enumerate(pooled.keys):
        rows = by_item.get(key, [])
        if not rows:
            pool_mismatch += 1
            continue
        mean = chunks.vectors[rows].mean(axis=0)
        mean /= np.linalg.norm(mean)
        if float(mean @ pooled.vectors[row]) < 0.9999:
            pool_mismatch += 1
    title_rows = [r for r, s in enumerate(chunks.sources) if s == "title"][:sample]
    items = store.items.get_many(chunks.keys[r] for r in title_rows)
    replay_mismatch = 0
    for r in title_rows:
        item = items.get(chunks.keys[r])
        if item is None:
            continue
        again = embedder.document("title", item.title, item.title or item.url, "")
        if not again or float(again[0].vector @ chunks.vectors[r]) < 0.999:
            replay_mismatch += 1
    return {
        "profile": profile,
        "chunk_vectors": len(chunks),
        "items_with_vectors": len(pooled),
        "invalid_vectors": bad_vectors,
        "pooled_mismatches": pool_mismatch,
        "replayed": len(title_rows),
        "replay_mismatches": replay_mismatch,
    }
