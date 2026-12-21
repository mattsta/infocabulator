"""M7.1/7.2 — capture, extraction, retention levels, search inside pages."""

import asyncio
import base64
import gzip
import json

import pytest
from conftest import HELLO, auth, barrier, open_tabs, snapshot_of

from infocabulator.content.extract import extract_html, extract_text
from infocabulator.content.fingerprint import content_hash, minhash, similarity
from infocabulator.content.keyphrases import key_phrases
from infocabulator.content.policy import Retention, resolve
from infocabulator.services.ingest import (
    MAX_HTML_BYTES,
    Capture,
    IngestError,
    Ingestor,
    Source,
    decode_html,
    encode_html,
)
from infocabulator.services.search import SearchService

URL = "https://blog.example.com/posts/fearless"
TOPICS = ["threads", "channels", "mutexes", "atomics", "futures", "executors", "ownership"]
BODY = " ".join(  # long and varied, like a real article (no sentence repeats)
    f"Section {i} explains how {TOPICS[i % 7]} interact with {TOPICS[(i * 3) % 7]} "
    f"when concurrent programming needs case {i * 7 + 3}."
    for i in range(40)
)
ARTICLE = f"""<html lang="en"><head><title>Fearless Concurrency</title>
<meta name="description" content="Threads without fear">
<meta property="og:site_name" content="Example Blog">
<script type="application/ld+json">{{"@context":"https://schema.org","@graph":[
 {{"@type":"BlogPosting","headline":"Fearless Concurrency","datePublished":"2024-05-01T10:00:00Z",
   "author":[{{"@type":"Person","name":"Carol"}}]}}]}}</script></head>
<body><nav><a href="/">Home</a> menu menu</nav>
<article><h1>Fearless Concurrency</h1><p>{BODY}</p><h2>Using threads</h2>
<p>Spawning a thread with a closure is the simplest way to start.
Zanzibar marmalade appears only here.
<a href="/posts/next">Next post</a> <a href="https://other.example.org/ref#x">a reference</a>
<a href="mailto:x@y.z">mail</a></p></article>
<footer>© footer junk</footer></body></html>"""


def tables(store, key):
    counts = {}
    for table, column in (
        ("captures", "item_key"),
        ("content_text", "item_key"),
        ("content_meta", "item_key"),
        ("fingerprints", "item_key"),
        ("links", "from_key"),
        ("content_fts", "item_key"),
    ):
        counts[table] = store.db.scalar(f"SELECT count(*) FROM {table} WHERE {column} = ?", (key,))
    return {t for t, n in counts.items() if n}


# --- extraction --------------------------------------------------------------------------


def test_extract_article_text_metadata_structure():
    e = extract_html(ARTICLE, URL)
    assert "Zanzibar marmalade" in e.text
    assert "footer junk" not in e.text and "menu menu" not in e.text
    assert (e.title, e.author, e.description, e.site_name, e.language) == (
        "Fearless Concurrency",
        "Carol",
        "Threads without fear",
        "Example Blog",
        "en",
    )
    assert e.published.year == 2024 and e.schema_types == ("BlogPosting",)
    assert e.headings == ("Fearless Concurrency", "Using threads")
    assert e.links == (
        "https://blog.example.com/",
        "https://blog.example.com/posts/next",
        "https://other.example.org/ref",
    )
    assert e.word_count > 80 and e.reading_minutes >= 1
    assert "concurrent programming" in " ".join(e.phrases)


def test_extract_survives_garbage():
    assert extract_html("", URL).text == ""
    assert extract_html("<<<not html", URL).word_count >= 0
    assert extract_text("  plain words here ", title="T").text == "plain words here"


def test_key_phrases_respect_punctuation_and_stop_words():
    phrases = key_phrases("Never Gonna Give You Up — official video, remastered in 4K")
    assert "official video" in phrases
    assert all(" the " not in f" {p} " for p in phrases)
    assert key_phrases("") == []


def test_fingerprints():
    a = minhash(BODY + " extra words at the end of the article")
    b = minhash(BODY + " different closing words entirely here")  # same article, new ending
    c = minhash("A completely unrelated text about cooking pasta with garlic and oil. " * 5)
    assert similarity(a, b) > 0.6 > similarity(a, c)
    assert content_hash("Hello,  WORLD!") == content_hash("hello world")
    assert minhash("") == b"" and similarity(b"", a) == 0.0


