"""Named end-to-end checks. Each raises ``CheckFailed`` with a readable reason.

- ``sweep``: every dashboard page and API endpoint answers, no server errors (offline)
- ``real_pages``: real pages through Chrome → capture → real model → meaning search and
  topics come out right (needs network, Chrome, installed models)
- ``screenshots``: PNGs of the main dashboard pages for review
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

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


def _simulated_session(server: LiveServer) -> None:
    now = time.time() * 1000
    urls = [u for pages in SUBJECTS.values() for u in pages]
    urls.append("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    with server.browser() as browser:
        browser.snapshot(
            [
                {
                    "url": u,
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
            browser.capture(url, chrome.html(url))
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
    return report


CHECKS: dict[str, Callable[..., Report]] = {
    "discover": discover,
    "idle": idle,
    "sweep": sweep,
    "real-pages": real_pages,
    "screenshots": screenshots,
}
