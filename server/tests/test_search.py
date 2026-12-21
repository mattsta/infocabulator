from conftest import agent, tab, window

from infocabulator.domain.identity import identify
from infocabulator.domain.models import Item, TitleSource
from infocabulator.services.search import SearchService
from infocabulator.services.session_sync import SessionSync


def seed(store, clock):
    SessionSync(store, clock).apply_snapshot(
        agent(clock),
        [
            window(
                "w1",
                tab("t1", "https://example.com/rust", "Async Rust in depth"),
                tab("t2", "https://example.com/py", "Python packaging", index=1),
            )
        ],
    )
    closed = Item.discovered(identify("https://example.com/old"), clock()).offer_title(
        "Rust ownership explained", TitleSource.PAGE, clock()
    )
    store.items.save(closed)


def test_substring_search_and_open_first(store, clock):
    seed(store, clock)
    assert [h.item.title for h in SearchService(store).search("rust")] == ["Async Rust in depth"]
    hits = SearchService(store).search("rust is:any")  # history only when asked; open first
    assert [h.item.title for h in hits] == ["Async Rust in depth", "Rust ownership explained"]
    assert hits[0].is_open and not hits[1].is_open


def test_partial_word_and_case_insensitive(store, clock):
    seed(store, clock)
    assert [h.item.title for h in SearchService(store).search("PACKAG")] == ["Python packaging"]


def test_all_terms_must_match(store, clock):
    seed(store, clock)
    assert [h.item.title for h in SearchService(store).search("rust async")] == [
        "Async Rust in depth"
    ]


def test_short_terms_use_like(store, clock):
    seed(store, clock)
    assert {h.item.title for h in SearchService(store).search("py")} == {"Python packaging"}


def test_quotes_in_query_are_safe(store, clock):
    seed(store, clock)
    assert SearchService(store).search('"rust') is not None


def test_empty_query_lists_recent(store, clock):
    seed(store, clock)
    assert len(SearchService(store).search("")) == 2  # open items
    assert len(SearchService(store).search("is:any")) == 3


def test_search_sees_tags(store, clock):
    seed(store, clock)
    store.tags.add_to_item("url:https://example.com/py", ["Learn / Tooling"], clock())
    hits = SearchService(store).search("tooling")
    assert [h.item.tags for h in hits] == [("learn/tooling",)]
