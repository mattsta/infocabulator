"""Embedding vectors (M7.6), with an in-memory matrix per profile for fast similarity.

At our scale (thousands of items, tens of thousands of chunks) an exact NumPy scan
is a few milliseconds; the matrix is rebuilt lazily after writes.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from .active import active_sql
from .database import Database

POOLED = -1
ITEM = "item"


@dataclass(frozen=True, slots=True)
class ChunkVector:
    source: str
    index: int
    vector: np.ndarray
    start: int | None = None
    end: int | None = None
    label: str = ""


@dataclass(frozen=True, slots=True)
class Matrix:
    """Rows of one profile's vectors with what each row belongs to."""

    keys: list[str]
    sources: list[str]
    chunks: list[int]
    labels: list[str]
    vectors: np.ndarray  # (rows, dims) float32, unit rows

    def __len__(self) -> int:
        return len(self.keys)


class VectorRepository:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._version = 0
        self._cache: dict[tuple[str, bool], tuple[int, Matrix]] = {}
        self._lock = threading.Lock()

    def replace(
        self, item_key: str, source: str, profile: str, version: int, chunks: Sequence[ChunkVector]
    ) -> None:
        """Set one source's chunk vectors and recompute the pooled item vector."""
        with self._db.transaction():
            self._db.execute(
                "DELETE FROM vectors WHERE item_key = ? AND source = ? AND profile = ?",
                (item_key, source, profile),
            )
            self._db.executemany(
                "INSERT INTO vectors (item_key, source, chunk, profile, pipeline_version, "
                "span_start, span_end, label, vec) VALUES (?,?,?,?,?,?,?,?,?)",
                [
                    (
                        item_key,
                        source,
                        c.index,
                        profile,
                        version,
                        c.start,
                        c.end,
                        c.label,
                        c.vector.astype(np.float32).tobytes(),
                    )
                    for c in chunks
                ],
            )
            self._repool(item_key, profile, version)
        self._invalidate()

    def _repool(self, item_key: str, profile: str, version: int) -> None:
        rows = self._db.query(
            "SELECT vec FROM vectors WHERE item_key = ? AND profile = ? AND source != ?",
            (item_key, profile, ITEM),
        )
        self._db.execute(
            "DELETE FROM vectors WHERE item_key = ? AND source = ? AND profile = ?",
            (item_key, ITEM, profile),
        )
        if not rows:
            return
        stack = np.stack([np.frombuffer(r[0], dtype=np.float32) for r in rows])
        pooled = stack.mean(axis=0)
        norm = float(np.linalg.norm(pooled))
        if norm == 0:
            return
        self._db.execute(
            "INSERT INTO vectors (item_key, source, chunk, profile, pipeline_version, vec) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                item_key,
                ITEM,
                POOLED,
                profile,
                version,
                (pooled / norm).astype(np.float32).tobytes(),
            ),
        )

    def forget(self, item_key: str, source: str) -> None:
        profiles = [
            r[0]
            for r in self._db.query(
                "SELECT DISTINCT profile FROM vectors WHERE item_key = ?", (item_key,)
            )
        ]
        with self._db.transaction():
            self._db.execute(
                "DELETE FROM vectors WHERE item_key = ? AND source = ?", (item_key, source)
            )
            for profile in profiles:
                self._repool(item_key, profile, 0)
        self._invalidate()

    def missing_items(self, profile: str, limit: int) -> list[str]:
        """Active items without a pooled vector for this profile (history is never embedded)."""
        rows = self._db.query(
            f"SELECT i.key FROM items i WHERE i.kind != 'internal' AND {active_sql()} "
            "AND NOT EXISTS ("
            "SELECT 1 FROM vectors v WHERE v.item_key = i.key AND v.profile = ? AND v.chunk = -1)"
            " ORDER BY i.last_seen_at DESC LIMIT ?",
            (profile, limit),
        )
        return [r[0] for r in rows]

    def item_vector(self, item_key: str, profile: str) -> np.ndarray | None:
        value = self._db.scalar(
            "SELECT vec FROM vectors WHERE item_key = ? AND profile = ? AND chunk = -1",
            (item_key, profile),
        )
        return np.frombuffer(value, dtype=np.float32) if value is not None else None

    def counts(self, profile: str) -> dict[str, int]:
        """Vectors per source, for open items only (ADR-0013)."""
        rows = self._db.query(
            "SELECT v.source, count(*) AS n FROM vectors v WHERE v.profile = ? "
            f"AND {active_sql('v', 'item_key')} GROUP BY v.source",
            (profile,),
        )
        return {r["source"]: r["n"] for r in rows}

    def matrix(self, profile: str, *, pooled: bool) -> Matrix:
        key = (profile, pooled)
        with self._lock:
            cached = self._cache.get(key)
            if cached and cached[0] == self._version:
                return cached[1]
            version = self._version
        where = "chunk = -1" if pooled else "chunk != -1"
        rows = self._db.query(
            "SELECT item_key, source, chunk, label, vec FROM vectors "
            f"WHERE profile = ? AND {where}",
            (profile,),
        )
        vectors = (
            np.stack([np.frombuffer(r["vec"], dtype=np.float32) for r in rows])
            if rows
            else np.zeros((0, 1), dtype=np.float32)
        )
        built = Matrix(
            keys=[r["item_key"] for r in rows],
            sources=[r["source"] for r in rows],
            chunks=[r["chunk"] for r in rows],
            labels=[r["label"] for r in rows],
            vectors=vectors,
        )
        with self._lock:
            self._cache[key] = (version, built)
        return built

    def _invalidate(self) -> None:
        with self._lock:
            self._version += 1
