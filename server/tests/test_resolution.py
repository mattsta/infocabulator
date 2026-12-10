import asyncio

import httpx
from conftest import agent, tab, window

from infocabulator.domain.models import Resolution, TitleSource
from infocabulator.resolution.pages import PageTitleResolver, extract_title
from infocabulator.resolution.throttle import HostThrottle
from infocabulator.resolution.worker import MAX_ATTEMPTS, ResolutionWorker
from infocabulator.resolution.youtube import YouTubeOEmbedResolver
from infocabulator.resolution.youtube_api import YouTubeDataApiResolver
from infocabulator.resolution.youtube_page import YouTubeWatchPageResolver, parse_watch_page
from infocabulator.services.session_sync import SessionSync

YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
KEY = "yt:dQw4w9WgXcQ"
WATCH_HTML = (
    "<html><head><title>Ignored - YouTube</title></head><body><script>"
    'var ytInitialPlayerResponse = {"videoDetails":{"videoId":"dQw4w9WgXcQ",'
    '"title":"Some \\"Quoted\\" Video","lengthSeconds":"213","author":"Rick Astley"},'
    '"microformat":{"playerMicroformatRenderer":{"publishDate":"2009-10-24T23:57:33-07:00"}}};'
    'var ytInitialData = {"videoId":"zzzzzzzzzzz","lengthSeconds":"999"};</script>'
)


def make_worker(store, clock, handler, *, pages=True, api_key=None):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    throttle = HostThrottle(0)
    resolvers = [
        *([YouTubeDataApiResolver(client, throttle, api_key)] if api_key else []),
        YouTubeOEmbedResolver(client, throttle),
        YouTubeWatchPageResolver(client, throttle),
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


def oembed_and_page(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/watch":
        return httpx.Response(200, text=WATCH_HTML)
    return oembed_ok(request)


def test_oembed_resolves_unloaded_video(store, clock):
    seed(store, clock)
    asyncio.run(make_worker(store, clock, oembed_and_page).run_once())
    item = store.items.get(KEY)
    assert item.title == "Never Gonna Give You Up"
    assert item.channel == "Rick Astley"
    assert item.title_source is TitleSource.OEMBED
    assert item.duration_sec == 213  # filled in by the watch page; oEmbed has no duration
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


def test_embedding_disabled_falls_back_to_watch_page(store, clock):
    seed(store, clock)

    def handler(request):
        if request.url.path == "/oembed":
            return httpx.Response(401)
        return httpx.Response(200, text=WATCH_HTML)

    asyncio.run(make_worker(store, clock, handler).run_once())
    item = store.items.get(KEY)
    assert (item.title, item.channel, item.duration_sec, item.resolution) == (
        'Some "Quoted" Video',
        "Rick Astley",
        213,
        Resolution.RESOLVED,
    )
    assert item.published_at.year == 2009


def test_watch_page_parser_ignores_other_videos():
    html = WATCH_HTML.replace("dQw4w9WgXcQ", "otherVideo1")
    assert parse_watch_page(html, "dQw4w9WgXcQ") is None


def test_data_api_resolves_everything_in_one_call(store, clock):
    seed(store, clock)
    calls = []

    def handler(request):
        calls.append(request.url.host)
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "snippet": {
                            "title": "API title",
                            "channelTitle": "Rick Astley",
                            "publishedAt": "2009-10-25T06:57:33Z",
                            "thumbnails": {"medium": {"url": "m.jpg"}},
                        },
                        "contentDetails": {"duration": "PT3M33S"},
                    }
                ]
            },
        )

    asyncio.run(make_worker(store, clock, handler, api_key="k").run_once())
    item = store.items.get(KEY)
    assert (item.title, item.duration_sec, item.thumbnail_url) == ("API title", 213, "m.jpg")
    assert item.title_source is TitleSource.YOUTUBE_API
    assert calls == ["www.googleapis.com"], "chain stops once the item is complete"


def test_data_api_empty_result_means_gone(store, clock):
    seed(store, clock)
    asyncio.run(
        make_worker(
            store, clock, lambda r: httpx.Response(200, json={"items": []}), api_key="k"
        ).run_once()
    )
    assert store.items.get(KEY).resolution is Resolution.UNAVAILABLE


def test_restart_requeues_pending_items_without_jobs(store, clock):
    seed(store, clock)
    store.jobs.complete(store.jobs.due(clock(), 10)[0])
    assert store.jobs.enqueue_missing(clock()) == 1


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
    asyncio.run(make_worker(store, clock, oembed_and_page).run_once())
    SessionSync(store, clock).apply_snapshot(
        agent(clock), [window("w1", tab("t1", YT, "Previous video during SPA nav - YouTube"))]
    )
    assert store.items.get(KEY).title == "Never Gonna Give You Up"


def test_download_does_not_stop_at_early_upload_date_block():
    """Regression: real watch pages carry a JSON-LD "uploadDate" ~50 KB *before* the player data."""
    from infocabulator.resolution.youtube_page import _has_player_data

    early = bytearray(b'<script type="application/ld+json">{"uploadDate":"2009-10-24"}</script>')
    assert not _has_player_data(early, "dQw4w9WgXcQ")
    full = early + WATCH_HTML.encode() + b" " * 7000
    assert _has_player_data(full, "dQw4w9WgXcQ")
