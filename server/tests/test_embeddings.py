"""M7.6 — embeddings: storage, pooling, retention, backfill, recovery, real model."""

import json
import logging
import shutil
from pathlib import Path

import httpx
import numpy as np
import pytest
from conftest import FakeEmbedder, open_tabs
from platformdirs import user_data_dir
from test_content import ARTICLE, URL

from infocabulator.content.policy import Retention
from infocabulator.embedding.profiles import PROFILES
from infocabulator.embedding.runtime import LlamaServer
from infocabulator.services.embedding import Backfill, LlamaEmbedder
from infocabulator.services.ingest import Capture, Ingestor, Source
from infocabulator.storage.vectors import ITEM, POOLED

KEY = "url:" + URL


class CountingEmbedder(FakeEmbedder):
    calls = 0

    def document(self, *args, **kwargs):
        self.calls += 1
        return super().document(*args, **kwargs)


def test_ingest_stores_chunk_vectors_and_a_pooled_item_vector(store, clock):
    open_tabs(store, clock, URL)
    Ingestor(store, clock, FakeEmbedder()).process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    counts = store.vectors.counts("fake")
    assert counts["page"] >= 2 and counts[ITEM] == 1
    pooled = store.vectors.item_vector(KEY, "fake")
    assert pooled is not None and abs(float(np.linalg.norm(pooled)) - 1) < 1e-5


@pytest.mark.parametrize("level", [Retention.FULL, Retention.DIGEST, Retention.VECTORS])
def test_vectors_are_kept_at_every_level_but_skip(store, clock, level):
    store.content.set_default_retention(level)
    Ingestor(store, clock, FakeEmbedder()).process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    assert store.vectors.item_vector(KEY, "fake") is not None


def test_skip_stores_no_vectors(store, clock):
    store.content.set_default_retention(Retention.SKIP)
    Ingestor(store, clock, FakeEmbedder()).process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    assert store.vectors.counts("fake") == {}


def test_unchanged_pages_are_not_re_embedded(store, clock):
    embedder = CountingEmbedder()
    ingest = Ingestor(store, clock, embedder)
    ingest.process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    ingest.process_now(Capture(URL, Source.PAGE, html=ARTICLE.replace("menu menu", "nav")))
    assert embedder.calls == 1


def test_forgetting_a_site_removes_its_vectors(store, clock):
    ingest = Ingestor(store, clock, FakeEmbedder())
    ingest.process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    assert ingest.forget_site("example.com") == 1
    assert store.vectors.counts("fake") == {}


def test_pooled_vector_covers_every_source(store, clock):
    ingest = Ingestor(store, clock, FakeEmbedder())
    yt = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    ingest.process_now(Capture(yt, Source.YOUTUBE, text="music video about dancing"))
    before = store.vectors.item_vector("yt:dQw4w9WgXcQ", "fake").copy()
    Backfill(store, FakeEmbedder()).run_once()  # item already has a vector: untouched
    assert np.allclose(store.vectors.item_vector("yt:dQw4w9WgXcQ", "fake"), before)


def test_backfill_gives_title_only_items_a_vector(store, clock):
    from conftest import agent, tab, window

    from infocabulator.services.session_sync import SessionSync

    SessionSync(store, clock).apply_snapshot(
        agent(clock), [window("w", tab("t", "https://ex.com/a", "Garlic pasta recipe"))]
    )
    backfill = Backfill(store, FakeEmbedder())
    assert backfill.run_once() == 1 and backfill.run_once() == 0
    assert store.vectors.counts("fake") == {"title": 1, ITEM: 1}


def test_matrix_cache_refreshes_after_writes(store, clock):
    ingest = Ingestor(store, clock, FakeEmbedder())
    assert len(store.vectors.matrix("fake", pooled=True)) == 0
    ingest.process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    m = store.vectors.matrix("fake", pooled=True)
    assert m.keys == [KEY] and m.chunks == [POOLED]


# --- runtime recovery ------------------------------------------------------------------


