import pytest
from conftest import agent, tab, window

from infocabulator.domain.models import ItemStatus, Resolution, TitleSource
from infocabulator.interchange.exporter import build_archive
from infocabulator.interchange.importer import import_archive
from infocabulator.services.curation import CurationService, ItemEdit, NotFound, TriageService
from infocabulator.services.search import SearchService
from infocabulator.services.session_sync import SessionSync
from infocabulator.storage import Store

A = "url:https://example.com/a"
B = "url:https://example.com/b"
C = "url:https://example.com/c"


@pytest.fixture
def seeded(store, clock):
    SessionSync(store, clock).apply_snapshot(
        agent(clock),
        [
            window(
                "w1",
                tab("t1", "https://example.com/a", "Async Rust"),
                tab("t2", "https://example.com/b", "Rust ownership", index=1),
            )
        ],
    )
    clock.advance(minutes=1)
    SessionSync(store, clock).apply_snapshot(
        agent(clock), [window("w1", tab("t1", "https://example.com/a", "Async Rust"))]
    )
    clock.advance(minutes=1)
    SessionSync(store, clock).apply_snapshot(
        agent(clock, "agent-2"), [window("w9", tab("t9", "https://example.com/c", "Cooking"))]
    )
    return store


def keys(hits):
    return [h.item.key for h in hits]


def test_edit_item_status_priority_notes_title_tags(seeded, clock):
    cur = CurationService(seeded, clock)
    cur.edit_item(
        A,
        ItemEdit(
            status=ItemStatus.QUEUED, priority=2, notes="n", title="Mine", add_tags=("Learn/Rust",)
        ),
    )
    item = seeded.items.get(A)
    assert (item.status, item.priority, item.notes) == (ItemStatus.QUEUED, 2, "n")
    assert (item.title, item.title_source) == ("Mine", TitleSource.USER)
    assert seeded.tags.tags_for([A])[A] == ("learn/rust",)
    cur.edit_item(A, ItemEdit(title="", remove_tags=("learn/rust",)))
    item = seeded.items.get(A)
    assert item.title is None and item.title_source is None
    assert seeded.tags.tags_for([A]) == {}


def test_user_title_is_never_overwritten_by_live_tab(seeded, clock):
    CurationService(seeded, clock).edit_item(A, ItemEdit(title="Mine"))
    SessionSync(seeded, clock).apply_snapshot(
        agent(clock), [window("w1", tab("t1", "https://example.com/a", "Live title"))]
    )
    assert seeded.items.get(A).title == "Mine"


def test_invalid_priority_and_missing_item(seeded, clock):
    cur = CurationService(seeded, clock)
    with pytest.raises(ValueError):
        cur.edit_item(A, ItemEdit(priority=7))
    with pytest.raises(NotFound):
        cur.edit_item("url:nope", ItemEdit(priority=1))


def test_edit_by_url_creates_unknown_items(store, clock):
    item = CurationService(store, clock).edit_by_url(
        "https://new.example/x?utm_source=z", ItemEdit(status=ItemStatus.QUEUED)
    )
    assert item.key == "url:https://new.example/x" and item.status is ItemStatus.QUEUED
    assert store.items.get(item.key).resolution is Resolution.PENDING


def test_query_filters(seeded, clock):
    cur = CurationService(seeded, clock)
    cur.edit_item(A, ItemEdit(status=ItemStatus.QUEUED, priority=3, add_tags=("learn/rust/async",)))
    cur.edit_item(B, ItemEdit(add_tags=("learn/rust",)))
    cur.edit_item(C, ItemEdit(add_tags=("food",)))
    search = SearchService(seeded)
    # Only open items by default; B is closed and appears only when asked for.
    assert keys(search.search("#learn/rust")) == [A]
    assert set(keys(search.search("#learn/rust is:any"))) == {A, B}  # includes the subtree
    assert keys(search.search("#learn/rust/async")) == [A]
    assert set(keys(search.search("#learn is:any"))) == {A, B}
    assert keys(search.search("#learn/ru is:any")) == [], "prefix of a segment is not a parent"
    assert keys(search.search("is:queued")) == [A]
    assert set(keys(search.search("is:inbox"))) == {C}
    assert set(keys(search.search("is:inbox is:any"))) == {B, C}
    assert set(keys(search.search("is:open"))) == {A, C}
    assert set(keys(search.search(""))) == {A, C}  # the default is open
    assert keys(search.search("is:closed")) == [B]
    assert keys(search.search("p:2")) == [A]
    assert keys(search.search("rust is:closed")) == [B]
    assert keys(search.search("#learn sort:oldest is:any")) == [A, B]


