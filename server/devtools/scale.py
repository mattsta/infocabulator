"""Load test with budgets (M9.13): a synthetic library the size of a heavy day, timed.

800 open tabs in 40 windows, 1 200 closed history items (2 000 in all), meaning vectors for
every item (titles, and four sections for 600 open pages), 300 tagged. Then every page and
operation that has to stay quick is timed against a budget; a miss fails the check.

    uv run python -m devtools.scale            # or: make scale
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from infocabulator.services.curation import CurationService, ItemEdit
from infocabulator.storage.vectors import ChunkVector

from .harness import LiveServer, live_server, wait_until

WINDOWS, PER_WINDOW, HISTORY, TAGGED, WITH_SECTIONS, CLUSTERS = 40, 20, 1200, 300, 600, 24
SITES = [
    "www.youtube.com",
    "en.wikipedia.org",
    "github.com",
    "news.ycombinator.com",
    "arxiv.org",
    "docs.python.org",
    "developer.mozilla.org",
    "blog.example.org",
]
WORDS = [
    "rust",
    "async",
    "kernel",
    "risotto",
    "orbit",
    "tensor",
    "garden",
    "jazz",
    "chess",
    "vector",
    "compiler",
    "bread",
    "glacier",
    "sonnet",
    "neutron",
    "market",
    "thread",
    "pixel",
    "harbor",
    "violin",
    "ledger",
    "quartz",
    "falcon",
]

# seconds; what feels instant for a page, "a moment" for heavy work
BUDGETS = {
    "snapshot sync (800 tabs)": 3.0,
    "Library": 1.0,
    "Library search by meaning": 1.5,
    "Explore": 1.5,
    "Discover": 1.5,
    "Meaning map (first)": 20.0,
    "Meaning map (cached)": 1.0,
    "Clean-up": 1.0,
    "Content": 1.0,
    "System": 1.5,
    "Activity": 1.0,
    "Palette": 0.5,
    "API search": 1.0,
    "doctor": 1.5,
    "live events tick": 0.25,
    "topic run": 60.0,
}


@dataclass
class Timing:
    name: str
    seconds: float

    @property
    def budget(self) -> float:
        return BUDGETS[self.name]

    @property
    def ok(self) -> bool:
        return self.seconds <= self.budget


def url(i: int) -> str:
    rng = random.Random(i)
    site = SITES[i % len(SITES)]
    if site == "www.youtube.com":
        return f"https://www.youtube.com/watch?v=scale{i:07d}"
    return f"https://{site}/{rng.choice(WORDS)}/{i}"


def title(i: int) -> str:
    rng = random.Random(i * 7)
    return " ".join(rng.choice(WORDS) for _ in range(5)).capitalize() + f" {i}"


def windows(start: int, n_windows: int, per: int) -> list[dict]:
    return [
        {
            "window_uid": f"sw{start}-{w}",
            "focused": w == 0,
            "tabs": [
                {
                    "tab_uid": f"st{start}-{w}-{t}",
                    "index": t,
                    "url": url(start + w * per + t),
                    "title": title(start + w * per + t),
                    "discarded": t > 2,
                }
                for t in range(per)
            ],
        }
        for w in range(n_windows)
    ]


def seed(server: LiveServer) -> float:
    """Build the library through the real paths; returns the 800-tab sync time."""
    c = server.container
    open_tabs = WINDOWS * PER_WINDOW
    with server.browser() as browser:
        # history first: these tabs close when the real session arrives
        browser.send(
            {"type": "snapshot", "windows": windows(10_000, HISTORY // PER_WINDOW, PER_WINDOW)}
        )
        wait_until(lambda: c.overview.stats().open_tabs == HISTORY, 60, "history tabs to sync")
        start = time.perf_counter()
        browser.send({"type": "snapshot", "windows": windows(0, WINDOWS, PER_WINDOW)})
        wait_until(lambda: c.overview.stats().open_tabs == open_tabs, 60, "the 800-tab sync")
        sync = time.perf_counter() - start
    if c.embedder is None:
        raise SystemExit("devtools scale needs the embedding model (meaning search)")
    probe = c.embedder.query("probe")
    dims = probe.shape[0]
    rng = np.random.default_rng(42)
    centres = rng.normal(size=(CLUSTERS, dims))

    def vec(i: int) -> np.ndarray:
        v = centres[i % CLUSTERS] + rng.normal(scale=0.6, size=dims)
        return (v / np.linalg.norm(v)).astype(np.float32)

    keys = [row.key for row in c.store.items.iter_all()]
    profile = c.embedder.profile_name
    for n, key in enumerate(keys):
        c.store.vectors.replace(key, "title", profile, 1, [ChunkVector("title", 0, vec(n))])
        if n < WITH_SECTIONS:
            c.store.vectors.replace(
                key,
                "page",
                profile,
                1,
                [ChunkVector("page", j, vec(n), label=f"Section {j}") for j in range(4)],
            )
    curation = CurationService(c.store, c.clock)
    for n, key in enumerate(keys[:TAGGED]):
        curation.edit_item(key, ItemEdit(add_tags=(f"topic/{WORDS[n % len(WORDS)]}",)))
    return sync


class Empty(Exception):
    """A page came back fast because it had nothing in it — not a pass."""


def timed(name: str, fn: Callable[[], object], must: Callable[[object], bool]) -> Timing:
    start = time.perf_counter()
    result = fn()
    seconds = time.perf_counter() - start
    if not must(result):
        raise Empty(f"{name}: the response didn't have the expected content")
    return Timing(name, seconds)


def measure(server: LiveServer, sync: float) -> list[Timing]:
    c = server.container
    client = server.dashboard()

    def get(path: str, **params) -> Callable[[], object]:
        return lambda: client.get(path, params=params).raise_for_status().text

    from infocabulator.api.routes_live import snapshot

    out = [Timing("snapshot sync (800 tabs)", sync)]
    out.append(
        timed("topic run", c.topics.compute, lambda run: run is not None and len(run.topics) >= 5)
    )

    def has(*needles: str) -> Callable[[object], bool]:
        return lambda text: all(n in str(text) for n in needles)

    def points(text: object) -> bool:
        return str(text).count('"k":') >= WINDOWS * PER_WINDOW

    for name, fn, must in [
        ("Library", get("/ui"), has(title(0))),
        ("Library search by meaning", get("/ui", q="rust kernel"), has("rust")),
        ("Explore", get("/ui/explore"), has("Explore")),
        ("Discover", get("/ui/discover"), has("Topics by meaning", 'data-topics-run="')),
        ("Meaning map (first)", get("/ui/meaning"), points),
        ("Meaning map (cached)", get("/ui/meaning"), points),
        ("Clean-up", get("/ui/cleanup"), has("Clean-up")),
        ("Content", get("/ui/content"), has("Content")),
        ("System", get("/ui/system"), has("800")),
        ("Activity", get("/ui/activity"), has("Activity")),
        ("Palette", get("/ui/palette", q="rust"), has("topic/rust")),
        ("API search", get("/api/search", q="kernel compiler"), has("kernel")),
        ("doctor", get("/api/doctor"), has("Database", "intact")),
        ("live events tick", lambda: snapshot(c), lambda s: s["status"]["tabs"] == 800),
    ]:
        out.append(timed(name, fn, must))
    return out


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args(argv)
    with live_server(models=True) as server:
        print(f"seeding {WINDOWS * PER_WINDOW} open tabs, {HISTORY} history …", flush=True)
        sync = seed(server)
        try:
            timings = measure(server, sync)
        except Empty as error:
            print(f"FAILED: {error}")
            return 1
        errors = list(server.errors.records)
    width = max(len(t.name) for t in timings)
    for t in timings:
        mark = "ok  " if t.ok else "SLOW"
        print(f"  {mark} {t.name:<{width}}  {t.seconds:7.2f}s  (budget {t.budget:g}s)")
    slow = [t.name for t in timings if not t.ok]
    if errors:
        print(f"server logged errors: {errors}")
    print(
        "all within budget" if not slow and not errors else f"FAILED: {', '.join(slow) or 'errors'}"
    )
    return 1 if slow or errors else 0


if __name__ == "__main__":
    sys.exit(main())