def test_invalid_vectors_trigger_restart_then_one_by_one(tmp_path):
    replies = [
        [[float("nan"), 1.0], [1.0, 0.0]],  # batch: NaN
        [[None, 1.0], [1.0, 0.0]],  # after restart: null
        [[0.0, 2.0]],  # one by one: first OK
        [[float("inf"), 0.0]],  # second never valid
    ]

    def handler(request):
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        data = replies.pop(0)
        body = {"data": [{"index": i, "embedding": v} for i, v in enumerate(data)]}
        return httpx.Response(200, text=json.dumps(body))  # bare NaN/Infinity, as llama.cpp may

    server = LlamaServer(PROFILES["embeddinggemma-300m"], tmp_path, tmp_path)
    server._client = httpx.Client(transport=httpx.MockTransport(handler))
    server.restart = lambda: setattr(server, "restarts", server.restarts + 1)
    vectors = server.embed(["a", "b"])
    assert np.allclose(vectors[0], [0.0, 1.0]) and vectors[1] is None
    assert server.restarts == 2  # once for the batch, once after the failing single


def _ok_server(tmp_path, fail_first_post=False):
    calls = {"health": 0, "embed": 0}

    def handler(request):
        if request.url.path == "/health":
            calls["health"] += 1
            return httpx.Response(200, json={"status": "ok"})
        calls["embed"] += 1
        if fail_first_post and calls["embed"] == 1:
            raise httpx.ConnectError("server went away")
        n = len(json.loads(request.content)["input"])
        return httpx.Response(
            200, json={"data": [{"index": i, "embedding": [1.0, 0.0]} for i in range(n)]}
        )

    server = LlamaServer(PROFILES["embeddinggemma-300m"], tmp_path, tmp_path)
    server._client = httpx.Client(transport=httpx.MockTransport(handler))
    return server, calls


def test_health_is_checked_once_not_before_every_request(tmp_path):
    """Regression: `make serve` logged a /health request before every embedding call."""
    server, calls = _ok_server(tmp_path)
    for _ in range(50):
        server.embed(["a"])
    assert calls == {"health": 1, "embed": 50}


def test_a_vanished_server_is_rechecked_and_the_request_retried(tmp_path):
    server, calls = _ok_server(tmp_path, fail_first_post=True)
    server.embed(["warm up"])  # first post fails → re-check → retry succeeds
    assert calls["health"] == 2 and calls["embed"] == 2


def test_serve_logging_hides_per_request_http_lines():
    from infocabulator.cli import configure_logging

    configure_logging("info")
    assert logging.getLogger("httpx").getEffectiveLevel() == logging.WARNING
    configure_logging("debug")
    assert logging.getLogger("httpx").getEffectiveLevel() == logging.DEBUG
    configure_logging("info")


# --- the real model (skipped where it isn't installed) ---------------------------------

MODELS = Path(user_data_dir("infocabulator")) / "models"
REAL = PROFILES["embeddinggemma-300m"]


@pytest.mark.skipif(
    not shutil.which("llama-server") or not REAL.gguf(MODELS).exists(),
    reason="llama-server or EmbeddingGemma not installed",
)
def test_real_model_ranks_by_meaning_and_labels_chunks(tmp_path):
    from dataclasses import replace

    server = LlamaServer(replace(REAL, port=18799), MODELS, tmp_path)
    try:
        embedder = LlamaEmbedder(server)
        chunks = embedder.document(
            "page",
            "Packing",
            "Bin packing heuristics",
            "Overview\n\nFirst fit decreasing sorts items by size.\n\nCooking\n\nGarlic pasta "
            "needs olive oil.",
            headings=("Overview", "Cooking"),
        )
        assert [c.label for c in chunks][1:] in (["Overview"], ["Overview", "Cooking"])
        query = embedder.query("how do I pack items into bins")
        pasta = embedder.query("italian food recipe")
        head = chunks[0].vector
        assert float(query @ head) > float(pasta @ head) + 0.2
    finally:
        server.stop()
