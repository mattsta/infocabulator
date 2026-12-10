from dataclasses import replace

from infocabulator.domain.identity import identify
from infocabulator.domain.models import Item, ItemStatus, Resolution, TitleSource


def video(clock):
    return Item.discovered(identify("https://youtu.be/dQw4w9WgXcQ"), clock())


def test_lower_rank_title_never_overwrites_higher(clock):
    item = video(clock).offer_title("Official", TitleSource.OEMBED, clock())
    assert item.offer_title("stale live title", TitleSource.LIVE_TAB, clock()).title == "Official"


def test_equal_rank_refreshes(clock):
    item = video(clock).offer_title("old", TitleSource.LIVE_TAB, clock())
    assert item.offer_title("new", TitleSource.LIVE_TAB, clock()).title == "new"


def test_unchanged_offer_returns_same_object(clock):
    item = video(clock).offer_title("t", TitleSource.LIVE_TAB, clock())
    assert item.offer_title("t", TitleSource.LIVE_TAB, clock()) is item


def test_video_needs_channel_and_duration_to_be_complete(clock):
    item = video(clock).offer_title("t", TitleSource.LIVE_TAB, clock())
    assert item.needs_resolution and item.resolution is Resolution.PENDING
    item = item.apply_metadata(clock(), channel="Rick")
    assert item.needs_resolution
    item = item.apply_metadata(clock(), duration_sec=213)
    assert item.resolution is Resolution.RESOLVED and not item.needs_resolution


def test_playback_position_is_resume_point_and_clamped(clock):
    item = video(clock).apply_metadata(clock(), duration_sec=100)
    assert item.record_playback(40.7, clock()).progress_sec == 40
    assert item.record_playback(400, clock()).progress_sec == 100
    watched = item.record_playback(80, clock())
    assert watched.record_playback(10, clock()).progress_sec == 10  # rewinding moves it back
    assert (watched.progress_ratio, watched.remaining_sec) == (0.8, 20)


def test_url_offset_only_seeds_unknown_progress(clock):
    item = video(clock)
    assert item.seed_progress(90, clock()).progress_sec == 90
    known = item.record_playback(10, clock())
    assert known.seed_progress(90, clock()).progress_sec == 10


def test_page_is_complete_with_title(clock):
    page = Item.discovered(identify("https://example.com"), clock())
    assert page.offer_title("Example", TitleSource.PAGE, clock()).resolution is Resolution.RESOLVED


def test_merge_prefers_newer_curation_and_unions_tags(clock):
    mine = replace(video(clock), tags=("a",), status=ItemStatus.QUEUED)
    clock.advance(hours=1)
    theirs = replace(
        video(clock),
        updated_at=clock(),
        tags=("b",),
        status=ItemStatus.DONE,
        title="Official",
        title_source=TitleSource.OEMBED,
        channel="Rick",
        progress_sec=30,
    )
    merged = mine.merged_with(theirs)
    assert merged.status is ItemStatus.DONE
    assert merged.tags == ("a", "b")
    assert (merged.title, merged.channel, merged.progress_sec) == ("Official", "Rick", 30)
