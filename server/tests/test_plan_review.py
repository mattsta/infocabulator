"""M6 — planner and review services and pages."""

from dataclasses import replace
from datetime import timedelta

import pytest
from conftest import agent, window

from infocabulator.domain.models import ItemStatus, ObservedTab
from infocabulator.services.curation import CurationService, ItemEdit
from infocabulator.services.planner import PlannerService
from infocabulator.services.review import ReviewService
from infocabulator.services.session_sync import SessionSync


@pytest.fixture
def backlog(store, clock):
    tabs = [ObservedTab(f"t{n}", n, f"https://ex.com/{n}", f"Item {n}") for n in range(5)]
    SessionSync(store, clock).apply_snapshot(agent(clock), [window("w", *tabs)])
    for n, minutes in enumerate([10, 20, 30, None, 45]):
        item = store.items.get(f"url:https://ex.com/{n}")
        store.items.save(
            replace(item, duration_sec=minutes * 60 if minutes else None, channel=f"chan{n % 2}")
        )
    CurationService(store, clock).edit_item(
        "url:https://ex.com/4", ItemEdit(priority=3, add_tags=("learn/x",))
    )
    return store


def test_pick_fits_and_reports_unknown_lengths(backlog, clock):
    planner = PlannerService(backlog, clock)
    result = planner.pick(50)
    assert result.pick.used <= 50 and result.unknown_items == 1
    assert result.pick.chosen[0].item.key == "url:https://ex.com/4"  # p3 wins
    planner.set_rate(2.0)
    assert planner.pick(50).pick.used <= 50
    assert planner.backlog().known_minutes == 5 + 10 + 15 + 23  # 22.5 rounds *up*


def test_week_slots_settings(backlog, clock):
    planner = PlannerService(backlog, clock)
    with pytest.raises(ValueError):
        planner.set_slots("no durations here")
    planner.set_slots("Evening 30m\nWeekend 1h")
    week = planner.week()
    assert [f.slot.label for f in week.slots] == ["Evening", "Weekend"]
    assert all(f.used <= f.slot.minutes for f in week.slots)
    stats = planner.backlog()
    assert dict(stats.by_tag)["learn"] == 45


def test_forgotten_keep_and_decide(backlog, clock):
    review = ReviewService(backlog, CurationService(backlog, clock), clock)
    assert review.forgotten()[1] == 0  # everything was just seen
    for item in list(backlog.items.iter_all()):
        backlog.items.save(
            replace(
                item,
                last_viewed_at=clock() - timedelta(days=60),
                added_at=clock() - timedelta(days=90),
            )
        )
    items, total = review.forgotten(limit=2)
    assert total == 5 and len(items) == 2
    review.keep(items[0].key)
    review.decide(items[1].key, ItemStatus.DROPPED)
    assert review.forgotten()[1] == 3


def test_habits_and_digest(backlog, clock):
    review = ReviewService(backlog, CurationService(backlog, clock), clock)
    names = {h.name: h for h in review.habits("tag")}
    assert names["learn"].saved == 1 and names["(untagged)"].saved == 4
    assert {h.name for h in review.habits("channel")} == {"chan0", "chan1"}
    digest = review.digest()
    assert len(digest.new) == 5 and digest.finished == []


def test_plan_and_review_pages(client, container):
    tabs = [ObservedTab("t", 0, "https://ex.com/v", "Video")]
    SessionSync(container.store, container.clock).apply_snapshot(
        agent(container.clock), [window("w", *tabs)]
    )
    item = container.store.items.get("url:https://ex.com/v")
    container.store.items.save(replace(item, duration_sec=600))
    client.cookies.set("infocab_token", container.auth.token)
    html = client.get("/ui/plan", params={"minutes": "15"}).text
    assert "Fits in 15 minutes" in html and "Video" in html and 'data-live="#plan-region"' in html
    r = client.post("/ui/plan/settings", data={"rate": "1.5", "slots": "Lunch 20m"})
    assert "Saved" in r.text and "Lunch" in r.text
    r = client.post("/ui/plan/settings", data={"rate": "1", "slots": "garbage"})
    assert "Not saved" in r.text
    html = client.get("/ui/review").text
    assert "Forgotten" in html and "This week" in html and "Saving vs getting through" in html
    r = client.post("/ui/review", data={"key": "url:https://ex.com/v", "action": "keep"})
    assert "resurface for 30 days" in r.text
    assert client.get("/ui", params={"c": ["attention", "watched"]}).status_code == 200
