"""M9.1 — backups: consistent snapshots, rotation, before-migration, nightly, restore."""

import gzip
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from conftest import agent, tab, window

from infocabulator.config import Settings
from infocabulator.container import Container
from infocabulator.services.housekeeping import Housekeeper
from infocabulator.services.session_sync import SessionSync
from infocabulator.storage import Store
from infocabulator.storage.backups import BEFORE, BackupStore

T0 = datetime(2026, 12, 21, 3, 0, tzinfo=UTC)


def _store_with_data(tmp_path, clock):
    store = Store.open(tmp_path / "infocab.sqlite3")
    SessionSync(store, clock).apply_snapshot(
        agent(clock), [window("w", tab("t", "https://ex.com/a", "A"))]
    )
    return store


def test_snapshot_is_complete_and_restorable(tmp_path, clock):
    store = _store_with_data(tmp_path, clock)
    backups = BackupStore(tmp_path / "backups")
    b = backups.snapshot(store.db, "manual", T0)
    assert b.path.name == "infocab-20261221-030000-manual.sqlite3.gz" and b.size > 0
    raw = tmp_path / "check.sqlite3"
    raw.write_bytes(gzip.decompress(b.path.read_bytes()))
    db = sqlite3.connect(raw)
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert db.execute("SELECT count(*) FROM items").fetchone()[0] == 1
    assert not list((tmp_path / "backups").glob("tmp*")), "no half-written files left"


def test_rotation_keeps_dailies_weeklies_and_recent_befores(tmp_path, clock):
    store = _store_with_data(tmp_path, clock)
    backups = BackupStore(tmp_path / "backups")
    for day in range(60):  # one nightly a day for 60 days
        backups.snapshot(store.db, "nightly", T0 - timedelta(days=day))
    for i in range(BEFORE + 3):
        backups.snapshot(store.db, "before-expiry", T0 - timedelta(hours=i + 1))
    backups.rotate(T0)
    kept = backups.all()
    regular = [b for b in kept if not b.is_before]
    assert len([b for b in kept if b.is_before]) == BEFORE
    assert len(regular) == 7 + 4  # 7 daily + 4 weekly
    assert regular[0].taken_at == T0


def test_migrating_an_existing_database_backs_it_up_first(tmp_path, clock):
    from infocabulator.storage.migrations import MIGRATIONS

    db_path = tmp_path / "infocab.sqlite3"
    conn = sqlite3.connect(db_path)  # a real database from an older version (13 migrations)
    for version, script in enumerate(MIGRATIONS[:13], start=1):
        conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {version};\nCOMMIT;")
    conn.close()
    container = Container.build(Settings(data_dir=tmp_path, embed_profile=""))
    names = [b.reason for b in container.backups.all()]
    assert any(r.startswith("before-migration-13-to-") for r in names)


def test_a_fresh_install_takes_no_migration_backup(tmp_path):
    container = Container.build(Settings(data_dir=tmp_path, embed_profile=""))
    assert container.backups.all() == []


def test_nightly_once_a_day_and_before_expiry(tmp_path, clock):
    store = _store_with_data(tmp_path, clock)
    backups = BackupStore(tmp_path / "backups")
    keeper = Housekeeper(store, clock, history_days=30, backups=backups)
    assert keeper.run_once()["backed_up"] == 1
    assert keeper.run_once()["backed_up"] == 0  # same day
    clock.advance(days=1)
    assert keeper.run_once()["backed_up"] == 1
    # close the tab and let it age into expiry: a before-expiry snapshot precedes the delete
    SessionSync(store, clock).apply_snapshot(agent(clock), [])
    clock.advance(days=31)
    report = keeper.run_once()
    assert report["history_forgotten"] == 1
    assert any(b.reason == "before-expiry" for b in backups.all())


def test_restore_keeps_the_current_database_and_rejects_corruption(tmp_path, clock):
    store = _store_with_data(tmp_path, clock)
    backups = BackupStore(tmp_path / "backups")
    good = backups.snapshot(store.db, "manual", T0)
    store.db.execute("DELETE FROM items")
    store.close()
    safety = backups.restore(good.path, tmp_path / "infocab.sqlite3", T0 + timedelta(minutes=1))
    assert safety is not None and safety.reason == "before-restore"
    assert Store.open(tmp_path / "infocab.sqlite3").items.count() == 1
    bad = tmp_path / "backups" / "infocab-20261221-040000-manual.sqlite3.gz"
    bad.write_bytes(gzip.compress(b"not a database"))
    with pytest.raises((ValueError, sqlite3.DatabaseError)):
        backups.restore(bad, tmp_path / "infocab.sqlite3", T0 + timedelta(minutes=2))
