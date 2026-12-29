"""Synthetic walkthrough: a made-up library, every screen photographed for the README.

    uv run infocab-walkthrough [--out DIR] [--themes]     # or: make walkthrough

Starts the real server with an empty data directory and no outbound lookups, fills it with
the invented browser in ``walkthrough_data.py`` through the real paths (snapshot, page
captures, video metadata, the HTTP API), lets the real pipeline read and embed the pages and
find topics, then screenshots each screen into ``docs/images/`` and writes ``docs/tour.md``
from the same list — so images and captions never drift apart. Re-run after UI changes.
Never touches a real library. Needs the embedding model (``make models``).
"""

from __future__ import annotations

import argparse
import html
import json
import random
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from infocabulator import __version__
from infocabulator.domain.identity import identify
from infocabulator.domain.models import ItemStatus
from infocabulator.services.curation import CurationService, ItemEdit

from .chrome import Chrome, headless_chrome
from .harness import LiveServer, SimBrowser, live_server, wait_until
from .walkthrough_data import (
    ALL,
    DUPLICATE,
    MAP_QUERY,
    MAP_SEARCH,
    MIXED,
    PALETTE,
    SCREENS,
    SEARCH,
    SPLIT,
    STASHED,
    THEMES,
    TOPICS,
    VIEW,
    Page,
    Topic,
)

ROOT = Path(__file__).resolve().parents[2]
IMAGES = ROOT / "docs/images"
TOUR = ROOT / "docs/tour.md"
AGENT = "walkthrough-laptop"
WIDTH, HEIGHT = 1280, 860
RELATED_ABOVE = 0.3  # light up what the question is related to
SCALE = 2  # Retina-sharp: images are 2560 px wide, shown at 1280
COLUMNS = "title,channel,status,length,accessed,where"


@dataclass(frozen=True)
class Shot:
    name: str  # file name without extension
    path: str  # dashboard path
    title: str
    caption: str
    height: int = HEIGHT


# --- the library ------------------------------------------------------------------------


OWN = (  # page-specific framing around the title, so pages in one interest aren't near-copies
    "Everything below is about {t}.",
    "I came here looking for {t}.",
    "{t}: the short version first, details after.",
    "Saved because of {t}.",
)


def page_html(page: Page, topic: Topic, rng: random.Random) -> str:
    """Mostly the page's own text, two sentences of its interest, and — for about a quarter
    of pages — one from another interest, the way real pages overlap."""
    own = [page.lead, rng.choice(OWN).format(t=page.title.split(" — ")[0].split(" - ")[0])]
    shared = rng.sample(topic.sentences, k=min(2, len(topic.sentences)))
    other = [t for t in ALL if t is not topic and t.sentences]
    bridge = [rng.choice(rng.choice(other).sentences)] if rng.random() < 0.25 else []
    body = [*own, *shared, *bridge]
    parts = [f"<p>{html.escape(body[0])}</p>"]
    for heading, chunk in zip(
        page.headings or ("Notes",), (body[1:3], body[3:], body[5:]), strict=False
    ):
        parts.append(f"<h2>{html.escape(heading)}</h2>")
        parts += [f"<p>{html.escape(s)}</p>" for s in chunk]
    return (
        f"<!doctype html><html><head><title>{html.escape(page.title)}</title>"
        f'<meta name="description" content="{html.escape(page.lead)}"></head>'
        f"<body><article><h1>{html.escape(page.title)}</h1>{''.join(parts)}</article></body></html>"
    )


def windows(now_ms: float, *, without: str = "") -> list[dict]:
    """The browser's windows; tabs in one window were opened within minutes of each other."""
    out = []
    minute = 60_000
    for w, topic in enumerate(ALL):
        if topic.window == without:
            continue
        pages = list(topic.pages)
        if topic.window == "Papers":
            pages.append(Page(DUPLICATE, "Select | Tokio"))  # a duplicate for Clean-up
        opened = now_ms - (w * 2 + 1) * 24 * 60 * minute  # each window a few days apart
        out.append(
            {
                "window_uid": f"win-{w}",
                "focused": w == 0,
                "tabs": [
                    {
                        "tab_uid": f"tab-{w}-{t}",
                        "index": t,
                        "url": p.url,
                        "title": p.title,
                        "discarded": t >= 3,  # like a restored session: most tabs unloaded
                        "active": t == 0,
                        "created_at": opened + t * 3 * minute,
                        "last_accessed": now_ms - (w * 9 + t) * 47 * minute,
                    }
                    for t, p in enumerate(pages)
                ],
            }
        )
    return out


