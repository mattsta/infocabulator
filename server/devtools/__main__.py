"""End-to-end checks against a real server: ``uv run python -m devtools CHECK...``.

sweep         every page and endpoint answers (offline, fast) — `make e2e`
real-pages    real pages + real model: meaning search and topics — `make e2e-real`
screenshots   PNGs of the main pages into --out — part of `make e2e-real`
live          header updates without reload; results as toasts with Undo
pages         every page, full length, in each theme (--themes); script errors fail
meaning       drive the Meaning map (click, lasso, search) with real input; screenshots
discover      Discover on a library: scopes, every member listed, screenshots
idle          after catching up, an idle server makes no model requests
firefox       the real extension in a real headless Firefox — `make e2e-firefox`
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import sys
from pathlib import Path

from . import checks, firefox_checks
from .chrome import headless_chrome
from .firefox import headless_firefox
from .harness import live_server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="devtools", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("checks", nargs="+", choices=[*checks.CHECKS, "firefox"])
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("e2e-artifacts"),
        help="where screenshots go (default: ./e2e-artifacts)",
    )
    parser.add_argument(
        "--themes", default="", help="pages: comma-separated themes (default: all six)"
    )
    parser.add_argument(
        "--library",
        type=Path,
        help="start from a copy of this infocab.sqlite3 (e.g. your real library)",
    )
    parser.add_argument(
        "--only",
        default="",
        help="firefox: comma-separated check names (connect always runs first)",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    needs_chrome = {"real-pages", "screenshots", "discover", "meaning", "pages", "live"} & set(
        args.checks
    )
    failed = []
    with contextlib.ExitStack() as stack:
        models = bool(
            {"real-pages", "firefox", "idle", "discover", "meaning", "pages"} & set(args.checks)
        )
        server = stack.enter_context(live_server(models=models, library=args.library))
        chrome = stack.enter_context(headless_chrome()) if needs_chrome else None
        for name in args.checks:
            if name == "firefox":
                with headless_firefox() as ff:
                    wanted = [n for n in args.only.split(",") if n] or list(firefox_checks.CHECKS)
                    names = ["connect", *(n for n in wanted if n != "connect")]
                    failed += firefox_checks.run(server, ff, names)
                continue
            print(f"== {name}", flush=True)
            try:
                match name:
                    case "sweep":
                        checks.sweep(server)
                    case "real-pages":
                        checks.real_pages(server, chrome)
                    case "live":
                        checks.live(server, chrome, args.out.resolve())
                    case "pages":
                        themes = tuple(t for t in args.themes.split(",") if t) or checks.THEMES
                        checks.pages(server, chrome, args.out.resolve(), themes)
                    case "meaning":
                        checks.meaning(server, chrome, args.out.resolve())
                    case "discover":
                        checks.discover(server, chrome, args.out.resolve())
                    case "idle":
                        checks.idle(server)
                    case "screenshots":
                        checks.screenshots(server, chrome, args.out.resolve())
                print(f"   ok: {name}")
            except checks.CheckFailed as error:
                failed.append(name)
                print(f"   FAILED: {error}")
    print("all checks passed" if not failed else f"FAILED: {', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
