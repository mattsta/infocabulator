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
import re
import zlib
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum

from ..content.extract import Extracted, extract_html, extract_text
from ..content.fingerprint import content_hash
from ..content.policy import Retention, resolve
from ..domain.identity import ItemKind, identify
from ..domain.models import Item, TitleSource
from ..domain.time import Clock, utcnow
from ..embedding.runtime import EmbeddingUnavailable
from ..storage import Store
from ..storage.vectors import ChunkVector
from .embedding import PIPELINE_VERSION, Embedder

log = logging.getLogger(__name__)

MAX_QUEUE_BYTES = 64 * 1024 * 1024
MAX_HTML_BYTES = 16 * 1024 * 1024  # decompressed; guards against huge or hostile payloads
MAX_PDF_BYTES = 40 * 1024 * 1024
TIMESTAMP = re.compile(r"\[\d+:\d{2}(?::\d{2})?\]")
MIN_ARTICLE_WORDS = 150  # below this a page isn't "something to read" (menus, apps, logins)
WORDS_PER_MINUTE = 230


class Source(StrEnum):
    PAGE = "page"
    YOUTUBE = "youtube"  # the video's description
    TRANSCRIPT = "transcript"  # the video's captions, "[m:ss] words" per line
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
    """Base64 → gunzip → UTF-8, refusing anything that inflates past MAX_HTML_BYTES."""
    return decode_bytes(gzipped_b64, MAX_HTML_BYTES).decode("utf-8", errors="replace")


def decode_bytes(gzipped_b64: str, limit: int) -> bytes:
    """Base64 → gunzip, refusing anything that inflates past ``limit``."""
    try:
        raw = base64.b64decode(gzipped_b64, validate=True)
    except ValueError as exc:
        raise IngestError("capture is not valid base64") from exc
    inflater = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
    try:
        data = inflater.decompress(raw, limit + 1)
    except zlib.error as exc:
        raise IngestError("capture is not valid gzip") from exc
    if len(data) > limit or inflater.unconsumed_tail:
        raise IngestError("capture too large")
    return data


def pdf_text(data: bytes) -> tuple[str, str | None]:
    """(text, title) of a PDF; pages separated by blank lines."""
    import io

    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [(page.extract_text() or "").strip() for page in reader.pages[:500]]
        title = (reader.metadata.title if reader.metadata else None) or None
    except (PdfReadError, ValueError, KeyError) as exc:
        raise IngestError(f"unreadable PDF: {exc}") from exc
    return "\n\n".join(p for p in pages if p), title


def encode_html(html: str) -> str:
    """The inverse of decode_html (used by tests and tools)."""
    return base64.b64encode(gzip.compress(html.encode())).decode()


class Ingestor:
    def __init__(self, store: Store, clock: Clock = utcnow, embedder: Embedder | None = None):
        self._store = store
        self._clock = clock
        self._embedder = embedder
        self.embed_error: str | None = None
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
                prepared = await asyncio.to_thread(self._prepare, capture)
                if prepared is not None:
                    self.process(capture, *prepared)
            except Exception:  # one bad page must never stop ingestion
                log.exception("ingest failed for %s", capture.url)

    def _prepare(self, capture: Capture) -> tuple[Extracted, list[ChunkVector] | None] | None:
        """Worker-thread part: extract, skip unchanged content, embed. No DB writes."""
        extracted = _extract(capture)
        key = identify(capture.url).key
        if extracted.text and self._store.content.unchanged(
            key, capture.source, content_hash(extracted.text)
        ):
            return extracted, None  # process() only touches the capture
        return extracted, self._embed(capture, extracted)

    def _embed(self, capture: Capture, extracted: Extracted) -> list[ChunkVector] | None:
        if self._embedder is None or self.retention_for(capture.url) is Retention.SKIP:
            return None
        title = extracted.title or capture.title
        head = "\n".join(filter(None, [title, extracted.description]))
        # transcript chunks are labelled with the timestamp they start at (deep links)
        marks = (
            tuple(TIMESTAMP.findall(extracted.text))
            if capture.source is Source.TRANSCRIPT
            else extracted.headings
        )
        if capture.source is Source.TRANSCRIPT:
            head = ""  # the description is its own source; don't duplicate it here
        try:
            chunks = self._embedder.document(capture.source, title, head, extracted.text, marks)
            self.embed_error = None
            return chunks
        except EmbeddingUnavailable as exc:
            self.embed_error = str(exc)
            return None

    def process(
        self,
        capture: Capture,
        extracted: Extracted,
        chunks: list[ChunkVector] | None = None,
    ) -> str | None:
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
            if chunks and self._embedder is not None:
                if not retention.keeps_meta:  # `vectors`: no heading labels
                    chunks = [replace(c, label="") for c in chunks]
                store.vectors.replace(
                    identity.key,
                    capture.source,
                    self._embedder.profile_name,
                    PIPELINE_VERSION,
                    chunks,
                )
            reading = (
                round(extracted.word_count / WORDS_PER_MINUTE * 60)
                if item.kind is ItemKind.PAGE and extracted.word_count >= MIN_ARTICLE_WORDS
                else None
            )
            # M7.4: an article's length is its reading time
            updated = item.apply_metadata(
                now, published_at=extracted.published, duration_sec=reading
            )
            if extracted.title and capture.source in (Source.PAGE, Source.PDF):
                # the page's own title; ranks below live tab titles and oEmbed
                updated = updated.offer_title(extracted.title, TitleSource.PAGE, now)
            if updated != item:
                store.items.save(updated)
        self.processed += 1
        self.on_stored(identity.key)
        return identity.key

    def process_now(self, capture: Capture) -> str | None:
        """Synchronous path (tests, CLI tools)."""
        extracted, chunks = self._prepare(capture)
        return self.process(capture, extracted, chunks)

    def forget_site(self, site: str) -> int:
        """Remove a site's captured content *and* the vectors derived from it."""
        forgotten = self._store.content.forget_site(site)
        for key, source in forgotten:
            self._store.vectors.forget(key, source)
        return len({key for key, _ in forgotten})


def _extract(capture: Capture) -> Extracted:
    if capture.html is not None:
        return extract_html(capture.html, capture.url, language=capture.language)
    return extract_text(capture.text or "", title=capture.title, language=capture.language)
