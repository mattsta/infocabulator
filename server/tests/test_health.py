"""M9.4/9.8 — health checks: each has a passing and a failing state."""

from datetime import timedelta

import pytest
from conftest import auth

from infocabulator import __version__
from infocabulator.bridge.hub import AgentHub
from infocabulator.services.health import FAIL, OK, WARN, Health
from infocabulator.storage.backups import BackupStore
from infocabulator.storage.database import dt_to_db


class Hub(AgentHub):
    def __init__(self, versions):
        super().__init__()
        self.versions = versions

    def connected_agents(self):
        return list(self.versions)

    def version(self, agent_id):
        return self.versions[agent_id]


class Embedder:
    profile_name = "fake"


class Backfill:
    unavailable = None


@pytest.fixture
def health_for(store, clock, tmp_path):
    def make(**kw):
        return Health(store, tmp_path, BackupStore(tmp_path / "backups"), clock=clock, **kw)

    return make


def test_database(store, health_for):
    assert health_for().database().status == OK
    store.db.execute("PRAGMA user_version = 3")
    check = health_for().database()
    assert check.status == FAIL and "schema 3" in check.detail


def test_backups_none_fresh_stale(store, health_for, clock, tmp_path):
    assert health_for().backups().status == WARN
    BackupStore(tmp_path / "backups").snapshot(store.db, "nightly", clock())
    assert health_for().backups().status == OK
    clock.advance(days=3)
    assert health_for().backups().status == WARN


def test_meaning_off_ok_unavailable(health_for):
    assert health_for().meaning().status == WARN
    assert health_for(embedder=Embedder(), backfill=Backfill()).meaning().status == OK
    broken = Backfill()
    broken.unavailable = "llama-server exited (1)"
    assert health_for(embedder=Embedder(), backfill=broken).meaning().status == FAIL


def test_transcripts_going_quiet_is_flagged(store, health_for, clock):
    def capture(key, source, days_ago):
        store.db.execute(
            "INSERT INTO items (key, kind, url, added_at, updated_at) VALUES (?, 'page', ?, ?, ?)"
            " ON CONFLICT DO NOTHING",
            (key, key, dt_to_db(clock()), dt_to_db(clock())),
        )
        store.db.execute(
            "INSERT INTO captures (item_key, source, url, captured_at, content_hash, retention, "
            "pipeline_version) VALUES (?, ?, ?, ?, 'h', 'digest', 1)",
            (key, source, key, dt_to_db(clock() - timedelta(days=days_ago))),
        )

    capture("a", "transcript", 20)
    capture("b", "page", 1)
    check = health_for().captures()
    assert check.status == WARN and "transcripts stopped" in check.detail
    capture("c", "transcript", 1)
    assert health_for().captures().status == OK


def test_browsers_and_extension_versions(health_for):
    assert health_for(hub=Hub({})).browsers().status == WARN
    assert health_for(hub=Hub({"a": __version__})).browsers().status == OK
    old = health_for(hub=Hub({"a": __version__, "b": "0.9.0"})).browsers()
    assert old.status == WARN and "reload the extension" in old.fix


def test_topics_missing(health_for):
    assert health_for().topics().status == WARN


def test_system_page_and_api(client, container):
    client.cookies.set("infocab_token", container.auth.token)
    page = client.get("/ui/system").text
    assert "Checks" in page and "Database" in page and "Backups" in page
    reply = client.get("/api/doctor", headers=auth(container)).json()
    assert reply["status"] in (OK, WARN, FAIL) and {c["name"] for c in reply["checks"]} >= {
        "Database",
        "Disk",
        "Backups",
        "Browsers",
    }


def test_meaning_model_missing_file_is_a_failure(store, tmp_path):
    """Regression: a fresh install with no model downloaded said ✓ Meaning model."""
    from infocabulator.embedding.profiles import PROFILES
    from infocabulator.services.health import FAIL, OK, Health
    from infocabulator.storage.backups import BackupStore

    class Embedder:
        profile = PROFILES["embeddinggemma-300m"]
        profile_name = profile.name

    health = Health(store, tmp_path, BackupStore(tmp_path / "backups"), embedder=Embedder())
    check = health.meaning()
    assert check.status == FAIL and "not installed" in check.detail
    gguf = Embedder.profile.gguf(tmp_path / "models")
    gguf.parent.mkdir(parents=True)
    gguf.write_bytes(b"")
    import shutil

    expected = OK if shutil.which("llama-server") else FAIL
    assert health.meaning().status == expected
