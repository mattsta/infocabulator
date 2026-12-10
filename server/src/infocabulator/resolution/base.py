"""Resolver contract. A resolver knows one source and nothing about storage."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from ..domain.models import Item, TitleSource


class Outcome(StrEnum):
    FOUND = "found"
    GONE = "gone"  # the content no longer exists — stop trying
    RETRY = "retry"  # transient failure — try again later
    UNSUPPORTED = "unsupported"  # this source can't help with this item


@dataclass(frozen=True, slots=True)
class Metadata:
    source: TitleSource
    title: str | None = None
    channel: str | None = None
    thumbnail_url: str | None = None
    duration_sec: int | None = None
    published_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ResolveResult:
    outcome: Outcome
    metadata: Metadata | None = None
    detail: str = ""

    @classmethod
    def found(cls, metadata: Metadata) -> ResolveResult:
        return cls(Outcome.FOUND, metadata)

    @classmethod
    def gone(cls, detail: str) -> ResolveResult:
        return cls(Outcome.GONE, detail=detail)

    @classmethod
    def retry(cls, detail: str) -> ResolveResult:
        return cls(Outcome.RETRY, detail=detail)

    @classmethod
    def unsupported(cls, detail: str = "") -> ResolveResult:
        return cls(Outcome.UNSUPPORTED, detail=detail)


class Resolver(Protocol):
    name: str

    def supports(self, item: Item) -> bool: ...

    async def resolve(self, item: Item) -> ResolveResult: ...