# --- policy --------------------------------------------------------------------------------


def test_retention_resolution_most_specific_site_wins():
    overrides = {"example.com": Retention.FULL, "secret.example.com": Retention.SKIP}
    assert resolve("https://www.example.com/x", Retention.DIGEST, overrides) is Retention.FULL
    assert resolve("https://a.secret.example.com/", Retention.DIGEST, overrides) is Retention.SKIP
    assert resolve("https://other.org/", Retention.DIGEST, overrides) is Retention.DIGEST
    assert resolve("about:blank", Retention.FULL, {}) is Retention.SKIP


# --- retention levels write exactly what they allow -------------------------------------------


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        (
            Retention.FULL,
            {"captures", "content_text", "content_meta", "fingerprints", "links", "content_fts"},
        ),
        (Retention.DIGEST, {"captures", "content_meta", "fingerprints", "links", "content_fts"}),
        (Retention.VECTORS, {"captures", "fingerprints"}),
        (Retention.SKIP, set()),
    ],
)
def test_each_level_writes_only_what_it_keeps(store, clock, level, expected):
    store.content.set_default_retention(level)
    key = Ingestor(store, clock).process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    written = tables(store, "url:" + URL) if level is not Retention.SKIP else set()
    assert written == expected
    if level is not Retention.FULL:
        # no table holds the article body unless the level is `full`
        dump = "\n".join(
            str(tuple(r))
            for t in ("captures", "content_meta", "content_fts")
            for r in store.db.query(f"SELECT * FROM {t}")
        )
        assert "Zanzibar marmalade" not in dump
    assert (key is None) == (level is Retention.SKIP)


def test_search_inside_pages_depends_on_level(store, clock):
    """A phrase that appears once in a long body is kept only at `full`. (At `digest`,
    key phrases come from the body, so frequent phrases *are* searchable — by design.)"""
    ingest = Ingestor(store, clock)
    store.content.set_site_policy("example.com", Retention.FULL)
    other = "https://digest.example.org/a"
    open_tabs(store, clock, URL, other)
    ingest.process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    ingest.process_now(Capture(other, Source.PAGE, html=ARTICLE.replace("Zanzibar", "Zanzibar")))
    search = SearchService(store)
    # body-only phrase: found on the `full` page only
    assert [h.item.key for h in search.search("zanzibar marmalade")] == ["url:" + URL]
    # description / headings are kept at `digest`, so both are found
    assert {h.item.key for h in search.search("threads without fear")} == {
        "url:" + URL,
        "url:" + other,
    }


def test_unchanged_content_only_touches(store, clock):
    ingest = Ingestor(store, clock)
    ingest.process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    clock.advance(hours=1)
    ingest.process_now(Capture(URL, Source.PAGE, html=ARTICLE.replace("menu menu", "nav changed")))
    (view,) = store.content.views("url:" + URL)
    assert view.capture.captures == 2 and view.capture.captured_at == clock()
    assert ingest.processed == 1


def test_published_date_fills_the_item(store, clock):
    Ingestor(store, clock).process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    assert store.items.get("url:" + URL).published_at.year == 2024


def test_youtube_description_is_its_own_source(store, clock):
    yt = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    open_tabs(store, clock, yt)
    store.content.set_default_retention(Retention.FULL)
    Ingestor(store, clock).process_now(
        Capture(yt, Source.YOUTUBE, text="Official music video. Lyrics: never gonna give you up")
    )
    assert [v.capture.source for v in store.content.views("yt:dQw4w9WgXcQ")] == ["youtube"]
    assert [h.item.key for h in SearchService(store).search("lyrics never")] == ["yt:dQw4w9WgXcQ"]


def test_links_and_forget_site(store, clock):
    Ingestor(store, clock).process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    assert "url:https://blog.example.com/posts/next" in store.content.links_from("url:" + URL)
    assert store.content.links_to("url:https://other.example.org/ref") == ["url:" + URL]
    assert store.content.forget_site("example.com") == [("url:" + URL, "page")]
    assert tables(store, "url:" + URL) == set()


# --- intake ------------------------------------------------------------------------------------