def build(server: LiveServer, browser: SimBrowser) -> None:
    c = server.container
    now_ms = time.time() * 1000
    rng = random.Random(7)
    browser.send({"type": "snapshot", "windows": windows(now_ms)})
    wait_until(lambda: c.overview.stats().open_tabs > 40, 30, "the snapshot to sync")
    captures = 0
    for topic in ALL:
        for page in topic.pages:
            if page.minutes:
                browser.send(
                    {
                        "type": "page_meta",
                        "url": page.url,
                        "title": page.title,
                        "channel": page.channel,
                        "duration_sec": page.minutes * 60,
                    }
                )
            # every page was loaded at some point, so it was read (videos: their description)
            browser.capture(page.url, page_html(page, topic, rng))
            captures += 1
    # some progress: two videos half watched
    for page in (TOPICS[3].pages[0], TOPICS[1].pages[6]):
        browser.send(
            {
                "type": "page_meta",
                "url": page.url,
                "duration_sec": page.minutes * 60,
                "position_sec": page.minutes * 30,
                "playback_rate": 1.25,
                "paused": True,
            }
        )
    print(f"   reading and embedding {captures} pages …", flush=True)
    server.settle(captures, timeout=600)
    wait_until(
        lambda: not c.store.vectors.missing_items(c.embedder.profile_name, 1),
        600,
        "every open page to have a meaning vector",
    )

    client = server.dashboard()
    for w, topic in enumerate(ALL):
        client.post(
            "/api/windows/name",
            json={
                "agent_id": AGENT,
                "window_uid": f"win-{w}",
                "name": topic.window,
                "purpose": topic.purpose,
            },
        )
    curation = CurationService(c.store, c.clock)
    key_of = {item.url: item.key for item in c.store.items.iter_all()}
    for topic in ALL:
        for page in topic.pages:
            if page.url in key_of and topic.tags:
                curation.edit_item(key_of[page.url], ItemEdit(add_tags=topic.tags))
    videos = [p for t in ALL for p in t.pages if p.minutes and p.url in key_of]
    for n, page in enumerate(videos):
        curation.edit_item(
            key_of[page.url],
            ItemEdit(
                status=ItemStatus.QUEUED if n % 2 == 0 else None,
                priority=3 if n < 3 else None,
            ),
        )
    curation.edit_item(
        key_of[TOPICS[0].pages[0].url],
        ItemEdit(notes="Go at 6:30, before the tour buses.", priority=3),
    )
    client.post("/api/views", json={"name": VIEW[0], "query": VIEW[1], "description": ""})
    # no thumbnails without lookups: leave that column out of the default
    client.post("/ui/columns/default", data={"cols": COLUMNS, "back": "/ui"})

    stash_window = next(f"win-{w}" for w, t in enumerate(TOPICS) if t.window == STASHED)
    client.post("/api/actions/stash", json={"agent_id": AGENT, "window_uid": stash_window})
    browser.send({"type": "snapshot", "windows": windows(now_ms, without=STASHED)})
    time.sleep(1.0)
    run = c.topics.compute(scope=c.discovery.scope("open"), scope_name="open")
    print(f"   {len(run.topics) if run else 0} topics found", flush=True)
    for t in run.topics if run else ():
        print(f"     {t.title}: {len(t.members)} pages", flush=True)
    query = SEARCH.split("q=", 1)[1]
    hits = c.search.semantic.search(query, limit=8) if c.search.semantic else []
    titles = {i.key: i.display_title for i in c.store.items.iter_all()}
    print(
        f"   meaning for {query!r}: "
        + ", ".join(f"{titles.get(h.key, h.key)[:30]} {h.score:.2f}" for h in hits),
        flush=True,
    )
    semantic = c.search.semantic
    unrelated = semantic.search("zebra migration across the serengeti") if semantic else []
    print(f"   meaning for an unrelated query: {len(unrelated)} matches", flush=True)
    if not hits or unrelated:
        raise SystemExit("FAILED: search by meaning must answer the question, and only that")


# --- the screens ------------------------------------------------------------------------


def shots(server: LiveServer) -> list[Shot]:
    c = server.container
    run = c.store.topics.latest()
    errands = {identify(p.url).key for p in MIXED.pages}  # the window of unrelated errands
    mixed = (
        max(run.topics, key=lambda t: len(errands & {k for k, _ in t.members}))
        if run and run.topics
        else None
    )
    out = [Shot(n, p, t, cap, h or HEIGHT) for n, p, t, cap, h in SCREENS]
    if mixed is not None:
        out.insert(4, Shot("split", f"/ui/discover/split?cluster={mixed.cluster}", *SPLIT, 1000))
    return out


