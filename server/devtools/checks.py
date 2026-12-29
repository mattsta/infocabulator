"""Named end-to-end checks. Each raises ``CheckFailed`` with a readable reason.

- ``sweep``: every dashboard page and API endpoint answers, no server errors (offline)
- ``real_pages``: real pages through Chrome → capture → real model → meaning search and
  topics come out right (needs network, Chrome, installed models)
- ``screenshots``: PNGs of the main dashboard pages for review
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlencode

from . import fixtures
from .chrome import Chrome
from .harness import LiveServer, wait_until

W = "https://en.wikipedia.org/wiki/"
PY = "https://docs.python.org/3/library/"

# Real pages in four subjects; topics should never mix subjects.
SUBJECTS: dict[str, list[str]] = {
    "optimization": [W + "Bin_packing_problem", W + "Knapsack_problem", W + "Linear_programming"],
    "food": [W + "Spaghetti_aglio_e_olio", W + "Risotto", W + "Neapolitan_pizza"],
    "python": [PY + "asyncio-task.html", PY + "threading.html", PY + "multiprocessing.html"],
    "astronomy": [W + "Black_hole", W + "Neutron_star", W + "Galaxy"],
}
# Questions that share no title words with the page they should find.
MEANING_QUERIES = {
    "how to cook garlic noodles": W + "Spaghetti_aglio_e_olio",
    "collapsed remnant of a massive star": W + "Neutron_star",
    "run several things at once in a program": None,  # any python page
}

DASHBOARD_PAGES = [
    "/ui",
    "/ui?q=risotto",
    "/ui?q=added:7d&c=title&c=added&c=opened&c=accessed&c=attention&c=watched&c=published",
    "/ui/explore?by=topic",
    "/ui/explore?by=site",
    "/ui/explore?by=opened",
    "/ui/discover",
    "/ui/triage",
    "/ui/plan?minutes=45",
    "/ui/review",
    "/ui/tags",
    "/ui/sessions",
    "/ui/sessions?closed=1",
    "/ui/stash",
    "/ui/cleanup",
    "/ui/content",
    "/ui/devices",
    "/ui/meaning",
    "/ui/meaning/structure",
    "/ui/meaning/structure?by=site",
    "/ui/meaning/structure?by=age",
    "/ui/meaning/compare",
    "/ui/meaning/model",
    "/ui/system",
    "/ui/activity",
]
API_ENDPOINTS = [
    "/api/health",
    "/api/status",
    "/api/search?q=risotto",
    "/api/sessions",
    "/api/agents",
    "/api/tags",
    "/api/views",
    "/api/stashes",
    "/api/export",
]
SCREENSHOT_PAGES = {
    "library": "/ui",
    "explore-topic": "/ui/explore?by=topic",
    "discover": "/ui/discover",
    "content": "/ui/content",
    "plan": "/ui/plan",
}


class CheckFailed(AssertionError):
    pass


@dataclass
class Report:
    name: str
    lines: list[str] = field(default_factory=list)

    def note(self, line: str) -> None:
        self.lines.append(line)
        print(f"  {line}", flush=True)

    def expect(self, ok: bool, reason: str) -> None:
        if not ok:
            raise CheckFailed(f"{self.name}: {reason}")


VIDEO = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
VIDEO_TITLE = "Rick Astley - Never Gonna Give You Up (Official Video)"


def _simulated_session(server: LiveServer) -> None:
    now = time.time() * 1000
    urls = [u for pages in SUBJECTS.values() for u in pages]
    urls.append(VIDEO)
    with server.browser() as browser:
        browser.snapshot(
            [
                {
                    "url": u,
                    # Firefox reports a tab's title itself; checks run offline (no lookups)
                    "title": VIDEO_TITLE if u == VIDEO else "",
                    "discarded": i % 2 == 0,
                    "created_at": now - i * 6e4,
                    "last_accessed": now - i * 3.6e6,
                }
                for i, u in enumerate(urls)
            ]
        )
        time.sleep(0.5)


def sweep(server: LiveServer) -> Report:
    report = Report("sweep")
    _simulated_session(server)
    client = server.dashboard()
    first_item = next(
        iter(server.container.store.items.get_many([f"url:{SUBJECTS['astronomy'][0]}"])), None
    )
    pages = [*DASHBOARD_PAGES, *([f"/ui/item?key={first_item}"] if first_item else [])]
    for path in [*pages, *API_ENDPOINTS]:
        started = time.monotonic()
        response = client.get(path)
        ms = (time.monotonic() - started) * 1000
        report.note(f"{response.status_code} {ms:6.0f} ms  {path}")
        report.expect(response.status_code == 200, f"{path} answered {response.status_code}")
    archive = client.get("/api/export").json()
    exported = {i["key"] for i in archive["items"]}
    missing = server.container.store.items.count() - len(exported)
    report.expect(missing == 0, f"export is missing {missing} items")
    report.expect(not server.errors.records, f"server logged errors: {server.errors.records}")
    return report


def real_pages(server: LiveServer, chrome: Chrome) -> Report:
    report = Report("real_pages")
    report.expect(server.container.embedder is not None, "server has no embedding model")
    _simulated_session(server)
    with server.browser() as browser:
        for url in (u for pages in SUBJECTS.values() for u in pages):
            browser.capture(url, fixtures.load(url))  # saved copies: offline, deterministic
    server.settle(sum(map(len, SUBJECTS.values())))
    report.note(
        f"captured {sum(map(len, SUBJECTS.values()))} pages: "
        f"{server.container.store.content.stats()}"
    )

    client = server.dashboard()
    for query, expected in MEANING_QUERIES.items():
        hits = client.get("/api/search", params={"q": f"mode:meaning {query}"}).json()
        top = hits[0]["item"]["url"] if hits else None
        report.note(f"meaning {query!r} → {top}")
        wanted = expected or PY
        report.expect(top is not None and top.startswith(wanted), f"{query!r} found {top}")

    run = server.container.topics.compute()
    report.expect(run is not None, "no topic run")
    subject_of = {u: s for s, pages in SUBJECTS.items() for u in pages}
    for topic in run.topics:
        urls = [k.removeprefix("url:") for k, _ in topic.members]
        subjects = {subject_of.get(u, "other") for u in urls}
        report.note(f"topic {topic.name!r}: {len(urls)} items, subjects {sorted(subjects)}")
        report.expect(len(subjects) == 1, f"topic {topic.name!r} mixes {sorted(subjects)}")
    report.expect(len(run.topics) >= 3, f"only {len(run.topics)} topics found (want ≥ 3)")
    report.expect(not server.errors.records, f"server logged errors: {server.errors.records}")
    return report


def screenshots(server: LiveServer, chrome: Chrome, out: Path) -> Report:
    report = Report("screenshots")
    chrome.open(server.login_url("/ui"))
    for name, path in SCREENSHOT_PAGES.items():
        saved = chrome.screenshot(server.url + path, out / f"{name}.png")
        report.note(f"{saved}")
    return report


class RequestCounter(logging.Handler):
    """Counts the HTTP requests the server's model client makes (httpx logs each one)."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


