"""YouTube Data API v3 (optional, needs a free API key): everything incl. duration in one call."""

from __future__ import annotations

from datetime import datetime

import httpx

from ..domain.durations import parse_iso8601_duration
from ..domain.identity import ItemKind
from ..domain.models import Item, TitleSource
from .base import Metadata, ResolveResult
from .throttle import HostThrottle

VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"


class YouTubeDataApiResolver:
    name = "youtube-data-api"

    def __init__(self, client: httpx.AsyncClient, throttle: HostThrottle, api_key: str) -> None:
        self._client = client
        self._throttle = throttle
        self._api_key = api_key

    def supports(self, item: Item) -> bool:
        return item.kind is ItemKind.VIDEO

    async def resolve(self, item: Item) -> ResolveResult:
        video_id = item.key.removeprefix("yt:")
        await self._throttle.wait("www.googleapis.com")
        try:
            response = await self._client.get(
                VIDEOS_URL,
                params={"part": "snippet,contentDetails", "id": video_id, "key": self._api_key},
            )
        except httpx.HTTPError as exc:
            return ResolveResult.retry(f"data-api: {type(exc).__name__}: {exc}")

        if response.status_code == 403 and "quota" in response.text.lower():
            return ResolveResult.retry("data-api: quota exceeded")
        if response.status_code in (400, 401, 403):
            # Bad/restricted key: let the other resolvers do the work instead of failing.
            return ResolveResult.unsupported(f"data-api: HTTP {response.status_code}")
        if response.status_code != 200:
            return ResolveResult.retry(f"data-api: HTTP {response.status_code}")

        entries = response.json().get("items") or []
        if not entries:
            return ResolveResult.gone("data-api: no such video (deleted or private)")
        snippet = entries[0].get("snippet", {})
        details = entries[0].get("contentDetails", {})
        thumbs = snippet.get("thumbnails", {})
        thumb = (thumbs.get("medium") or thumbs.get("high") or thumbs.get("default") or {}).get(
            "url"
        )
        return ResolveResult.found(
            Metadata(
                source=TitleSource.YOUTUBE_API,
                title=snippet.get("title") or None,
                channel=snippet.get("channelTitle") or None,
                thumbnail_url=thumb,
                duration_sec=parse_iso8601_duration(details.get("duration")),
                published_at=_parse_dt(snippet.get("publishedAt")),
            )
        )


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
