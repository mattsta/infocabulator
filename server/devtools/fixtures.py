"""Saved copies of the real pages ``e2e-real`` reads, so it runs offline and deterministically.

    uv run infocab-fixtures           # re-save every page (needs the internet and Chrome)

Each page is rendered in headless Chrome — what the extension's capture script would send —
with scripts and styles removed (the extractor ignores them), and stored gzipped under
``devtools/fixtures/pages/``. The sources and their licences are listed in that folder's
README; re-run this only to refresh them.
"""

from __future__ import annotations

import gzip
import re
import sys
from datetime import date
from pathlib import Path

PAGES = Path(__file__).resolve().parent / "fixtures" / "pages"
_STRIP = re.compile(r"<(script|style|noscript)\b[^>]*>.*?</\1>", re.S | re.I)


def name_of(url: str) -> str:
    """A stable file name for a URL."""
    return re.sub(r"[^A-Za-z0-9]+", "_", url.split("://", 1)[1]).strip("_") + ".html.gz"


def load(url: str) -> str:
    path = PAGES / name_of(url)
    if not path.exists():
        raise SystemExit(f"no saved copy of {url} — run `uv run infocab-fixtures`")
    return gzip.decompress(path.read_bytes()).decode()


def main() -> int:
    from .checks import SUBJECTS
    from .chrome import headless_chrome

    PAGES.mkdir(parents=True, exist_ok=True)
    urls = [u for pages in SUBJECTS.values() for u in pages]
    with headless_chrome() as chrome:
        for url in urls:
            html = _STRIP.sub("", chrome.html(url))
            (PAGES / name_of(url)).write_bytes(gzip.compress(html.encode(), mtime=0))
            print(f"  {name_of(url)}  {len(html) // 1024} KB")
    lines = [
        "# Saved pages for `make e2e-real`",
        "",
        f"Rendered copies of public pages, saved {date.today().isoformat()} by",
        "`uv run infocab-fixtures` (scripts and styles removed) so the check runs offline.",
        "",
        "- Wikipedia articles: © Wikipedia contributors, CC BY-SA 4.0",
        "  (https://creativecommons.org/licenses/by-sa/4.0/); each file is the article at its URL.",
        "- Python documentation: © Python Software Foundation, PSF License",
        "  (https://docs.python.org/3/license.html).",
        "",
        "| File | Source |",
        "| ---- | ------ |",
        *[f"| `{name_of(u)}` | {u} |" for u in urls],
        "",
    ]
    (PAGES / "README.md").write_text("\n".join(lines))
    print(f"saved {len(urls)} pages → {PAGES}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
