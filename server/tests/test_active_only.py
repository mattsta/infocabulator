"""Only active (open) items matter; history appears only when asked and expires.

User rule (2026-12-21): "We only care about only active things by default everywhere."
"""

import pathlib
import re

import pytest
from conftest import agent, auth, tab, window

from infocabulator.content.policy import Retention
from infocabulator.domain.models import ItemStatus
from infocabulator.services.curation import CurationService, ItemEdit
from infocabulator.services.housekeeping import Housekeeper
from infocabulator.services.ingest import Capture, Ingestor, Source
from infocabulator.services.session_sync import SessionSync

OPEN = "https://ex.com/open"
GONE = "https://ex.com/gone"
HTML = "<html><head><title>{}</title></head><body><article><p>{}</p></article></body></html>"


def _open_and_closed(store, clock):
    """Both pages were open; then the tab showing GONE was closed."""
    sync = SessionSync(store, clock)
    a = agent(clock)
    sync.apply_snapshot(
        a, [window("w", tab("t1", OPEN, "Quokka open"), tab("t2", GONE, "Quokka gone", index=1))]
    )
    ingest = Ingestor(store, clock)
    store.content.set_default_retention(Retention.FULL)
    for url, title in ((OPEN, "Quokka open"), (GONE, "Quokka gone")):
        ingest.process_now(Capture(url, Source.PAGE, html=HTML.format(title, "quokka facts " * 40)))
    clock.advance(minutes=5)
    sync.apply_snapshot(a, [window("w", tab("t1", OPEN, "Quokka open"))])


@pytest.fixture
def seeded(client, container):
    _open_and_closed(container.store, container.clock)
    client.cookies.set("infocab_token", container.auth.token)
    return container


@pytest.mark.parametrize(
    "path",
    [
        "/ui?q=quokka",
        "/ui",
        "/ui/explore?by=site",
        "/ui/explore?q=quokka&by=site",
        "/ui/discover",
        "/ui/plan?minutes=600",
        "/ui/review",
        "/ui/triage",
        "/ui/tags",
    ],
)
def test_default_views_show_only_open_items(client, seeded, path):
    html = client.get(path).text
    assert "Quokka gone" not in html, f"{path} shows a closed item"


def test_history_only_when_asked(client, seeded):
    html = client.get("/ui", params={"q": "quokka is:any"}).text
    assert "Quokka gone" in html and "Quokka open" in html
    assert "Quokka gone" in client.get("/ui", params={"q": "is:closed"}).text
    api = client.get("/api/search", params={"q": "quokka"}, headers=auth(seeded)).json()
    assert [h["item"]["url"] for h in api] == [OPEN]


def test_counts_are_active_with_history_as_a_number(client, seeded):
    status = client.get("/api/status", headers=auth(seeded)).json()
    assert status["items"] == 1 and status["history"] == 1
    header = client.get("/ui").text.split('class="app-status"')[1].split("</div>")[0]
    assert 'data-live-stat="open">1<' in header and 'data-live-stat="history">1<' in header
    assert seeded.store.content.stats() == {"full": 1}


def test_background_work_skips_history(seeded):
    store = seeded.store
    assert store.vectors.missing_items("any-profile", 100) == [f"url:{OPEN}"]
    store.db.execute("DELETE FROM jobs")
    store.db.execute("UPDATE items SET resolution = 'pending'")
    store.jobs.enqueue_missing(seeded.clock())
    assert [r[0] for r in store.db.query("SELECT item_key FROM jobs")] == [f"url:{OPEN}"]
    assert store.active.keys() == {f"url:{OPEN}"}


# --- history expiry ----------------------------------------------------------------------


def test_untouched_history_is_forgotten_curated_history_is_kept(store, clock):
    _open_and_closed(store, clock)
    sync = SessionSync(store, clock)
    # more closed items: one tagged, one with a status, one stashed-like note
    for i, edit in enumerate(
        [
            ItemEdit(add_tags=("keep",)),
            ItemEdit(status=ItemStatus.QUEUED),
            ItemEdit(notes="remember this"),
        ]
    ):
        url = f"https://ex.com/kept{i}"
        sync.apply_snapshot(
            agent(clock, f"a{i}"), [window(f"k{i}", tab(f"k{i}", url, f"Kept {i}"))]
        )
        sync.apply_snapshot(agent(clock, f"a{i}"), [])
        CurationService(store, clock).edit_item(f"url:{url}", edit)
    keeper = Housekeeper(store, clock, history_days=30)
    assert keeper.run_once()["history_forgotten"] == 0  # not old enough yet
    clock.advance(days=31)
    sync.apply_snapshot(agent(clock), [window("w", tab("t1", OPEN, "Quokka open"))])  # still open
    assert keeper.run_once()["history_forgotten"] == 1
    assert store.items.get(f"url:{GONE}") is None
    assert store.items.get(f"url:{OPEN}") is not None, "open items are never forgotten"
    for i in range(3):
        assert store.items.get(f"url:https://ex.com/kept{i}") is not None, "curated history stays"
    # every index is clean: no page-text or title-index rows for the forgotten item
    assert not store.db.query("SELECT 1 FROM content_fts WHERE item_key = ?", (f"url:{GONE}",))
    assert not store.db.query("SELECT 1 FROM items_fts WHERE key = ?", (f"url:{GONE}",))


def test_history_days_zero_keeps_everything(store, clock):
    _open_and_closed(store, clock)
    clock.advance(days=400)
    assert Housekeeper(store, clock, history_days=0).run_once()["history_forgotten"] == 0
    assert store.items.get(f"url:{GONE}") is not None


# --- encapsulation guard -------------------------------------------------------------------

SRC = pathlib.Path(__file__).parents[1] / "src" / "infocabulator"
# Window-level bookkeeping legitimately reads windows.is_open; item activeness must not.
ALLOWED = {"storage/active.py", "storage/sessions.py", "storage/discovery.py"}


def test_only_storage_active_defines_what_is_open():
    offenders = []
    for path in SRC.rglob("*.py"):
        rel = path.relative_to(SRC).as_posix()
        if rel in ALLOWED:
            continue
        if re.search(r"\bis_open\s*=\s*1\b", path.read_text()):
            offenders.append(rel)
    assert offenders == [], f"re-derive 'open' via storage/active.py instead: {offenders}"


def test_content_page_counts_vectors_of_open_items_only(seeded):
    import numpy as np

    from infocabulator.storage.vectors import ChunkVector

    store = seeded.store
    vec = np.ones(4, dtype=np.float32) / 2
    for url in (OPEN, GONE):
        store.vectors.replace(f"url:{url}", "title", "p", 1, [ChunkVector("title", 0, vec)])
    assert store.vectors.counts("p") == {"title": 1, "item": 1}  # the closed page is not counted
