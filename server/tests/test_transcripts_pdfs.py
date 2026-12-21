"""M7.2 — YouTube transcripts and PDFs as content sources."""

import base64
import gzip
import io
import json

import pytest
from conftest import HELLO, FakeEmbedder, auth, barrier, open_tabs, snapshot_of

from infocabulator.api.routes_ui import moment
from infocabulator.content.policy import Retention
from infocabulator.services.ingest import (
    MAX_PDF_BYTES,
    Capture,
    IngestError,
    Ingestor,
    Source,
    decode_bytes,
    pdf_text,
)
from infocabulator.services.search import SearchService
from infocabulator.services.semantic import SemanticIndex

YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
KEY = "yt:dQw4w9WgXcQ"
TRANSCRIPT = "\n\n".join(
    [
        "[0:00] welcome to the channel",
        "[1:15] today we talk about sourdough starters and hydration",
        "[12:34] the zanzibar spice blend goes in last",
    ]
)


def make_pdf(text: str, title: str = "Spec") -> bytes:
    """A real one-page PDF with a text layer (no extra dependencies)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Title ({title}) >>".encode(),
    ]
    out = io.BytesIO(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % n + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for o in offsets:
        out.write(b"%010d 00000 n \n" % o)
    out.write(
        b"trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\nstartxref\n%d\n%%%%EOF"
        % (len(objects) + 1, xref)
    )
    return out.getvalue()


def test_transcript_is_searchable_and_chunks_carry_timestamps(store, clock):
    store.content.set_default_retention(Retention.FULL)
    open_tabs(store, clock, YT)
    Ingestor(store, clock, FakeEmbedder()).process_now(
        Capture(YT, Source.TRANSCRIPT, text=TRANSCRIPT)
    )
    hits = SearchService(store, SemanticIndex(store, FakeEmbedder())).search("zanzibar spice")
    assert hits[0].item.key == KEY and "[12:34]" in hits[0].match.snippet
    assert moment(hits[0]) == (YT + "&t=754s", "12:34")


def test_meaning_hits_on_transcripts_keep_the_timestamp_at_digest(store, clock):
    class LabelledFake(FakeEmbedder):
        def document(self, source, title, head, text, headings=()):
            chunks = super().document(source, title, head, text, headings)
            from dataclasses import replace

            return [replace(c, label=headings[min(c.index, len(headings) - 1)]) for c in chunks]

    store.content.set_default_retention(Retention.DIGEST)
    Ingestor(store, clock, LabelledFake()).process_now(
        Capture(YT, Source.TRANSCRIPT, text=TRANSCRIPT)
    )
    labels = set(store.vectors.matrix("fake", pooled=False).labels)
    assert {"[0:00]", "[1:15]", "[12:34]"} <= labels
    assert store.db.scalar("SELECT count(*) FROM content_text") == 0  # digest keeps no text


def test_pdf_text_and_title():
    text, title = pdf_text(make_pdf("Quarterly bin packing report"))
    assert "bin packing report" in text and title == "Spec"
    with pytest.raises(IngestError):
        pdf_text(b"not a pdf at all")


def test_pdf_size_guard():
    big = base64.b64encode(gzip.compress(b"%PDF" + b"0" * (MAX_PDF_BYTES + 10))).decode()
    with pytest.raises(IngestError):
        decode_bytes(big, MAX_PDF_BYTES)


def test_pdf_and_transcript_over_the_socket(client, container):
    container.store.content.set_default_retention(Retention.FULL)
    pdf = base64.b64encode(gzip.compress(make_pdf("Zanzibar logistics plan"))).decode()
    with client.websocket_connect(f"/ws?token={container.auth.token}") as ws:
        ws.send_text(json.dumps(HELLO))
        ws.receive_text()
        ws.send_text(json.dumps(snapshot_of("https://ex.com/plan.pdf", YT)))
        ws.send_text(
            json.dumps(
                {
                    "type": "page_capture",
                    "url": "https://ex.com/plan.pdf",
                    "pdf_gz": pdf,
                    "reason": "pdf",
                }
            )
        )
        ws.send_text(
            json.dumps({"type": "transcript", "url": YT, "language": "en", "text": TRANSCRIPT})
        )
        barrier(ws)
    while container.ingest.pending:
        container.ingest.process_now(container.ingest._queue.popleft())
    found = client.get("/api/search", params={"q": "zanzibar"}, headers=auth(container)).json()
    assert {h["item"]["key"] for h in found} == {"url:https://ex.com/plan.pdf", KEY}
    client.cookies.set("infocab_token", container.auth.token)
    assert "▶ 12:34" in client.get("/ui", params={"q": "zanzibar spice"}).text