def test_tag_rename_moves_subtree_and_merges(seeded, clock):
    cur = CurationService(seeded, clock)
    cur.edit_item(A, ItemEdit(add_tags=("learn/rust/async",)))
    cur.edit_item(B, ItemEdit(add_tags=("learn/rust", "code/rust")))
    assert cur.rename_tag("learn/rust", "code/rust") == 2
    assert seeded.tags.tags_for([A, B]) == {A: ("code/rust/async",), B: ("code/rust",)}
    assert "learn/rust" not in {t.path for t in seeded.tags.all()}
    assert keys(SearchService(seeded).search("async")) == [A]  # still findable by text
    assert keys(SearchService(seeded).search("code")) != []  # index refreshed with new tags
    with pytest.raises(ValueError):
        cur.rename_tag("code", "code/sub")


def test_tag_delete_and_tree_counts(seeded, clock):
    cur = CurationService(seeded, clock)
    cur.edit_item(A, ItemEdit(add_tags=("learn/rust/async",)))
    cur.edit_item(B, ItemEdit(add_tags=("learn/rust",)))
    tree = {n.path: n for n in seeded.tags.tree()}
    assert (tree["learn"].direct, tree["learn"].total) == (0, 1)  # counts open items only
    assert tree["learn/rust"].children == ("learn/rust/async",)
    assert cur.delete_tag("learn/rust") == 2
    assert [t.path for t in seeded.tags.all()] == ["learn"]
    assert seeded.items.get(A) is not None, "items are kept"


def test_triage_order_open_first_then_oldest_and_skip(seeded, clock):
    triage = TriageService(seeded)
    first = triage.next()
    assert first.item.key == A and first.remaining == 2  # open items only, oldest first
    assert triage.next(frozenset({A})).item.key == C
    assert triage.next(frozenset({A, C})).item is None  # B is closed: not triaged
    CurationService(seeded, clock).edit_item(A, ItemEdit(status=ItemStatus.DROPPED))
    assert triage.next().remaining == 1


def test_saved_views_roundtrip_through_archive(seeded, clock):
    cur = CurationService(seeded, clock)
    cur.save_view("  Rust   backlog ", "#learn/rust is:queued")
    cur.save_view("Rust backlog", "#learn/rust is:queued sort:length")  # update in place
    (view,) = seeded.views.all()
    assert (view.name, view.query) == ("Rust backlog", "#learn/rust is:queued sort:length")
    with pytest.raises(ValueError):
        cur.save_view("  ", "x")

    target = Store.open(":memory:")
    import_archive(target, build_archive(seeded, clock), clock=clock)
    assert [v.name for v in target.views.all()] == ["Rust backlog"]


def test_name_window(seeded, clock):
    cur = CurationService(seeded, clock)
    cur.name_window("agent-1", "w1", " Rust deep-dive ", "read the async book")
    w = seeded.sessions.window("agent-1", "w1")
    assert (w.name, w.purpose, w.label) == (
        "Rust deep-dive",
        "read the async book",
        "Rust deep-dive",
    )
    # the next snapshot must not wipe the name
    clock.advance(seconds=5)
    SessionSync(seeded, clock).apply_snapshot(agent(clock), [window("w1")])
    assert seeded.sessions.window("agent-1", "w1").name == "Rust deep-dive"
    with pytest.raises(NotFound):
        cur.name_window("agent-1", "nope", "x")
