"""M9.11 — command palette: sections, actions, views, tags and open pages, ranked."""

from conftest import agent, tab, window

from infocabulator.services.curation import CurationService, ItemEdit
from infocabulator.services.palette import Palette
from infocabulator.services.search import SearchService
from infocabulator.services.session_sync import SessionSync


def test_prefix_beats_word_start_beats_substring(store, clock):
    p = Palette(store, SearchService(store))
    assert p.find("disc")[0].label == "Discover"
    labels = [e.label for e in p.find("struct")]
    assert labels[0] == "Meaning structure"
    assert any(e.kind == "action" and e.label == "Back up now" for e in p.find("back"))


def test_tags_and_open_pages(store, clock):
    SessionSync(store, clock).apply_snapshot(
        agent(clock), [window("w", tab("t", "https://ex.com/rust", "Async Rust in depth"))]
    )
    CurationService(store, clock).edit_item(
        "url:https://ex.com/rust", ItemEdit(add_tags=("learn/rust",))
    )
    entries = Palette(store, SearchService(store)).find("rust")
    kinds = {e.kind for e in entries}
    assert {"tag", "page"} <= kinds
    page = next(e for e in entries if e.kind == "page")
    assert page.key == "url:https://ex.com/rust" and page.label == "Async Rust in depth"


def test_endpoint_and_backup_now(client, container):
    client.cookies.set("infocab_token", container.auth.token)
    assert client.get("/ui/palette", params={"q": "sys"}).json()[0]["href"] == "/ui/system"
    assert "Backed up" in client.post("/ui/backup").text
    assert container.backups.all()[0].reason == "manual"
