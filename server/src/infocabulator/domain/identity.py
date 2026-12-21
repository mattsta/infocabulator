"""Content identity: turn any URL into a stable item key.

The key identifies *what* a tab shows, independent of which tab shows it, so
metadata survives tab churn and duplicates collapse into one item.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


class ItemKind(StrEnum):
    VIDEO = "video"
    PLAYLIST = "playlist"
    PAGE = "page"
    INTERNAL = "internal"


@dataclass(frozen=True, slots=True)
class Identity:
    key: str
    kind: ItemKind
    canonical_url: str


_YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YT_HOSTS = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtube-nocookie.com",
        "www.youtube-nocookie.com",
    }
)
_YT_PATH_PREFIXES = ("shorts", "live", "embed", "v")

# Explicit list: dropping a meaningful param would merge distinct pages (ADR-0003).
_TRACKING_PARAMS = frozenset(
    {
        "fbclid",
        "gclid",
        "dclid",
        "msclkid",
        "yclid",
        "mc_cid",
        "mc_eid",
        "igshid",
        "_hsenc",
        "_hsmi",
        "ref_src",
        "ref_url",
    }
)
_KEPT_FRAGMENT_PREFIXES = ("#!", "#/")  # hash-routed single-page apps


LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
# This server's own dashboard/API pages are internal, like about: pages — never library items.
# Configuration, not state: the composition root sets the configured port once at startup.
_own_ports: frozenset[int] = frozenset({8737})


def set_own_ports(ports: set[int] | frozenset[int]) -> None:
    global _own_ports
    _own_ports = frozenset(ports)


def is_own_server(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return (parts.hostname or "").lower() in LOOPBACK and parts.port in _own_ports
    except ValueError:
        return False


def identify(url: str) -> Identity:
    """Return the content identity for ``url``. Never raises."""
    url = url.strip()
    try:
        parts = urlsplit(url)
    except ValueError:
        return _internal(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return _internal(url)
    if is_own_server(url):
        return _internal(url)

    host = parts.hostname.lower()
    if (video_id := _youtube_video_id(host, parts.path, parts.query)) is not None:
        return Identity(
            key=f"yt:{video_id}",
            kind=ItemKind.VIDEO,
            canonical_url=f"https://www.youtube.com/watch?v={video_id}",
        )
    if host in _YT_HOSTS and parts.path.rstrip("/") == "/playlist":
        list_id = dict(parse_qsl(parts.query)).get("list")
        if list_id:
            return Identity(
                key=f"ytpl:{list_id}",
                kind=ItemKind.PLAYLIST,
                canonical_url=f"https://www.youtube.com/playlist?list={list_id}",
            )

    normalized = _normalize(parts, host)
    return Identity(key=f"url:{normalized}", kind=ItemKind.PAGE, canonical_url=normalized)


def same_page_new_query(old_key: str, new_key: str) -> bool:
    """True when two item keys are the same web page whose address only changed in its
    query or fragment (a map's ?bbox=, a filter) — address churn, not a new page (M9.7).
    Only ordinary pages: for YouTube and playlists the query *is* the identity."""
    if not (old_key.startswith("url:") and new_key.startswith("url:")) or old_key == new_key:
        return False
    try:
        old, new = urlsplit(old_key[4:]), urlsplit(new_key[4:])
    except ValueError:
        return False
    return (old.scheme, old.netloc, old.path) == (new.scheme, new.netloc, new.path)


def site_of(url: str | None) -> str | None:
    """Host without a leading ``www.`` (``None`` for non-http URLs)."""
    if not url:
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    return parts.hostname.lower().removeprefix("www.")


def _internal(url: str) -> Identity:
    return Identity(key=f"internal:{url}", kind=ItemKind.INTERNAL, canonical_url=url)


def _youtube_video_id(host: str, path: str, query: str) -> str | None:
    candidate: str | None = None
    if host == "youtu.be":
        candidate = path.strip("/").split("/")[0]
    elif host in _YT_HOSTS:
        segments = [s for s in path.split("/") if s]
        if segments[:1] == ["watch"]:
            candidate = dict(parse_qsl(query)).get("v")
        elif len(segments) >= 2 and segments[0] in _YT_PATH_PREFIXES:
            candidate = segments[1]
    if candidate and _YT_ID.match(candidate):
        return candidate
    return None


def _normalize(parts, host: str) -> str:
    port = parts.port
    default_port = {"http": 80, "https": 443}[parts.scheme]
    if ":" in host:  # IPv6 literal: brackets are part of the URL syntax
        host = f"[{host}]"
    netloc = host if port in (None, default_port) else f"{host}:{port}"
    query = urlencode(
        sorted(
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
        )
    )
    fragment = parts.fragment if ("#" + parts.fragment).startswith(_KEPT_FRAGMENT_PREFIXES) else ""
    return urlunsplit((parts.scheme, netloc, parts.path or "/", query, fragment))
