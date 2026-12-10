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
