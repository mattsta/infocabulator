"""Copy eva-ui into the dashboard's static files: ``uv run python -m devtools.vendor_eva SRC``.

eva-ui is our private, vendored UI kit (ADR-0015). This copies ``css/`` and ``js/`` from a
checkout of it (without the opt-in WebGPU post layer), its licence, and records the source
commit in ``VENDORED.md``. Re-run to update; review the diff like any other change.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

DEST = Path(__file__).resolve().parents[1] / "src/infocabulator/api/static/vendor/eva-ui"
EXTENSION = Path(__file__).resolve().parents[2] / "extension/vendor/eva-ui"  # CSS only
SKIP = {"post", "post-layer.js"}  # WebGPU glow layer: opt-in upstream, not used here


def copy(src: Path, dest: Path = DEST) -> str:
    if not (src / "css/eva.css").exists() or not (src / "js/eva.js").exists():
        raise SystemExit(f"{src} is not an eva-ui checkout (no css/eva.css, js/eva.js)")
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    ignore = shutil.ignore_patterns(*SKIP, ".DS_Store")
    shutil.copytree(src / "css", dest / "css", ignore=ignore)
    shutil.copytree(src / "js", dest / "js", ignore=ignore)
    shutil.copy2(src / "LICENSE", dest / "LICENSE")
    commit = (
        subprocess.run(
            ["git", "-C", str(src), "log", "-1", "--format=%h %s"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        or "unknown"
    )
    (dest / "VENDORED.md").write_text(
        f"""# eva-ui (vendored)

Private copy of eva-ui, the project's UI kit (ADR-0015). Do not edit files here:
override in `static/app.css` (unlayered rules beat eva-ui's `@layer eva`).

- Source: `{str(src).replace(str(Path.home()), "~")}`
- Commit: {commit}
- Copied: {datetime.now(UTC):%Y-%m-%d}
- Left out: the opt-in WebGPU post layer (`js/post/`, `js/components/post-layer.js`);
  demos, docs site and tests. Fonts are self-hosted separately (`static/vendor/fonts/`).

Update: `uv run --project server python -m devtools.vendor_eva <path to eva-ui>`.
"""
    )
    return commit


def copy_css_to_extension(source: Path = DEST, dest: Path = EXTENSION) -> None:
    """The extension's pages (sidebar, options) use eva-ui's CSS only — no JS (thin)."""
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(source / "css", dest / "css")
    shutil.copy2(source / "LICENSE", dest / "LICENSE")
    shutil.copy2(source / "VENDORED.md", dest / "VENDORED.md")


def main() -> None:
    parser = argparse.ArgumentParser(prog="devtools.vendor_eva", description=__doc__)
    parser.add_argument("src", type=Path)
    args = parser.parse_args()
    commit = copy(args.src.expanduser().resolve())
    copy_css_to_extension()
    files = sum(1 for p in DEST.rglob("*") if p.is_file())
    print(f"vendored eva-ui {commit} → {DEST} ({files} files)")


if __name__ == "__main__":
    main()
