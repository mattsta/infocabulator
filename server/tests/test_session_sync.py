from conftest import agent, tab, window

from infocabulator.domain.models import Resolution, TitleSource
from infocabulator.services.session_sync import SessionSync

YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def test_snapshot_creates_items_placements_and_jobs(store, clock):
    woke = []
    sync = SessionSync(store, clock, on_jobs_queued=lambda: woke.append(1))
    report = sync.apply_snapshot(
        agent(clock),
        [
            window(
                "w1",
                tab("t1", YT, YT, discarded=True),  # restored tab: title is the URL
                tab("t2", "https://example.com/a", "Example A", index=1),
            )
        ],
    )
    assert (report.tabs, report.new_items, report.queued_jobs) == (2, 2, 1)
    assert woke

    video = store.items.get("yt:dQw4w9WgXcQ")
    assert video.title is None and video.resolution is Resolution.PENDING
    page = store.items.get("url:https://example.com/a")
    assert page.title == "Example A" and page.resolution is Resolution.RESOLVED
    assert store.jobs.pending_count() == 1


def test_discarded_tab_titles_rank_as_session(store, clock):
    sync = SessionSync(store, clock)
    sync.apply_snapshot(
        agent(clock), [window("w1", tab("t1", YT, "(2) Song - YouTube", discarded=True))]
    )
    item = store.items.get("yt:dQw4w9WgXcQ")
    assert (item.title, item.title_source) == ("Song", TitleSource.SESSION)


def test_closed_window_keeps_last_layout(store, clock):
    sync = SessionSync(store, clock)
    sync.apply_snapshot(
        agent(clock),
        [window("w1", tab("t1", YT)), window("w2", tab("t2", "https://example.com/"))],
    )
    clock.advance(minutes=5)
    sync.apply_snapshot(agent(clock), [window("w1", tab("t1", YT))])

    windows = {w.window_uid: w for w in store.sessions.windows("agent-1")}
    assert windows["w1"].is_open and not windows["w2"].is_open
    assert [p.tab_uid for p in store.sessions.placements_in_window("agent-1", "w2")] == ["t2"]
    assert store.sessions.open_tab_count() == 1


def test_tab_moved_between_windows(store, clock):
    sync = SessionSync(store, clock)
    sync.apply_snapshot(agent(clock), [window("w1", tab("t1", YT)), window("w2")])
    sync.apply_snapshot(agent(clock), [window("w1"), window("w2", tab("t1", YT))])
    assert store.sessions.placements_in_window("agent-1", "w1") == []
    assert len(store.sessions.placements_in_window("agent-1", "w2")) == 1


def test_duplicate_tabs_share_one_item(store, clock):
    sync = SessionSync(store, clock)
    report = sync.apply_snapshot(
        agent(clock), [window("w1", tab("t1", YT), tab("t2", YT + "&t=30", index=1))]
    )
    assert report.new_items == 1
    assert len(store.sessions.placements_for_items(["yt:dQw4w9WgXcQ"])["yt:dQw4w9WgXcQ"]) == 2


def test_resync_without_changes_saves_nothing(store, clock):
    sync = SessionSync(store, clock)
    snap = [window("w1", tab("t1", "https://example.com/", "Example"))]
    sync.apply_snapshot(agent(clock), snap)
    report = sync.apply_snapshot(agent(clock), snap)
    assert (report.new_items, report.updated_items, report.queued_jobs) == (0, 0, 0)
