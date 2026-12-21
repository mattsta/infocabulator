from datetime import UTC, datetime

import pytest
from conftest import agent, window

from infocabulator.api.columns import DEFAULT_COLUMNS, parse_columns
from infocabulator.domain.models import ItemStatus, ObservedTab
from infocabulator.domain.query import parse_query
from infocabulator.domain.time import from_epoch_ms
from infocabulator.services.curation import CurationService, ItemEdit
from infocabulator.services.explore import Dimension, ExploreService
from infocabulator.services.playback import PageObservation, PlaybackTracker
from infocabulator.services.search import SearchService
from infocabulator.services.session_sync import SessionSync


def ms(day: int) -> float:
    return datetime(2026, 12, day, tzinfo=UTC).timestamp() * 1000


@pytest.fixture
def library(store, clock):
    """Three items added on different days, with lengths, tags and access times."""
    sync = SessionSync(store, clock)
    urls = [
        ("a", "https://docs.example.com/guide/x", "Alpha guide", ms(9)),
        ("b", "https://www.youtube.com/watch?v=aaaaaaaaaaa", "Bravo video", ms(1)),
        ("c", "https://blog.example.co.uk/post", "Charlie post", None),
    ]
    tabs = [
        ObservedTab(
            tab_uid=uid, index=n, url=url, title=title, last_accessed=from_epoch_ms(accessed)
        )
        for n, (uid, url, title, accessed) in enumerate(urls)
    ]
    for t in tabs:  # add one per day so "added" differs
        sync.apply_snapshot(agent(clock), [window("w1", *tabs[: tabs.index(t) + 1])])
        clock.advance(days=1)
    yt = "yt:aaaaaaaaaaa"
    PlaybackTracker(store, clock).observe(
        PageObservation(url=urls[1][1], channel="Chan", duration_sec=600, position_sec=150)
    )
    cur = CurationService(store, clock)
    cur.edit_item(yt, ItemEdit(status=ItemStatus.QUEUED, priority=3, add_tags=("learn/rust",)))
    cur.edit_item("url:https://docs.example.com/guide/x", ItemEdit(add_tags=("learn/go",)))
    return store


def titles(store, q):
    return [h.item.display_title for h in SearchService(store).search(q)]


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("sort:+added", ["Alpha guide", "Bravo video", "Charlie post"]),
        ("sort:added", ["Charlie post", "Bravo video", "Alpha guide"]),
        ("sort:title", ["Alpha guide", "Bravo video", "Charlie post"]),
        ("sort:-title", ["Charlie post", "Bravo video", "Alpha guide"]),
        ("sort:accessed", ["Alpha guide", "Bravo video", "Charlie post"]),  # null last
        ("sort:+accessed", ["Bravo video", "Alpha guide", "Charlie post"]),  # null still last
        ("sort:priority", ["Bravo video", "Charlie post", "Alpha guide"]),
        ("sort:progress", ["Bravo video", "Charlie post", "Alpha guide"]),
        ("sort:site", ["Charlie post", "Alpha guide", "Bravo video"]),
    ],
)
def test_every_sort_field(library, q, expected):
    got = titles(library, q)
    assert got[0] == expected[0] and got[-1] == expected[-1]


def test_site_filter_includes_subdomains_and_ignores_www(library):
    assert titles(library, "site:example.com") == ["Alpha guide"]
    assert titles(library, "site:youtube.com") == ["Bravo video"]
    assert titles(library, "site:example.co.uk") == ["Charlie post"]


def test_page_counts_and_offsets(library):
    search = SearchService(library)
    page = search.page(parse_query("sort:+added"), limit=2)
    assert (page.total, len(page.hits), page.has_more) == (3, 2, True)
    rest = search.page(parse_query("sort:+added"), limit=2, offset=2)
    assert [h.item.display_title for h in rest.hits] == ["Charlie post"] and not rest.has_more


def test_last_accessed_comes_from_tabs(library):
    (hit,) = SearchService(library).search("alpha")
    assert hit.last_accessed == datetime(2026, 12, 9, tzinfo=UTC)