def idle(server: LiveServer, quiet_seconds: float = 30) -> Report:
    report = Report("idle")
    container = server.container
    report.expect(container.embedder is not None, "server has no embedding model")
    profile = container.embedder.profile_name
    missing = lambda: len(container.store.vectors.missing_items(profile, 1_000_000))  # noqa: E731
    report.note(
        f"library: {container.store.active.count()} open items "
        f"({container.store.active.history_count()} in history), {missing()} without a vector"
    )
    started = time.monotonic()
    wait_until(lambda: missing() == 0, 600, "the catch-up to finish")
    report.note(f"caught up in {time.monotonic() - started:.1f}s")
    checks_made = container.embedder.server.health_checks
    report.note(f"model health checks during catch-up: {checks_made}")
    report.expect(checks_made <= 3, f"{checks_made} health checks — one per request again?")
    counter = RequestCounter()
    httpx_log = logging.getLogger("httpx")
    previous = httpx_log.level
    httpx_log.setLevel(logging.INFO)
    httpx_log.addHandler(counter)
    try:
        time.sleep(quiet_seconds)
    finally:
        httpx_log.removeHandler(counter)
        httpx_log.setLevel(previous)
    report.note(f"model requests in {quiet_seconds:.0f}s of idling: {len(counter.lines)}")
    report.expect(not counter.lines, f"idle server kept calling: {counter.lines[:4]}")
    return report


