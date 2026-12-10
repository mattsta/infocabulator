"""Generic page title: fetch the document head (no cookies) and read <title> / og:title."""

from __future__ import annotations

from html.parser import HTMLParser
from urllib.parse import urlsplit

import httpx

from ..domain.identity import ItemKind
from ..domain.models import Item, TitleSource
from ..domain.titles import clean_title
from .base import Metadata, ResolveResult
from .throttle import HostThrottle

MAX_BYTES = 512 * 1024


class PageTitleResolver:
    name = "page-title"

    def __init__(
        self, client: httpx.AsyncClient, throttle: HostThrottle, *, enabled: bool = True
    ) -> None:
        self._client = client
        self._throttle = throttle
        self._enabled = enabled

    def supports(self, item: Item) -> bool:
        # Videos are handled by the YouTube resolvers (which also know durations).
        return self._enabled and item.kind in (ItemKind.PAGE, ItemKind.PLAYLIST)

    async def resolve(self, item: Item) -> ResolveResult:
        host = urlsplit(item.url).hostname or ""
        await self._throttle.wait(host)
        try:
            async with self._client.stream("GET", item.url) as response:
                status = response.status_code
                if status in (404, 410):
                    return ResolveResult.gone(f"page: HTTP {status}")
                if status == 429 or status >= 500:
                    return ResolveResult.retry(f"page: HTTP {status}")
                if status >= 400:
                    return ResolveResult.unsupported(f"page: HTTP {status}")
                content_type = response.headers.get("content-type", "")
                if "html" not in content_type:
                    return ResolveResult.unsupported(f"page: not HTML ({content_type})")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) >= MAX_BYTES or b"</head>" in body:
                        break
                encoding = response.encoding or "utf-8"
        except httpx.HTTPError as exc:
            return ResolveResult.retry(f"page: {type(exc).__name__}: {exc}")

        title = clean_title(extract_title(body.decode(encoding, errors="replace")))
        if not title:
            return ResolveResult.unsupported("page: no title found")
        return ResolveResult.found(Metadata(source=TitleSource.PAGE, title=title))


def extract_title(html: str) -> str | None:
    """Prefer <title>; fall back to og:title / twitter:title."""
    parser = _HeadParser()
    try:
        parser.feed(html)
        parser.close()
    except _StopParsing:
        pass
    title = " ".join(parser.title.split()) if parser.title else None
    return title or parser.meta_title


class _StopParsing(Exception):
    pass


class _HeadParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: str | None = None
        self.meta_title: str | None = None
        self._in_title = False
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title" and self.title is None:
            self._in_title = True
        elif tag == "meta" and self.meta_title is None:
            values = dict(attrs)
            prop = (values.get("property") or values.get("name") or "").lower()
            content = values.get("content")
            if prop in ("og:title", "twitter:title") and content:
                self.meta_title = content.strip() or None
        elif tag == "body":
            raise _StopParsing

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title" and self._in_title:
            self._in_title = False
            self.title = "".join(self._parts).strip()
