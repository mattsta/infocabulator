import sqlite3

from infocabulator.storage import Store
from infocabulator.storage.migrations import MIGRATIONS


def test_v1_database_upgrades_and_keeps_resolved_videos_resolved(tmp_path):
    path = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(path)
    conn.executescript(MIGRATIONS[0] + "\nPRAGMA user_version = 1;")
    conn.execute(
        "INSERT INTO items (key, kind, url, title, channel, resolution, added_at, updated_at) "
        "VALUES ('yt:dQw4w9WgXcQ', 'video', 'u', 'T', 'C', 'resolved', "
        "'2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')"
    )
    conn.commit()
    conn.close()

    store = Store.open(path)
    item = store.items.get("yt:dQw4w9WgXcQ")
    # Migration 2 re-queued it for a duration; migration 3 (ADR-0008) undoes that.
    assert item.resolution.value == "resolved" and item.published_at is None
    assert store.db.scalar("PRAGMA user_version") == len(MIGRATIONS)


def test_v5_database_gains_provenance_and_backfilled_sightings(tmp_path):
    path = tmp_path / "v5.sqlite3"
    conn = sqlite3.connect(path)
    conn.executescript(";\n".join(MIGRATIONS[:5]) + ";\nPRAGMA user_version = 5;")
    stamp = "2026-01-01T00:00:00+00:00"
    conn.executescript(
        f"""
        INSERT INTO items (key, kind, url, added_at, updated_at)
            VALUES ('url:https://a/', 'page', 'https://a/', '{stamp}', '{stamp}');
        INSERT INTO agents (agent_id, last_seen_at) VALUES ('ag', '{stamp}');
        INSERT INTO windows (agent_id, window_uid, last_seen_at) VALUES ('ag', 'w', '{stamp}');
        INSERT INTO placements (agent_id, tab_uid, window_uid, item_key, idx, url, seen_at)
            VALUES ('ag', 't', 'w', 'url:https://a/', 0, 'https://a/', '{stamp}');
        """
    )
    conn.commit()
    conn.close()

    store = Store.open(path)
    agent = store.sessions.agent("ag")
    assert agent.first_seen_at == agent.last_seen_at and agent.machine == ""
    (sighting,) = store.sessions.sightings("url:https://a/")
    assert sighting.agent.agent_id == "ag"


def test_v7_database_backfills_last_viewed_from_open_tabs(tmp_path):
    path = tmp_path / "v7.sqlite3"
    conn = sqlite3.connect(path)
    conn.executescript(";\n".join(MIGRATIONS[:7]) + ";\nPRAGMA user_version = 7;")
    stamp = "2026-01-01T00:00:00+00:00"
    conn.executescript(
        f"""
        INSERT INTO items (key, kind, url, added_at, updated_at)
            VALUES ('url:https://a/', 'page', 'https://a/', '{stamp}', '{stamp}');
        INSERT INTO agents (agent_id, last_seen_at) VALUES ('ag', '{stamp}');
        INSERT INTO windows (agent_id, window_uid, last_seen_at) VALUES ('ag', 'w', '{stamp}');
        INSERT INTO placements (agent_id, tab_uid, window_uid, item_key, idx, url, seen_at,
                                last_accessed)
            VALUES ('ag', 't', 'w', 'url:https://a/', 0, 'https://a/', '{stamp}',
                    '2026-02-02T00:00:00+00:00');
        """
    )
    conn.commit()
    conn.close()
    item = Store.open(path).items.get("url:https://a/")
    assert item.last_viewed_at.month == 2 and item.first_opened_at is None