def _near_misses(container, run, report: Report) -> None:
    """Per topic: the bar, and the closest pages that are not members (best section)."""
    import numpy as np

    from infocabulator.services.topics import ALSO_FLOOR_PERCENTILE

    service = container.topics
    profile = container.embedder.profile_name
    pooled = container.store.vectors.matrix(profile, pooled=True)
    scope = container.store.active.keys()
    rows = [i for i, k in enumerate(pooled.keys) if k in scope]
    keys = [pooled.keys[i] for i in rows]
    candidates = service._candidates(keys, pooled.vectors[rows], set(keys))
    for t in run.topics:
        members = {k for k, _ in t.members}
        idx = [keys.index(k) for k in members if k in keys]
        centre = pooled.vectors[rows][idx].mean(axis=0)
        centre /= np.linalg.norm(centre)
        best: dict[str, tuple[float, str]] = {}
        for key, section, vec in candidates:
            sim = float(vec @ centre)
            if sim > best.get(key, (-2, ""))[0]:
                best[key] = (sim, section)
        bar = np.percentile([best[k][0] for k in members if k in best], ALSO_FLOOR_PERCENTILE)
        misses = sorted(
            ((s, k, sec) for k, (s, sec) in best.items() if k not in members), reverse=True
        )[:2]
        shown = ", ".join(
            f"{s:.2f} {k.split('/')[-1][:30]}" + (f" §{sec[:20]}" if sec else "")
            for s, k, sec in misses
        )
        report.note(f"    bar {bar:.2f} for {t.name[:30]!r}; closest outside: {shown}")


def discover(server: LiveServer, chrome: Chrome, out: Path) -> Report:
    """Discover on a (copied) library: topics over open tabs; both scopes render every
    member, never a dashboard page, never "… N more"; full-page screenshots for review."""
    report = Report("discover")
    container = server.container
    if container.embedder is not None:
        server.settle(0)
        wait_until(
            lambda: not container.store.vectors.missing_items(container.embedder.profile_name, 1),
            600,
            "the catch-up to finish",
        )
        run = container.topics.compute(scope=container.discovery.scope("open"), scope_name="open")
        report.note(f"topics over open tabs: {len(run.topics) if run else 0}")
        for t in run.topics if run else ():
            sections = [sec for _, _, sec in t.also if sec]
            report.note(
                f"  {t.name!r}: {len(t.members)} core + {len(t.also)} also fit"
                f"{f' (via sections: {sections[:3]})' if sections else ''}"
            )
        if run:
            _near_misses(container, run, report)
        topics_per_page = container.store.topics.topics_of(run.id).values() if run else []
        multi = sum(1 for cs in topics_per_page if len(cs) > 1)
        report.note(f"pages in more than one topic: {multi}")
        open_keys = container.store.active.keys()
        chunks = container.store.vectors.matrix(container.embedder.profile_name, pooled=False)
        with_sections = {
            k
            for k, src in zip(chunks.keys, chunks.sources, strict=True)
            if src != "title" and k in open_keys
        }
        report.note(
            f"open items with section vectors (read): {len(with_sections)} of {len(open_keys)}"
        )
    client = server.dashboard()
    for scope in ("open", "all"):
        found = container.discovery.findings(scope)
        sizes = {kind: [len(s.keys) for s in ss] for kind, ss in found.groups.items()}
        report.note(
            f"{scope}: {found.scope_size} items; suggestions (sizes) {sizes}; "
            f"broad link webs {list(found.broad_webs)}"
        )
        html = client.get("/ui/discover", params={"scope": scope}).text
        report.expect("more</li>" not in html, f"{scope}: a list is truncated with '… more'")
        listed = sum(html.count(f"127.0.0.1:{port}/ui") for port in {server.settings.port, 8737})
        listed += html.count("· Infocabulator</a>")
        report.expect(listed == 0, f"{scope}: {listed} dashboard pages listed as items")
        path = "/ui/discover" + ("?scope=all" if scope == "all" else "")
        chrome.open(server.login_url(path))
        shot = chrome.screenshot(server.url + path, out / f"discover-{scope}.png", height=3000)
        report.note(f"screenshot {shot}")
    _split(server, chrome, client, out, report)
    return report


