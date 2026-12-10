"""Title hygiene: clean browser/site noise and reject placeholder titles."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

_NOTIFICATION_COUNTER = re.compile(r"^\(\d+\+?\)\s+")
_SITE_SUFFIXES = (" - YouTube Music", " - YouTube")
_PLACEHOLDERS = frozenset(
    {"youtube", "youtube music", "new tab", "untitled", "loading", "loading…", "loading..."}
)


def clean_title(raw: str | None) -> str | None:
    """Strip notification counters and known site suffixes; ``None`` if nothing is left."""
    if raw is None:
        return None
    title = _NOTIFICATION_COUNTER.sub("", raw.strip())
    for suffix in _SITE_SUFFIXES:
        if title.endswith(suffix):
            title = title[: -len(suffix)].rstrip()
            break
    return title or None


def is_meaningful_title(title: str | None, url: str) -> bool:
    """False for empty, placeholder, or URL-shaped titles (what restored tabs often report)."""
    if not title:
        return False
    lowered = title.strip().lower()
    if lowered in _PLACEHOLDERS:
        return False
    if lowered.startswith(("http://", "https://", "about:", "moz-extension:")):
        return False
    stripped_url = url.split("://", 1)[-1].lower()
    if lowered in (url.lower(), stripped_url) or stripped_url.startswith(lowered):
        return False
    host = (urlsplit(url).hostname or "").lower()
    if lowered in (host, host.removeprefix("www.")):
        return False
    # "www.youtube.com/watch?v=…" style: no spaces, contains a path separator and a dot.
    return not (" " not in lowered and "/" in lowered and "." in lowered)
