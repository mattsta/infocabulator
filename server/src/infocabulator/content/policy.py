"""Retention levels (ADR-0011): what is kept on disk after in-memory processing."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from ..domain.identity import site_of


class Retention(StrEnum):
    FULL = "full"  # extracted text + everything below
    DIGEST = "digest"  # metadata, headings, key phrases, links, fingerprints (+ vectors)
    VECTORS = "vectors"  # fingerprints and vectors only
    SKIP = "skip"  # nothing

    @property
    def keeps_text(self) -> bool:
        return self is Retention.FULL

    @property
    def keeps_meta(self) -> bool:
        return self in (Retention.FULL, Retention.DIGEST)

    @property
    def keeps_anything(self) -> bool:
        return self is not Retention.SKIP


DEFAULT_RETENTION = Retention.DIGEST


def resolve(url: str, default: Retention, overrides: Mapping[str, Retention]) -> Retention:
    """Most specific site rule wins: ``docs.example.com`` beats ``example.com``."""
    host = site_of(url)
    if host is None:
        return Retention.SKIP
    labels = host.split(".")
    for i in range(len(labels)):
        rule = overrides.get(".".join(labels[i:]))
        if rule is not None:
            return rule
    return default
