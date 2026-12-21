"""End-to-end checks against a real server: ``uv run python -m devtools CHECK...``.

sweep         every page and endpoint answers (offline, fast) — `make e2e`
real-pages    real pages + real model: meaning search and topics — `make e2e-real`
screenshots   PNGs of the main pages into --out — part of `make e2e-real`
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import sys
from pathlib import Path

from . import checks
from .chrome import headless_chrome
from .harness import live_server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="devtools", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("checks", nargs="+", choices=list(checks.CHECKS))
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("e2e-artifacts"),
        help="where screenshots go (default: ./e2e-artifacts)",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    needs_chrome = {"real-pages", "screenshots"} & set(args.checks)
    failed = []
    with contextlib.ExitStack() as stack:
        server = stack.enter_context(live_server(models="real-pages" in args.checks))
        chrome = stack.enter_context(headless_chrome()) if needs_chrome else None
        for name in args.checks:
            print(f"== {name}", flush=True)
            try:
                match name:
                    case "sweep":
                        checks.sweep(server)
                    case "real-pages":
                        checks.real_pages(server, chrome)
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
