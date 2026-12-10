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
