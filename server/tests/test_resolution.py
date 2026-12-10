import asyncio

import httpx
from conftest import agent, tab, window

from infocabulator.domain.models import Resolution, TitleSource
from infocabulator.resolution.pages import PageTitleResolver, extract_title
from infocabulator.resolution.throttle import HostThrottle
from infocabulator.resolution.worker import MAX_ATTEMPTS, ResolutionWorker
from infocabulator.resolution.youtube import YouTubeOEmbedResolver
from infocabulator.services.session_sync import SessionSync

YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
KEY = "yt:dQw4w9WgXcQ"


def make_worker(store, clock, handler, *, pages=True):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    throttle = HostThrottle(0)
    resolvers = [
        YouTubeOEmbedResolver(client, throttle),
        PageTitleResolver(client, throttle, enabled=pages),
    ]
    return ResolutionWorker(store, resolvers, clock)


def seed(store, clock, url=YT):
    SessionSync(store, clock).apply_snapshot(
        agent(clock), [window("w1", tab("t1", url, url, discarded=True))]
    )


def oembed_ok(request: httpx.Request) -> httpx.Response:
    assert request.url.path == "/oembed"
    return httpx.Response(
        200,
        json={
            "title": "Never Gonna Give You Up",
            "author_name": "Rick Astley",
            "thumbnail_url": "t.jpg",
        },
    )


def test_oembed_resolves_unloaded_video(store, clock):
    seed(store, clock)
    asyncio.run(make_worker(store, clock, oembed_ok).run_once())
    item = store.items.get(KEY)
    assert item.title == "Never Gonna Give You Up"
    assert item.channel == "Rick Astley"
    assert item.title_source is TitleSource.OEMBED
    assert item.resolution is Resolution.RESOLVED
    assert store.jobs.pending_count() == 0


def test_deleted_video_is_marked_unavailable(store, clock):
    seed(store, clock)
    asyncio.run(make_worker(store, clock, lambda r: httpx.Response(404)).run_once())
    assert store.items.get(KEY).resolution is Resolution.UNAVAILABLE
    assert store.jobs.pending_count() == 0


def test_transient_failure_backs_off_then_gives_up(store, clock):
    seed(store, clock)
    worker = make_worker(store, clock, lambda r: httpx.Response(503))
    for _ in range(MAX_ATTEMPTS):
        assert asyncio.run(worker.run_once()) == 1
        assert asyncio.run(worker.run_once()) == 0  # not due yet: backoff applied
        clock.advance(hours=7)
    assert store.items.get(KEY).resolution is Resolution.FAILED
    assert store.jobs.pending_count() == 0


def test_embedding_disabled_falls_back_to_page_title(store, clock):
    seed(store, clock)

    def handler(request):
        if request.url.path == "/oembed":
            return httpx.Response(401)
        html = "<html><head><title>(1) Some Video - YouTube</title></head><body>"
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    asyncio.run(make_worker(store, clock, handler).run_once())
    item = store.items.get(KEY)
    assert (item.title, item.title_source, item.resolution) == (
        "Some Video",
        TitleSource.PAGE,
        Resolution.RESOLVED,
    )


def test_generic_page_title(store, clock):
    seed(store, clock, "https://example.com/post")

    def handler(request):
        return httpx.Response(
            200,
            text="<head><meta property='og:title' content='OG'><title>A &amp; B</title></head>",
            headers={"content-type": "text/html; charset=utf-8"},
        )

    asyncio.run(make_worker(store, clock, handler).run_once())
    assert store.items.get("url:https://example.com/post").title == "A & B"


def test_extract_title_falls_back_to_og():
    assert extract_title("<head><meta name='twitter:title' content=' T '></head>") == "T"
    assert extract_title("<p>no head</p>") is None


def test_live_tab_cannot_downgrade_oembed_title(store, clock):
    seed(store, clock)
    asyncio.run(make_worker(store, clock, oembed_ok).run_once())
    SessionSync(store, clock).apply_snapshot(
        agent(clock), [window("w1", tab("t1", YT, "Previous video during SPA nav - YouTube"))]
    )
    assert store.items.get(KEY).title == "Never Gonna Give You Up"
