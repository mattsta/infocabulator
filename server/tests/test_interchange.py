import json

from conftest import agent, tab, window

from infocabulator.domain.models import ItemStatus
from infocabulator.interchange.archive import Archive
from infocabulator.interchange.exporter import build_archive
from infocabulator.interchange.importer import ImportMode, import_archive
from infocabulator.services.session_sync import SessionSync
from infocabulator.storage import Store


def seeded(clock):
    store = Store.open(":memory:")
    SessionSync(store, clock).apply_snapshot(
        agent(clock),
        [
            window(
                "w1",
                tab("t1", "https://example.com/a", "Alpha"),
                tab("t2", "https://youtu.be/dQw4w9WgXcQ", "Song - YouTube", index=1),
            )
        ],
    )
    store.tags.add_to_item("url:https://example.com/a", ["learn/rust"], clock())
    return store


def test_round_trip_into_empty_store(clock):
    source = seeded(clock)
    archive = build_archive(source, clock)
    text = archive.model_dump_json()

    target = Store.open(":memory:")
    report = import_archive(target, Archive.model_validate_json(text), clock=clock)
    assert (report.items_created, report.windows, report.tabs) == (2, 1, 2)

    again = build_archive(target, clock)
    assert [i.model_dump() for i in again.items] == [i.model_dump() for i in archive.items]
    assert {t.path for t in again.tags} == {"learn", "learn/rust"}
    (agent_out,) = again.agents
    (win,) = agent_out.windows
    assert not win.is_open, "imported layouts are never 'open' here"
    assert [t.item_key for t in win.tabs] == [t.item_key for t in archive.agents[0].windows[0].tabs]


def test_merge_keeps_newer_curation_and_unions_tags(clock):
    store = seeded(clock)
    archive = build_archive(store, clock)
    clock.advance(hours=1)
    edited = archive.model_copy(deep=True)
    for item in edited.items:
        if item.key == "url:https://example.com/a":
            item.status = ItemStatus.DONE
            item.tags = ["music"]
            item.updated_at = clock()

    report = import_archive(store, edited, ImportMode.MERGE, clock)
    assert report.items_merged == 2
    hit = store.items.get("url:https://example.com/a")
    assert hit.status is ItemStatus.DONE
    assert store.tags.tags_for([hit.key])[hit.key] == ("learn/rust", "music")


def test_replace_mode_wipes_first(clock):
    store = seeded(clock)
    empty = build_archive(Store.open(":memory:"), clock)
    import_archive(store, empty, ImportMode.REPLACE, clock)
    assert store.items.count() == 0


def test_unknown_fields_are_ignored_and_format_is_checked(clock):
    payload = json.loads(build_archive(seeded(clock), clock).model_dump_json())
    payload["future_field"] = {"x": 1}
    payload["items"][0]["future_item_field"] = 1
    Archive.model_validate(payload)
    payload["format"] = "something.else"
    try:
        Archive.model_validate(payload)
    except ValueError:
        pass
    else:
        raise AssertionError("wrong format must be rejected")


def test_machine_provenance_survives_export_import(clock):
    from infocabulator.domain.models import Agent

    store = Store.open(":memory:")
    SessionSync(store, clock).apply_snapshot(
        Agent("ag", clock(), browser="Firefox", machine="Studio Mac", platform="mac/aarch64"),
        [window("w", tab("t", "https://example.com/"))],
    )
    target = Store.open(":memory:")
    import_archive(target, build_archive(store, clock), clock=clock)
    agent = target.sessions.agent("ag")
    assert (agent.machine, agent.platform) == ("Studio Mac", "mac/aarch64")
