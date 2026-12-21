"""M7.3 — hybrid search: title → inside the page → by meaning; why each hit matched."""

import asyncio

import pytest
from conftest import FakeEmbedder, agent, open_tabs, window
from test_declutter import FakeHub

from infocabulator.api.routes_ui import highlight
from infocabulator.bridge.actions import BrowserActions
from infocabulator.bridge.declutter import Declutter
from infocabulator.content.policy import Retention
from infocabulator.domain.models import ObservedTab
from infocabulator.domain.query import parse_query
from infocabulator.services.ingest import Capture, Ingestor, Source
from infocabulator.services.search import SearchService
from infocabulator.services.semantic import SemanticIndex
from infocabulator.services.session_sync import SessionSync


def page(title, body):
    return (
        f"<html><head><title>{title}</title></head><body><article><h1>{title}</h1>"
        f"<p>{body}</p></article></body></html>"
    )


@pytest.fixture
def corpus(store, clock):
    store.content.set_default_retention(Retention.FULL)
    ingest = Ingestor(store, clock, FakeEmbedder())
    docs = {
        "https://ex.com/packing": (
            "Packing guide",
            "bins items sizes fit decreasing heuristic " * 6,
        ),
        "https://ex.com/sorting": (
            "Sorting notes",
            "the word marmalade hides in this sorting page " * 4,
        ),
        "https://ex.com/pasta": ("Pasta", "garlic olive oil spaghetti dinner " * 6),
    }
    open_tabs(store, clock, *docs)
    for url, (title, body) in docs.items():
        ingest.process_now(Capture(url, Source.PAGE, html=page(title, body)))
    sem = SemanticIndex(store, FakeEmbedder())
    return SearchService(store, sem)


def kinds(hits):
    return [(h.item.title, h.match.kind if h.match else None) for h in hits]


def test_exact_before_meaning_with_reasons(corpus):
    hits = corpus.search("marmalade")
    assert kinds(hits)[0] == ("Sorting notes", "text")
    assert "\x02marmalade\x03" in hits[0].match.snippet.lower()


def test_meaning_finds_pages_without_the_words(corpus):
    hits = corpus.search("bins heuristic decreasing", 10)
    assert hits[0].item.title == "Packing guide"
    meaning = corpus.search("decreasing heuristic bins sizes mode:meaning", 10)
    assert meaning[0].match.kind == "meaning" and meaning[0].match.score > 0.35


def test_mode_exact_has_no_meaning_hits(corpus):
    assert all(h.match.kind != "meaning" for h in corpus.search("garlic dinner mode:exact"))


def test_similar_items(corpus, store):
    sem = SemanticIndex(store, FakeEmbedder())
    near = sem.similar("url:https://ex.com/packing", 5, floor=-1)
    assert near and near[0][0] != "url:https://ex.com/packing"


def test_highlight_escapes_page_text():
    assert str(highlight("<b>x</b> \x02word\x03")) == "&lt;b&gt;x&lt;/b&gt; <mark>word</mark>"


def test_bulk_actions_ignore_meaning_matches(store, clock):
    """Stash/unload/gather/group act on exact matches only — never on meaning matches."""
    SessionSync(store, clock).apply_snapshot(
        agent(clock),
        [
            window(
                "w",
                ObservedTab("t1", 0, "https://ex.com/a", "Garlic pasta"),
                ObservedTab("t2", 1, "https://ex.com/b", "Spaghetti dinner olive"),
            )
        ],
    )
    hub = FakeHub()
    report = asyncio.run(
        Declutter(store, BrowserActions(store, hub, clock), clock).stash_matching(
            "agent-1", parse_query("garlic"), "x"
        )
    )
    assert report.stashed == 1 and hub.sent[-1][1].tab_uids == ["t1"]


def test_api_and_dashboard_show_why(client, container):
    container.store.content.set_default_retention(Retention.FULL)
    open_tabs(container.store, container.clock, "https://ex.com/s")
    container.ingest.process_now(
        Capture("https://ex.com/s", Source.PAGE, html=page("Notes", "zanzibar is here " * 5))
    )
    from conftest import auth

    hit = client.get("/api/search", params={"q": "zanzibar"}, headers=auth(container)).json()[0]
    assert hit["match"]["kind"] == "text" and "\x02zanzibar\x03" in hit["match"]["snippet"]
    client.cookies.set("infocab_token", container.auth.token)
    html = client.get("/ui", params={"q": "zanzibar"}).text
    assert "in the page:" in html and "<mark>zanzibar</mark>" in html
