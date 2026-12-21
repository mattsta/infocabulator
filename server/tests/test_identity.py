import pytest

from infocabulator.domain.identity import ItemKind, identify

VID = "dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "url",
    [
        f"https://www.youtube.com/watch?v={VID}",
        f"https://youtube.com/watch?v={VID}&t=42s&list=PL123&si=abc",
        f"https://m.youtube.com/watch?feature=share&v={VID}",
        f"https://youtu.be/{VID}?si=xyz",
        f"https://www.youtube.com/shorts/{VID}",
        f"https://www.youtube.com/live/{VID}?feature=shared",
        f"https://www.youtube-nocookie.com/embed/{VID}",
        f"https://music.youtube.com/watch?v={VID}",
    ],
)
def test_youtube_video_forms_collapse_to_one_key(url):
    ident = identify(url)
    assert ident.key == f"yt:{VID}"
    assert ident.kind is ItemKind.VIDEO
    assert ident.canonical_url == f"https://www.youtube.com/watch?v={VID}"


def test_playlist():
    ident = identify("https://www.youtube.com/playlist?list=PLabc123")
    assert (ident.key, ident.kind) == ("ytpl:PLabc123", ItemKind.PLAYLIST)


def test_invalid_video_id_is_a_page():
    assert identify("https://www.youtube.com/watch?v=short").kind is ItemKind.PAGE


def test_page_normalization_drops_tracking_and_fragment_and_sorts_query():
    a = identify("https://Example.com:443/a?b=2&utm_source=x&a=1&fbclid=zz#section")
    b = identify("https://example.com/a?a=1&b=2")
    assert a.key == b.key == "url:https://example.com/a?a=1&b=2"


def test_meaningful_query_params_are_kept():
    assert identify("https://ex.com/p?id=1").key != identify("https://ex.com/p?id=2").key


def test_hash_routes_are_kept():
    assert identify("https://app.ex.com/#/inbox").key.endswith("#/inbox")


@pytest.mark.parametrize("url", ["about:newtab", "moz-extension://abc/page.html", "file:///x", ""])
def test_internal(url):
    assert identify(url).kind is ItemKind.INTERNAL


def test_ipv6_hosts_keep_their_brackets():
    assert identify("http://[::1]:8000/x").key == "url:http://[::1]:8000/x"
    assert identify("https://[2001:db8::1]/").canonical_url == "https://[2001:db8::1]/"


def test_this_servers_own_pages_are_internal():
    """Regression: dashboard tabs (/ui?q=…) became library items and polluted topics."""
    from infocabulator.domain.identity import is_own_server, set_own_ports

    set_own_ports({8737})
    for url in (
        "http://127.0.0.1:8737/ui/discover",
        "http://localhost:8737/ui?q=x",
        "http://[::1]:8737/api/status",
    ):
        assert identify(url).kind is ItemKind.INTERNAL, url
    # other local apps and other ports stay ordinary pages
    assert identify("http://127.0.0.1:8000/reference/").kind is ItemKind.PAGE
    assert not is_own_server("http://example.com:8737/ui")


def test_existing_dashboard_items_are_reclassified_at_startup(tmp_path):
    from infocabulator.config import Settings
    from infocabulator.container import Container
    from infocabulator.storage import Store

    store = Store.open(tmp_path / "infocab.sqlite3")
    store.db.execute(
        "INSERT INTO items (key, kind, url, added_at, updated_at) "
        "VALUES ('url:http://127.0.0.1:8737/ui?q=a', 'page', 'http://127.0.0.1:8737/ui?q=a', "
        "'2026-12-01T00:00:00+00:00', '2026-12-01T00:00:00+00:00')"
    )
    store.close()
    container = Container.build(Settings(data_dir=tmp_path, embed_profile=""))
    kind = container.store.db.scalar("SELECT kind FROM items")
    assert kind == "internal"
