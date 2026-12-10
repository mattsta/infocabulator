"""YouTube oEmbed: title, channel and thumbnail without an API key or loading the tab."""

from __future__ import annotations

import httpx

from ..domain.identity import ItemKind
from ..domain.models import Item, TitleSource
from .base import Metadata, ResolveResult
from .throttle import HostThrottle

OEMBED_URL = "https://www.youtube.com/oembed"


class YouTubeOEmbedResolver:
    name = "youtube-oembed"

    def __init__(self, client: httpx.AsyncClient, throttle: HostThrottle) -> None:
        self._client = client
        self._throttle = throttle

    def supports(self, item: Item) -> bool:
        return item.kind in (ItemKind.VIDEO, ItemKind.PLAYLIST)

    async def resolve(self, item: Item) -> ResolveResult:
        await self._throttle.wait("www.youtube.com")
        try:
            response = await self._client.get(
                OEMBED_URL, params={"url": item.url, "format": "json"}
            )
        except httpx.HTTPError as exc:
            return ResolveResult.retry(f"oembed: {type(exc).__name__}: {exc}")

        status = response.status_code
        if status == 200:
            try:
                data = response.json()
            except ValueError:
                return ResolveResult.retry("oembed: invalid JSON")
            return ResolveResult.found(
                Metadata(
                    source=TitleSource.OEMBED,
                    title=(data.get("title") or None),
                    channel=(data.get("author_name") or None),
                    thumbnail_url=(data.get("thumbnail_url") or None),
                )
            )
        if status in (400, 404):
            return ResolveResult.gone(f"oembed: HTTP {status} (deleted, private or invalid)")
        if status in (401, 403):
            # Embedding disabled: the video exists, oEmbed just won't describe it.
            return ResolveResult.unsupported(f"oembed: HTTP {status} (embedding disabled)")
        return ResolveResult.retry(f"oembed: HTTP {status}")
