"""M9.7 — a tab whose address only changes in query/fragment leaves no history behind."""

from conftest import agent, tab, window

from infocabulator.domain.identity import same_page_new_query
from infocabulator.services.curation import CurationService, ItemEdit
from infocabulator.services.session_sync import SessionSync

MAP = "https://privateequityvet.org/vet-list/?bbox={}&zip=30310"


def show(store, clock, *urls):
    """One snapshot: tab t0 shows urls[0], t1 shows urls[1] …"""
    return SessionSync(store, clock).apply_snapshot(
        agent(clock), [window("w", *(tab(f"t{i}", u, index=i) for i, u in enumerate(urls)))]
    )


def test_same_page_new_query_rule():
    assert same_page_new_query("url:https://a.com/map?x=1", "url:https://a.com/map?x=2")
    assert not same_page_new_query("url:https://a.com/map?x=1", "url:https://a.com/other?x=1")
    assert not same_page_new_query("yt:aaaaaaaaaaa", "yt:bbbbbbbbbbb")  # the query IS the page
    assert not same_page_new_query("url:https://a.com/x", "url:https://b.com/x")


def test_panning_a_map_leaves_one_item(store, clock):
    for n in range(12):
        clock.advance(seconds=20)
        show(store, clock, MAP.format(n))
    keys = [i.key for i in store.items.iter_all() if "vet-list" in i.key]
    assert keys == [f"url:{MAP.format(11)}"]


def test_kept_when_not_churn(store, clock):
    yt = "https://www.youtube.com/watch?v={}"
    show(store, clock, yt.format("aaaaaaaaaaa"))
    show(store, clock, yt.format("bbbbbbbbbbb"))  # a different video
    show(store, clock, "https://a.com/one?x=1")
    show(store, clock, "https://a.com/two?x=1")  # a different page
    keys = {i.key for i in store.items.iter_all()}
    assert {"yt:aaaaaaaaaaa", "url:https://a.com/one?x=1"} <= keys


def test_curated_old_or_still_open_previous_addresses_stay(store, clock):
    show(store, clock, MAP.format("tagged"))
    CurationService(store, clock).edit_item(
        f"url:{MAP.format('tagged')}", ItemEdit(add_tags=("keep",))
    )
    show(store, clock, MAP.format("after-tagged"))
    assert store.items.get(f"url:{MAP.format('tagged')}") is not None

    show(store, clock, MAP.format("old"))
    clock.advance(minutes=11)
    show(store, clock, MAP.format("after-old"))
    assert store.items.get(f"url:{MAP.format('old')}") is not None

    show(store, clock, MAP.format("twice"), MAP.format("twice"))  # open in two tabs
    report = show(store, clock, MAP.format("moved"), MAP.format("twice"))
    assert store.items.get(f"url:{MAP.format('twice')}") is not None and report.churned == 0
