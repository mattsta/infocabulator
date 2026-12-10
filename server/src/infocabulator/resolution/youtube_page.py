"""Keyless fallback: read title, channel, duration and publish date from the watch page.

The watch page embeds ``ytInitialPlayerResponse``; we only look inside its
``videoDetails`` / ``playerMicroformatRenderer`` blocks so recommendations for
other videos on the page can't leak in. Fragile by nature — the Data API
resolver is preferred when a key is configured.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

import httpx

from ..domain.identity import ItemKind
from ..domain.models import Item, TitleSource
from .base import Metadata, ResolveResult
from .throttle import HostThrottle

MAX_BYTES = 3 * 1024 * 1024
_WINDOW = 6000  # chars searched after an anchor

_LENGTH = re.compile(r'"lengthSeconds":"(\d+)"')
_TITLE = re.compile(r'"title":"((?:[^"\\]|\\.)*)"')
_AUTHOR = re.compile(r'"author":"((?:[^"\\]|\\.)*)"')
_PUBLISHED = re.compile(r'"publishDate":"([^"]+)"')
_UPLOADED = re.compile(r'"uploadDate":"([^"]+)"')


class YouTubeWatchPageResolver:
    name = "youtube-watch-page"

    def __init__(
        self, client: httpx.AsyncClient, throttle: HostThrottle, *, enabled: bool = True
    ) -> None:
        self._client = client
        self._throttle = throttle
        self._enabled = enabled

    def supports(self, item: Item) -> bool:
        return self._enabled and item.kind is ItemKind.VIDEO

    async def resolve(self, item: Item) -> ResolveResult:
        video_id = item.key.removeprefix("yt:")
        await self._throttle.wait("www.youtube.com")
        try:
            async with self._client.stream(
                "GET", "https://www.youtube.com/watch", params={"v": video_id, "hl": "en"}
            ) as response:
                if response.status_code == 429 or response.status_code >= 500:
                    return ResolveResult.retry(f"watch-page: HTTP {response.status_code}")
                if response.status_code != 200:
                    return ResolveResult.unsupported(f"watch-page: HTTP {response.status_code}")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) >= MAX_BYTES or _has_player_data(body, video_id):
                        break
        except httpx.HTTPError as exc:
            return ResolveResult.retry(f"watch-page: {type(exc).__name__}: {exc}")

        metadata = parse_watch_page(body.decode("utf-8", errors="replace"), video_id)
        if metadata is None:
            return ResolveResult.unsupported("watch-page: player data not found (consent page?)")
        return ResolveResult.found(metadata)


def _has_player_data(body: bytearray, video_id: str) -> bool:
    """Stop downloading once videoDetails and the microformat after it are fully in."""
    anchor = body.find(f'"videoDetails":{{"videoId":"{video_id}"'.encode())
    if anchor < 0:
        return False
    micro = body.find(b'"playerMicroformatRenderer"', anchor)
    return micro >= 0 and len(body) >= micro + _WINDOW


def parse_watch_page(html: str, video_id: str) -> Metadata | None:
    anchor = html.find(f'"videoDetails":{{"videoId":"{video_id}"')
    if anchor < 0:
        return None
    details = html[anchor : anchor + _WINDOW]

    micro_at = html.find('"playerMicroformatRenderer"', anchor)
    micro = html[micro_at : micro_at + _WINDOW] if micro_at >= 0 else ""

    length = _LENGTH.search(details)
    published = _PUBLISHED.search(micro) or _UPLOADED.search(micro)
    return Metadata(
        source=TitleSource.PAGE,
        title=_json_string(_TITLE.search(details)),
        channel=_json_string(_AUTHOR.search(details)),
        duration_sec=(int(length[1]) or None) if length else None,
        published_at=_parse_date(published[1]) if published else None,
    )


def _json_string(match: re.Match[str] | None) -> str | None:
    if match is None:
        return None
    try:
        return json.loads(f'"{match[1]}"') or None
    except json.JSONDecodeError:
        return None


def _parse_date(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