def _split(server: LiveServer, chrome: Chrome, client, out: Path, report: Report) -> None:
    """Discover → Split… on the biggest topic: options render with every page, and using
    the cleanest one gives more topics, kept through a refresh."""
    c = server.container
    run = c.store.topics.latest()
    if run is None or not run.topics:
        return
    topic = max(run.topics, key=lambda t: len(t.members))
    path = f"/ui/discover/split?cluster={topic.cluster}"
    html = client.get(path).text
    options = html.count("Use this split")
    report.note(f"split {topic.title!r} ({len(topic.members)} pages): {options} option(s)")
    report.expect(html.count('name="key"') == len(topic.members), "split page: a page is missing")
    chrome.open(server.url + path)
    shot = chrome.screenshot(server.url + path, out / "discover-split.png", height=3000)
    report.note(f"screenshot {shot}")
    if not options:
        return
    before = len(run.topics)
    reply = client.post(
        "/ui/discover/split",
        data={"cluster": topic.cluster, "run_id": run.id, "option": 0, "scope": "open"},
    )
    report.expect("Split “" in reply.text, "using the cleanest split didn't report a split")
    after = c.store.topics.latest()
    c.topics.compute(None, c.store.topics.run_keys(after.id), "open")  # a refresh
    refreshed = c.store.topics.latest()
    report.note(
        f"topics: {before} → {len(after.topics)} after the split → {len(refreshed.topics)} "
        f"after a refresh ({len(refreshed.params.get('split', []))} from your split)"
    )
    c.topics.unsplit_all()


MAP_GEOMETRY = """
(() => {
  const data = JSON.parse(document.getElementById('meaning-data').textContent);
  const r = document.getElementById('map').getBoundingClientRect();
  return {left: r.left, top: r.top, width: r.width, height: r.height,
          points: data.points.map(p => [p.k, p.x, p.y])};
})()
"""


