"""Hierarchical tag paths, e.g. ``learn/rust/async``."""

from __future__ import annotations

import re

_SEGMENT_JUNK = re.compile(r"\s+")


class InvalidTagPath(ValueError):
    pass


def normalize_tag_path(raw: str) -> str:
    """Lower-case, trim each segment, collapse inner whitespace to ``-``, drop empty segments."""
    segments = [_SEGMENT_JUNK.sub("-", s.strip().lower()) for s in raw.split("/")]
    segments = [s for s in segments if s]
    if not segments:
        raise InvalidTagPath(f"empty tag path: {raw!r}")
    return "/".join(segments)


def ancestors(path: str) -> list[str]:
    """``a/b/c`` → ``["a", "a/b"]``."""
    parts = path.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]
