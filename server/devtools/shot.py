"""Screenshot any page in headless Chrome: ``uv run python -m devtools.shot URL OUT``.

``--serve DIR`` serves a directory on a free local port first (URL is then a path, e.g.
``/site/index.html``) — for looking at static references such as a UI kit's docs.
``--theme`` appends ``?theme=`` (eva-ui pages read it). ``--console`` prints the page's
console errors.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import http.server
import threading
from pathlib import Path

from .chrome import headless_chrome
from .harness import free_port


@contextlib.contextmanager
def serve(directory: Path):
    port = free_port()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(directory))
    handler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(prog="devtools.shot", description=__doc__)
    parser.add_argument("url")
    parser.add_argument("out", type=Path)
    parser.add_argument("--serve", type=Path)
    parser.add_argument("--theme", action="append", default=[])
    parser.add_argument("--width", type=int, default=1400)
    parser.add_argument("--height", type=int, default=1000)
    args = parser.parse_args()
    with contextlib.ExitStack() as stack:
        base = stack.enter_context(serve(args.serve)) if args.serve else ""
        chrome = stack.enter_context(headless_chrome())
        for theme in args.theme or [None]:
            url = (
                base
                + args.url
                + (f"{'&' if '?' in args.url else '?'}theme={theme}" if theme else "")
            )
            out = (
                args.out.with_name(f"{args.out.stem}-{theme}{args.out.suffix}")
                if theme
                else args.out
            )
            chrome.screenshot(url, out, width=args.width, height=args.height)
            print(out)


if __name__ == "__main__":
    main()