def test_parse_columns():
    assert parse_columns("added,bogus,thumb") == ("thumb", "title", "added")
    assert parse_columns(["length", "where,tags"]) == ("title", "tags", "length", "where")
    assert parse_columns("") == ()
    assert "title" in DEFAULT_COLUMNS


def test_explore_dimensions(library):
    explore = ExploreService(SearchService(library))
    tags = explore.tree(parse_query(""), Dimension.TAG).root
    assert set(tags.children) == {"learn", "(untagged)"}
    assert tags.children["learn"].count == 2
    assert set(tags.children["learn"].children) == {"rust", "go"}

    sites = explore.tree(parse_query(""), Dimension.SITE).root
    assert set(sites.children) == {"example.com", "youtube.com", "example.co.uk"}
    assert list(sites.children["youtube.com"].children) == ["Chan"]
    docs = sites.children["example.com"].children["docs.example.com"]
    assert list(docs.children) == ["/guide"]
    assert sites.children["youtube.com"].total_duration == 600

    added = explore.tree(parse_query(""), Dimension.ADDED).root
    assert list(added.children) == ["2026"] and added.children["2026"].count == 3

    status = explore.tree(parse_query(""), Dimension.STATUS).root
    assert status.children["queued"].children["p3"].count == 1

    windows = explore.tree(parse_query("is:open"), Dimension.WINDOW).root
    assert windows.count == 3


def test_multi_tag_item_counts_once_at_shared_ancestor(library, clock):
    CurationService(library, clock).edit_item("yt:aaaaaaaaaaa", ItemEdit(add_tags=("learn/go",)))
    root = ExploreService(SearchService(library)).tree(parse_query(""), Dimension.TAG).root
    assert root.children["learn"].count == 2  # not 3


@pytest.mark.parametrize(
    ("host", "base"),
    [
        ("127.0.0.1", "127.0.0.1"),
        ("192.168.1.20", "192.168.1.20"),
        ("::1", "::1"),
        ("localhost", "localhost"),
        ("docs.example.com", "example.com"),
        ("blog.example.co.uk", "example.co.uk"),
        ("user.github.io", "user.github.io"),
    ],
)
def test_base_domain_keeps_ip_addresses_whole(host, base):
    from infocabulator.services.explore import _base_domain

    assert _base_domain(host) == base


def test_site_tree_for_local_addresses(store, clock):
    SessionSync(store, clock).apply_snapshot(
        agent(clock),
        [
            window(
                "w",
                ObservedTab("t1", 0, "http://127.0.0.1:9000/ui/tags", "Tags"),
                ObservedTab("t2", 1, "http://[::1]:8000/x", "v6"),
            )
        ],
    )
    root = ExploreService(SearchService(store)).tree(parse_query(""), Dimension.SITE).root
    assert set(root.children) == {"127.0.0.1", "::1"}
    assert list(root.children["127.0.0.1"].children) == ["/ui"]  # another local app, not ours


def test_ago_wording():
    from datetime import timedelta

    from infocabulator.api.routes_ui import format_ago, format_ago_text

    now = datetime.now(UTC)
    assert format_ago_text(now) == "just now" and format_ago(now) == "now"
    assert format_ago_text(now - timedelta(days=3)) == "3d ago"
    assert format_ago_text(None) == "never"


def test_explore_lists_every_item_in_a_branch(client, container, clock):
    """No "… N more": branches are collapsible, so every member is listed."""
    tabs = [ObservedTab(f"t{i}", i, f"https://big.example/{i}", f"Page {i}") for i in range(60)]
    SessionSync(container.store, container.clock).apply_snapshot(
        agent(container.clock), [window("w", *tabs)]
    )
    client.cookies.set("infocab_token", container.auth.token)
    html = client.get("/ui/explore", params={"by": "site"}).text
    assert "more</li>" not in html and "Page 59" in html and "Page 0" in html
