"""Ingestion (M7, ADR-0010/0011): captured page → extract → retain.

Everything before "retain" happens in memory. The queue is bounded by bytes;
when it overflows, the *oldest* capture is dropped — the page re-captures the
next time it loads. Extraction (lxml, CPU-bound) runs in a worker thread so the
WebSocket loop stays responsive.
"""

from __future__ import annotations

import asyncio
import base64
import gzip
import logging
import zlib
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from ..content.extract import Extracted, extract_html, extract_text
from ..content.fingerprint import content_hash
from ..content.policy import Retention, resolve
from ..domain.identity import identify
from ..domain.models import Item, TitleSource
from ..domain.time import Clock, utcnow
from ..storage import Store

log = logging.getLogger(__name__)

MAX_QUEUE_BYTES = 64 * 1024 * 1024
MAX_HTML_BYTES = 16 * 1024 * 1024  # decompressed; guards against huge or hostile payloads


class Source(StrEnum):
    PAGE = "page"
    YOUTUBE = "youtube"
    PDF = "pdf"


@dataclass(frozen=True, slots=True)
class Capture:
    url: str
    source: Source
    html: str | None = None  # rendered page (source=page)
    text: str | None = None  # already-text content (youtube description, pdf text)
    title: str | None = None
    language: str | None = None

    @property
    def size(self) -> int:
        return len(self.html or "") + len(self.text or "")


class IngestError(ValueError):
    pass


def decode_html(gzipped_b64: str) -> str:
    """Base64 → gunzip, refusing anything that inflates past MAX_HTML_BYTES."""
    try:
        raw = base64.b64decode(gzipped_b64, validate=True)
    except ValueError as exc:
        raise IngestError("capture is not valid base64") from exc
    inflater = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
    try:
        html = inflater.decompress(raw, MAX_HTML_BYTES + 1)
    except zlib.error as exc:
        raise IngestError("capture is not valid gzip") from exc
    if len(html) > MAX_HTML_BYTES or inflater.unconsumed_tail:
        raise IngestError("capture too large")
    return html.decode("utf-8", errors="replace")


def encode_html(html: str) -> str:
    """The inverse of decode_html (used by tests and tools)."""
    return base64.b64encode(gzip.compress(html.encode())).decode()


class Ingestor:
    def __init__(self, store: Store, clock: Clock = utcnow) -> None:
        self._store = store
        self._clock = clock
        self._queue: deque[Capture] = deque()
        self._bytes = 0
        self._wake = asyncio.Event()
        self.dropped = 0
        self.processed = 0
        self.on_stored: Callable[[str], None] = lambda key: None  # hook for later stages

    # -- intake ---------------------------------------------------------------------------
    def submit(self, capture: Capture) -> bool:
        """Queue a capture unless its site is skipped. Returns False if not queued."""
        if self.retention_for(capture.url) is Retention.SKIP:
            return False
        self._queue.append(capture)
        self._bytes += capture.size
        while self._bytes > MAX_QUEUE_BYTES and len(self._queue) > 1:
            dropped = self._queue.popleft()
            self._bytes -= dropped.size
            self.dropped += 1
        self._wake.set()
        return True

    @property
    def pending(self) -> int:
        return len(self._queue)

    def retention_for(self, url: str) -> Retention:
        content = self._store.content
        return resolve(url, content.default_retention(), content.site_policies())

    # -- processing ---------------------------------------------------------------------------
    async def run_forever(self) -> None:
        while True:
            if not self._queue:
                self._wake.clear()
                await self._wake.wait()
                continue
            capture = self._queue.popleft()
            self._bytes -= capture.size
            try:
                extracted = await asyncio.to_thread(_extract, capture)
                self.process(capture, extracted)
            except Exception:  # one bad page must never stop ingestion
                log.exception("ingest failed for %s", capture.url)

    def process(self, capture: Capture, extracted: Extracted) -> str | None:
        """Retain one extracted capture; returns the item key (None if skipped)."""
        retention = self.retention_for(capture.url)
        if retention is Retention.SKIP:
            return None
        identity = identify(capture.url)
        now = self._clock()
        store = self._store
        text_hash = content_hash(extracted.text) if extracted.text else ""
        with store.db.transaction():
            item = store.items.get(identity.key)
            if item is None:
                item = Item.discovered(identity, now)
                store.items.save(item)
            if text_hash and store.content.unchanged(identity.key, capture.source, text_hash):
                store.content.touch(identity.key, capture.source, now)
                return identity.key
            store.content.store(
                identity.key, capture.source, capture.url, extracted, retention, now
            )
            updated = item.apply_metadata(now, published_at=extracted.published)
            if extracted.title and capture.source is Source.PAGE:
                # the page's own title; ranks below live tab titles and oEmbed
                updated = updated.offer_title(extracted.title, TitleSource.PAGE, now)
            if updated != item:
                store.items.save(updated)
        self.processed += 1
        self.on_stored(identity.key)
        return identity.key

    def process_now(self, capture: Capture) -> str | None:
        """Synchronous path (tests, CLI tools)."""
        return self.process(capture, _extract(capture))


def _extract(capture: Capture) -> Extracted:
    if capture.html is not None:
        return extract_html(capture.html, capture.url, language=capture.language)
    return extract_text(capture.text or "", title=capture.title, language=capture.language)