def test_decode_guards_size_and_format():
    assert decode_html(encode_html("<p>hi</p>")) == "<p>hi</p>"
    with pytest.raises(IngestError):
        decode_html("not base64!!")
    with pytest.raises(IngestError):
        decode_html(base64.b64encode(b"not gzip").decode())
    bomb = base64.b64encode(gzip.compress(b"a" * (MAX_HTML_BYTES + 10))).decode()
    with pytest.raises(IngestError):
        decode_html(bomb)


def test_queue_skips_and_drops_oldest_when_full(store, clock, monkeypatch):
    import infocabulator.services.ingest as ingest_module

    monkeypatch.setattr(ingest_module, "MAX_QUEUE_BYTES", 100)
    ingest = Ingestor(store, clock)
    store.content.set_site_policy("private.example", Retention.SKIP)
    assert ingest.submit(Capture("https://private.example/x", Source.PAGE, html="x")) is False
    for n in range(3):
        assert ingest.submit(Capture(f"https://ex.com/{n}", Source.PAGE, html="y" * 60))
    assert ingest.pending == 1 and ingest.dropped == 2


def test_page_capture_over_the_socket(client, container):
    container.store.content.set_default_retention(Retention.FULL)

    async def drain():  # the app runs ingestion as a background task; process directly here
        while container.ingest.pending:
            capture = container.ingest._queue.popleft()
            container.ingest.process_now(capture)

    with client.websocket_connect(f"/ws?token={container.auth.token}") as ws:
        ws.send_text(json.dumps(HELLO))
        ws.receive_text()
        ws.send_text(json.dumps(snapshot_of(URL)))
        ws.send_text(
            json.dumps(
                {
                    "type": "page_capture",
                    "url": URL,
                    "title": "Fearless",
                    "html_gz": encode_html(ARTICLE),
                    "reason": "load",
                }
            )
        )
        ws.send_text(json.dumps({"type": "page_capture", "url": URL, "html_gz": "garbage"}))
        barrier(ws)
    asyncio.run(drain())
    hits = client.get("/api/search", params={"q": "zanzibar"}, headers=auth(container)).json()
    assert [h["item"]["key"] for h in hits] == ["url:" + URL]


def test_boilerplate_headings_and_anchor_marks_are_dropped():
    html = """<html><body><h2>Contents</h2><h2>Navigation menu</h2><h2>Task groups¶</h2>
    <h2>History[edit]</h2><h3>On this page</h3><p>text</p></body></html>"""
    assert extract_html(html, URL).headings == ("Task groups", "History")


def test_key_phrases_fold_plurals_and_drop_reference_noise():
    text = (
        "Tasks run in the event loop. A task can be cancelled. Tasks and the task group. "
        "doi edit print version retrieved archived. "
    ) * 3
    phrases = key_phrases(text)
    assert "task" in phrases and "tasks" not in phrases
    assert not {"doi", "edit", "print", "version"} & set(phrases)


def test_captured_page_title_names_untitled_items(store, clock):
    Ingestor(store, clock).process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    item = store.items.get("url:" + URL)
    assert (item.title, item.title_source.value) == ("Fearless Concurrency", "page")


def test_content_pages(client, container):
    client.cookies.set("infocab_token", container.auth.token)
    r = client.post("/ui/content", data={"default": "full"})
    assert "Default is now “full”" in r.text
    r = client.post("/ui/content", data={"site": "bank.example", "level": "skip"})
    assert "bank.example" in r.text and container.store.content.site_policies() == {
        "bank.example": Retention.SKIP
    }
    Ingestor(container.store, container.clock).process_now(Capture(URL, Source.PAGE, html=ARTICLE))
    html = client.get("/ui/item", params={"key": "url:" + URL}).text
    assert "What the page says" in html and "Threads without fear" in html
    assert "Zanzibar marmalade" in html  # full level keeps text
    r = client.post("/ui/content", data={"forget": "example.com"})
    assert "Forgot captured content for 1 item(s)" in r.text


def test_snippets_are_readable_windows_with_every_term_marked():
    from infocabulator.storage.content import make_snippet

    body = (
        ("Intro words. " * 30)
        + "Here the Zanzibar marmalade recipe begins, with oranges. "
        + ("Outro. " * 30)
    )
    snippet = make_snippet(body, ["zanzibar", "oranges"])
    assert snippet.startswith("… ") and snippet.endswith(" …")
    assert "\x02Zanzibar\x03" in snippet and "\x02oranges\x03" in snippet
    assert 80 < len(snippet) < 200
    assert make_snippet("short text", ["absent"]) == "short text"
