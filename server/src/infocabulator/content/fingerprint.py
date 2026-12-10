"""Content fingerprints: exact (hash of normalized text) and near-duplicate (MinHash).

Lets us find the same article behind different URLs without keeping its text.
"""

from __future__ import annotations

import hashlib
import re

import numpy as np

SHINGLE_WORDS = 5
PERMUTATIONS = 64
_PRIME = (1 << 61) - 1
_rng = np.random.default_rng(20261210)  # fixed: signatures must be comparable forever
_A = _rng.integers(1, _PRIME, PERMUTATIONS, dtype=np.uint64)
_B = _rng.integers(0, _PRIME, PERMUTATIONS, dtype=np.uint64)
_WORD = re.compile(r"\w+", re.UNICODE)


def normalize(text: str) -> str:
    return " ".join(_WORD.findall(text.lower()))


def content_hash(text: str) -> str:
    return hashlib.sha256(normalize(text).encode()).hexdigest()


def minhash(text: str) -> bytes:
    """64 × uint64 MinHash signature over 5-word shingles (empty text → empty bytes)."""
    words = normalize(text).split()
    if not words:
        return b""
    shingles = {
        " ".join(words[i : i + SHINGLE_WORDS])
        for i in range(max(1, len(words) - SHINGLE_WORDS + 1))
    }
    hashes = np.fromiter(
        (int.from_bytes(hashlib.blake2b(s.encode(), digest_size=8).digest()) for s in shingles),
        dtype=np.uint64,
        count=len(shingles),
    )
    # (a·x + b) mod p per permutation; uint64 wraparound is fine for a hash family.
    values = (np.outer(_A, hashes) + _B[:, None]) % _PRIME
    return values.min(axis=1).astype(np.uint64).tobytes()


def similarity(a: bytes, b: bytes) -> float:
    """Estimated Jaccard similarity of the two shingle sets (0 when either is empty)."""
    if not a or not b or len(a) != len(b):
        return 0.0
    x = np.frombuffer(a, dtype=np.uint64)
    y = np.frombuffer(b, dtype=np.uint64)
    return float((x == y).mean())