def meaning(server: LiveServer, chrome: Chrome, out: Path) -> Report:
    """Drive the Meaning map with real mouse input; screenshot every state and screen."""
    report = Report("meaning")
    container = server.container
    report.expect(container.embedder is not None, "needs the embedding model")
    wait_until(
        lambda: not container.store.vectors.missing_items(container.embedder.profile_name, 1),
        600,
        "the catch-up to finish",
    )
    container.topics.compute()
    chrome.call(
        "Emulation.setDeviceMetricsOverride",
        width=1400,
        height=1000,
        deviceScaleFactor=1,
        mobile=False,
    )
    chrome.open(server.login_url("/ui/meaning"), settle=2.5)
    geo = chrome.evaluate(MAP_GEOMETRY)
    report.expect(bool(geo and geo["points"]), "the map has no points")
    report.note(f"map: {len(geo['points'])} open pages")
    chrome.capture(out / "meaning-map.png")

    def at(x: float, y: float) -> tuple[float, float]:
        return geo["left"] + x * geo["width"], geo["top"] + y * geo["height"]

    # textContent, not innerText: headings are uppercased by CSS (text-transform)
    panel = "document.getElementById('panel').textContent.replace(/\\s+/g, ' ').trim()"
    key, x, y = geo["points"][0]
    chrome.click_at(*at(x, y))
    wait_until(lambda: "Nearest open pages" in (chrome.evaluate(panel) or ""), 15, "the page panel")
    report.note(f"click → page panel for {key}")
    chrome.capture(out / "meaning-click.png")

    # the slider is live for the clicked page: fewer pages related as the bar rises
    report.expect(
        not chrome.evaluate("document.getElementById('threshold').disabled"),
        "the slider stays disabled with a page in focus",
    )
    counts = {}
    for value in (0.35, 0.75):
        chrome.evaluate(
            f"{{ const s = document.getElementById('threshold'); s.value = '{value}';"
            "s.dispatchEvent(new Event('input')); }"
        )
        counts[value] = chrome.evaluate("document.getElementById('related-count').textContent")
        chrome.capture(out / f"meaning-related-{value:.2f}.png")
    first = int(counts[0.35].split()[0])
    last = int(counts[0.75].split()[0])
    report.note(f"slider 0.35 → {counts[0.35]!r}; 0.75 → {counts[0.75]!r}")
    report.expect(first > last, "moving the slider did not change what is related")

    xs = sorted(p[1] for p in geo["points"])
    ys = sorted(p[2] for p in geo["points"])
    x0, x1 = xs[len(xs) // 4], xs[len(xs) // 2]
    y0, y1 = ys[len(ys) // 4], ys[len(ys) // 2]
    box = [at(x0, y0), at(x1, y0), at(x1, y1), at(x0, y1), at(x0, y0)]
    chrome.drag(box, shift=True)
    wait_until(lambda: "selected" in (chrome.evaluate(panel) or ""), 15, "the selection panel")
    report.note(f"lasso → {chrome.evaluate(panel)[:60]}")
    chrome.capture(out / "meaning-lasso.png")

    title = container.store.items.get(key).display_title
    chrome.evaluate(
        f"document.getElementById('query').value = {json.dumps(title[:60])};"
        "document.getElementById('query-form').requestSubmit();"
    )
    wait_until(lambda: "related open pages" in (chrome.evaluate(panel) or ""), 30, "query hits")
    report.note(f"query {title[:40]!r} → {chrome.evaluate(panel)[:90]}")
    chrome.capture(out / "meaning-query.png")

    chrome.evaluate("document.querySelector('#mode input[value=tag]').click()")
    chrome.capture(out / "meaning-by-tag.png")
    for path, name in [
        ("/ui/meaning/structure", "structure"),
        ("/ui/meaning/structure?by=age", "structure-age"),
        ("/ui/meaning/model", "model"),
    ]:
        chrome.screenshot(server.url + path, out / f"meaning-{name}.png", width=1400, height=2000)
    neighbour = container.meaning.page(key).neighbours[0].key
    query = urlencode({"a": key, "b": neighbour})
    chrome.screenshot(
        f"{server.url}/ui/meaning/compare?{query}",
        out / "meaning-compare.png",
        width=1400,
        height=1600,
    )
    # The user's scenario: close a tab, reload — nothing else may move or change colour.
    chrome.open(server.url + "/ui/meaning", settle=1.5)
    before = {k: (x, y) for k, x, y in chrome.evaluate(MAP_GEOMETRY)["points"]}
    focus_before = chrome.evaluate("localStorage.getItem('infocab.meaning')")
    closed = next(iter(before))
    container.store.db.execute("DELETE FROM placements WHERE item_key = ?", (closed,))  # the copy
    chrome.open(server.url + "/ui/meaning", settle=1.5)
    after = {k: (x, y) for k, x, y in chrome.evaluate(MAP_GEOMETRY)["points"]}
    moved = [k for k in after if after[k] != before.get(k)]
    report.expect(closed not in after, "the closed tab is still on the map")
    report.expect(not moved, f"{len(moved)} pages moved after closing one tab")
    report.expect(
        chrome.evaluate("localStorage.getItem('infocab.meaning')") == focus_before,
        "colour choices changed after reload",
    )
    report.note(f"closed a tab and reloaded: {len(after)} pages, 0 moved, colours unchanged")
    ids_before = {t.stable_id for t in container.store.topics.latest().topics}
    run_after = container.topics.compute()
    kept = ids_before & {t.stable_id for t in run_after.topics}
    report.note(
        f"topics re-run: {len(kept)} of {len(ids_before)} kept their identity "
        f"({len(run_after.topics)} now)"
    )
    chrome.call(
        "Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "light"}]
    )
    chrome.screenshot(
        server.url + "/ui/meaning", out / "meaning-map-light.png", width=1400, height=1000
    )
    chrome.call("Emulation.setEmulatedMedia", features=[])
    report.note(f"screenshots in {out}")
    report.expect(not server.errors.records, f"server logged errors: {server.errors.records}")
    return report


THEMES = ("original", "red", "episode-bw", "sound-only", "modern", "mono")
CONSOLE_ERRORS = "window.__infocabErrors || []"
CAPTURE_ERRORS = (
    "window.__infocabErrors = [];"
    "window.addEventListener('error', e => window.__infocabErrors.push(String(e.message)));"
)


def pages(
    server: LiveServer, chrome: Chrome, out: Path, themes: tuple[str, ...] = THEMES
) -> Report:
    """Every dashboard page, full length, in each theme; console errors fail the check."""
    report = Report("pages")
    client = server.dashboard()
    first = next(iter(server.container.store.active.keys()), None)
    paths = [*DASHBOARD_PAGES, *([f"/ui/item?key={first}"] if first else [])]
    chrome.call("Runtime.enable")
    chrome.call("Page.addScriptToEvaluateOnNewDocument", source=CAPTURE_ERRORS)
    chrome.open(server.login_url("/ui"), settle=0.5)
    for theme in themes:
        chrome.call("Network.setCookie", name="infocab_theme", value=theme, url=server.url)
        for path in paths:
            report.expect(client.get(path).status_code == 200, f"{path} failed")
            name = (
                path.strip("/")
                .replace("/", "-")
                .replace("?", "-")
                .replace("=", "-")
                .replace("&", "-")[:60]
                or "ui"
            )
            chrome.screenshot_full(server.url + path, out / theme / f"{name}.png")
            errors = chrome.evaluate(CONSOLE_ERRORS) or []
            report.expect(not errors, f"{theme} {path}: script errors {errors}")
        report.note(f"{theme}: {len(paths)} pages → {out / theme}")
    return report


def live(server: LiveServer, chrome: Chrome, out: Path) -> Report:
    """With a dashboard page open, a tab opened in the browser updates the header without a
    reload; an action's result becomes a toast with Undo (M9.9, M9.10)."""
    report = Report("live")
    chrome.open(server.login_url("/ui/content"), settle=1.5)
    count = "document.querySelector('[data-live-stat=open]').textContent"
    before = int(chrome.evaluate(count))
    with server.browser() as browser:
        browser.snapshot([{"url": "https://example.org/live-check"}])
        wait_until(lambda: int(chrome.evaluate(count)) != before, 15, "the header to update live")
    report.note(f"header updated live: {before} → {chrome.evaluate(count)} open (no reload)")
    with server.browser(answer=True) as browser:
        browser.snapshot([{"url": "https://example.org/dup"}, {"url": "https://example.org/dup"}])
        time.sleep(0.5)
        chrome.open(server.url + "/ui/cleanup", settle=1.0)
        chrome.evaluate(
            "document.querySelector('form[action=\"/ui/duplicates/close\"]').requestSubmit()"
        )
        toast = "document.querySelector('.eva-toast')?.textContent || ''"
        wait_until(lambda: "Undo" in chrome.evaluate(toast), 15, "a toast with Undo")
        report.note(f"toast: {' '.join(chrome.evaluate(toast).split())[:80]}")
        chrome.capture(out / "live-toast.png")
    report.expect(not server.errors.records, f"server logged errors: {server.errors.records}")
    return report


def palette(server: LiveServer, chrome: Chrome, out: Path) -> Report:
    """⌘K, type, Enter — with real key events (M9.11)."""
    report = Report("palette")
    chrome.open(server.login_url("/ui"), settle=1.0)
    chrome.key("k", code="KeyK", modifiers=4, key_code=75)  # ⌘K
    wait_until(
        lambda: chrome.evaluate("document.querySelector('dialog.palette')?.open"),
        10,
        "the palette to open",
    )
    chrome.type_text("disc")
    first = "document.querySelector('.palette-list li .palette-label')?.textContent"
    wait_until(lambda: chrome.evaluate(first) == "Discover", 10, "Discover to rank first")
    chrome.capture(out / "palette.png")
    chrome.key("Enter", code="Enter", key_code=13, text="\r")
    wait_until(lambda: chrome.evaluate("location.pathname") == "/ui/discover", 10, "navigation")
    report.note("⌘K → “disc” → Enter → /ui/discover")
    return report


@dataclass(frozen=True)
class Spec:
    """A check and what it needs; the runner provides exactly these."""

    run: Callable[..., Report]
    chrome: bool = False
    models: bool = False
    out: bool = False  # writes screenshots into --out
    themes: bool = False


SPECS: dict[str, Spec] = {
    "sweep": Spec(sweep),
    "idle": Spec(idle, models=True),
    "real-pages": Spec(real_pages, chrome=True, models=True),
    "screenshots": Spec(screenshots, chrome=True, out=True),
    "discover": Spec(discover, chrome=True, models=True, out=True),
    "meaning": Spec(meaning, chrome=True, models=True, out=True),
    "pages": Spec(pages, chrome=True, models=True, out=True, themes=True),
    "live": Spec(live, chrome=True, out=True),
    "palette": Spec(palette, chrome=True, out=True),
}
CHECKS = SPECS  # names, for the command line
