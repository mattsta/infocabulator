"""M3.2 — browser ground-truth dates: tab opened (stamp) and last viewed (lastAccessed)."""

from datetime import UTC, datetime, timedelta

import pytest
from conftest import agent, window

from infocabulator.domain.models import ObservedTab
from infocabulator.domain.query import parse_query
from infocabulator.interchange.exporter import build_archive
from infocabulator.interchange.importer import import_archive
from infocabulator.services.explore import UNKNOWN_DATE, Dimension, ExploreService
from infocabulator.services.search import SearchService
from infocabulator.services.session_sync import SessionSync
from infocabulator.storage import Store

NOW = datetime.now(UTC).replace(microsecond=0)


def tab(uid, url, *, opened=None, viewed=None, index=0):
    return ObservedTab(
        uid, index, url, url.rsplit("/", 1)[-1], last_accessed=viewed, created_at=opened
    )


@pytest.fixture
def library(store, clock):
    SessionSync(store, clock).apply_snapshot(
        agent(clock),
        [
            window(
                "w",
                tab(
                    "a",
                    "https://ex.com/fresh",
                    opened=NOW - timedelta(days=1),
                    viewed=NOW - timedelta(hours=1),
                ),
                tab(
                    "b",
                    "https://ex.com/old",
                    opened=NOW - timedelta(days=200),
                    viewed=NOW - timedelta(days=100),
                    index=1,
                ),
                tab("c", "https://ex.com/legacy", viewed=NOW - timedelta(days=40), index=2),
            )
        ],
    )
    return store


def keys(store, q):
    return [h.item.key.rsplit("/", 1)[-1] for h in SearchService(store).search(q)]


def test_times_are_kept_on_the_item_and_survive_closing(library, clock):
    item = library.items.get("url:https://ex.com/old")
    assert item.first_opened_at == NOW - timedelta(days=200)
    assert item.last_viewed_at == NOW - timedelta(days=100)
    SessionSync(library, clock).apply_snapshot(agent(clock), [window("w")])  # all closed
    assert library.items.get("url:https://ex.com/old").last_viewed_at == NOW - timedelta(days=100)


def test_earliest_open_and_latest_view_win(library, clock):
    SessionSync(library, clock).apply_snapshot(
        agent(clock),
        [window("w", tab("b2", "https://ex.com/old", opened=NOW, viewed=NOW))],
    )
    item = library.items.get("url:https://ex.com/old")
    assert item.first_opened_at == NOW - timedelta(days=200) and item.last_viewed_at == NOW


def test_viewing_does_not_count_as_an_update(library, clock):
    before = library.items.get("url:https://ex.com/old").updated_at
    clock.advance(hours=1)
    SessionSync(library, clock).apply_snapshot(
        agent(clock), [window("w", tab("b", "https://ex.com/old", viewed=NOW))]
    )
    assert library.items.get("url:https://ex.com/old").updated_at == before


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("opened:7d", ["fresh"]),
        ("opened:>30d", ["old"]),  # legacy tab has no open stamp → excluded
        ("viewed:7d", ["fresh"]),
        ("viewed:>30d sort:+viewed", ["old", "legacy"]),
        ("idle:30d sort:+viewed", ["old", "legacy"]),
        ("sort:opened", ["fresh", "old", "legacy"]),  # unknown last
        ("sort:+opened", ["old", "fresh", "legacy"]),  # unknown still last
    ],
)
def test_date_filters_and_sorts(library, q, expected):
    assert keys(library, q) == expected


def test_explore_by_opened_and_viewed(library):
    explore = ExploreService(SearchService(library))
    opened = explore.tree(parse_query(""), Dimension.OPENED).root
    assert list(opened.sorted_children)[-1].name == UNKNOWN_DATE
    years = [n.name for n in opened.sorted_children if n.name != UNKNOWN_DATE]
    assert years == sorted(years, reverse=True), "newest first"
    viewed = explore.tree(parse_query(""), Dimension.VIEWED).root
    assert viewed.count == 3 and UNKNOWN_DATE not in viewed.children


def test_times_survive_export_import(library, clock):
    target = Store.open(":memory:")
    import_archive(target, build_archive(library, clock), clock=clock)
    item = target.items.get("url:https://ex.com/old")
    assert item.first_opened_at == NOW - timedelta(days=200)


def test_snapshot_created_at_over_the_wire(client, container):
    import json

    from conftest import HELLO, auth, barrier

    stamp = (NOW - timedelta(days=3)).timestamp() * 1000
    with client.websocket_connect(f"/ws?token={container.auth.token}") as ws:
        ws.send_text(json.dumps(HELLO))
        ws.receive_text()
        ws.send_text(
            json.dumps(
                {
                    "type": "snapshot",
                    "windows": [
                        {
                            "window_uid": "w",
                            "tabs": [
                                {
                                    "tab_uid": "t",
                                    "index": 0,
                                    "url": "https://ex.com/x",
                                    "title": "X",
                                    "created_at": stamp,
                                    "last_accessed": stamp,
                                }
                            ],
                        }
                    ],
                }
            )
        )
        barrier(ws)
    hit = client.get("/api/search", params={"q": "opened:7d"}, headers=auth(container)).json()
    assert [h["item"]["key"] for h in hit] == ["url:https://ex.com/x"]


def test_live_regions_and_date_columns_render(client, container):
    SessionSync(container.store, container.clock).apply_snapshot(
        agent(container.clock), [window("w", tab("t", "https://ex.com/y", opened=NOW))]
    )
    client.cookies.set("infocab_token", container.auth.token)
    html = client.get("/ui", params={"c": ["opened", "accessed", "added"]}).text
    assert 'data-live="#results"' in html and 'id="results"' in html
    assert 'class="col-opened' in html and "stamped by the extension" in html
    html = client.get("/ui/explore", params={"by": "opened"}).text
    assert 'data-live="#tree-region"' in html and 'id="tree-region"' in html
    assert "Tab opened (browser stamp)" in html