def shoot(server: LiveServer, chrome: Chrome, out: Path, themes: bool) -> list[tuple[Shot, str]]:
    chrome.open(server.login_url("/ui"), settle=0.5)
    taken = []
    for shot in shots(server):
        file = f"{shot.name}.webp"
        chrome.screenshot(
            server.url + shot.path, out / file, WIDTH, shot.height, format="webp", scale=SCALE
        )
        taken.append((shot, file))
        print(f"   {file}", flush=True)
    # ⌘K
    chrome.screenshot(
        server.url + "/ui", out / "palette.webp", WIDTH, 620, format="webp", scale=SCALE
    )
    chrome.key("k", code="KeyK", modifiers=4, key_code=75)
    wait_until(
        lambda: chrome.evaluate("document.querySelector('dialog.palette')?.open"), 10, "palette"
    )
    chrome.type_text("rust")
    time.sleep(1.0)
    chrome.capture(out / "palette.webp", format="webp")
    taken.insert(3, (Shot("palette", "/ui", *PALETTE), "palette.webp"))
    # the map with a search placed on it: where the question lands, what is related
    chrome.screenshot(
        server.url + "/ui/meaning",
        out / "meaning-search.webp",
        WIDTH,
        1750,
        format="webp",
        scale=SCALE,
    )
    chrome.evaluate(
        "document.getElementById('query').value = " + json.dumps(MAP_QUERY) + ";"
        "document.getElementById('query-form').requestSubmit();"
    )
    # wait for the answer (the first question warms the model up), else this shot would be
    # the plain map again
    panel = "document.querySelector('.meaning aside, #panel, .meaning-panel')?.textContent || ''"
    wait_until(
        lambda: "Click a page on the map" not in chrome.evaluate(panel), 60, "the placed search"
    )
    chrome.evaluate(
        "{ const s = document.querySelector('input[type=range]');"
        f" s.value = {RELATED_ABOVE}; s.dispatchEvent(new Event('input')); }}"
    )
    time.sleep(1.0)
    chrome.capture(out / "meaning-search.webp", format="webp")
    at = next(i for i, (s, _) in enumerate(taken) if s.name == "meaning-map") + 1
    taken.insert(at, (Shot("meaning-search", "/ui/meaning", *MAP_SEARCH), "meaning-search.webp"))
    if themes:
        for theme in ("modern", "red", "mono"):
            chrome.call("Network.enable")
            chrome.call("Network.setCookie", name="infocab_theme", value=theme, url=server.url)
            file = f"theme-{theme}.webp"
            chrome.screenshot(
                server.url + "/ui/discover", out / file, WIDTH, 700, format="webp", scale=SCALE
            )
            title = f"Theme: {theme.title()}"
            taken.append((Shot(f"theme-{theme}", "/ui/discover", title, THEMES), file))
        chrome.call("Network.setCookie", name="infocab_theme", value="original", url=server.url)
    return taken


def write_tour(taken: list[tuple[Shot, str]], out: Path) -> None:
    rel = out.relative_to(TOUR.parent) if out.is_relative_to(TOUR.parent) else out
    lines = [
        "# A tour of Infocabulator",
        "",
        "Every screen, with a made-up library (one invented person's browser: a trip, async",
        "Rust, sourdough, jazz guitar, papers, errands). Generated by `make walkthrough` —",
        "the images are re-taken from the real app whenever the interface changes.",
        "",
    ]
    for shot, file in taken:
        lines += [f"## {shot.title}", "", shot.caption, "", f"![{shot.title}]({rel}/{file})", ""]
    TOUR.write_text("\n".join(lines))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--out", type=Path, default=IMAGES)
    parser.add_argument("--themes", action="store_true", help="also a few screens in other themes")
    args = parser.parse_args(argv)
    out = args.out.resolve()
    demo = Path("/tmp/infocabulator-demo")  # a generic path: the System page shows it
    if demo.exists():
        shutil.rmtree(demo)
    demo.mkdir()
    with live_server(models=True, data_dir=demo) as server, headless_chrome() as chrome:
        print("== building the synthetic library", flush=True)
        with SimBrowser.connect(
            server,
            agent_id=AGENT,
            browser="Firefox",
            machine="Laptop",
            platform="macOS",
            version=__version__,
        ) as browser:
            browser.answer_commands()
            build(server, browser)
            print("== screenshots", flush=True)
            taken = shoot(server, chrome, out, args.themes)
        errors = list(server.errors.records)
    if out == IMAGES.resolve():
        write_tour(taken, out)
        print(f"== {TOUR.relative_to(ROOT)}: {len(taken)} screens")
    if errors:
        print(f"FAILED: server logged errors: {errors}")
        return 1
    print("walkthrough done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
