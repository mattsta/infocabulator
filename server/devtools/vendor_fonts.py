"""Self-host the eva-ui font faces: ``uv run python -m devtools.vendor_fonts``.

The dashboard must not make requests to outside services (no Google Fonts), so the faces
the themes use are downloaded once from the Fontsource mirror of Google Fonts (latin
subset, woff2), stored with their SIL Open Font License, and declared in ``fonts.css``.
Faces we don't use (Japanese mincho, flow listings) fall back to system fonts.
"""

from __future__ import annotations

from pathlib import Path

import httpx

DEST = Path(__file__).resolve().parents[1] / "src/infocabulator/api/static/vendor/fonts"
CDN = "https://cdn.jsdelivr.net/fontsource/fonts"

# (family as eva-ui names it, fontsource id, files: (weight or range, url suffix))
FACES = [
    (
        "Barlow Condensed",
        "barlow-condensed",
        [("500", "@latest/latin-500-normal"), ("700", "@latest/latin-700-normal")],
    ),
    ("Share Tech Mono", "share-tech-mono", [("400", "@latest/latin-400-normal")]),
    ("League Gothic", "league-gothic", [("400", "@latest/latin-400-normal")]),
    (
        "Archivo",
        "archivo",
        [("400", "@latest/latin-400-normal"), ("600", "@latest/latin-600-normal")],
    ),
    ("Geist", "geist", [("100 900", ":vf@latest/latin-wght-normal")]),
    ("Geist Mono", "geist-mono", [("100 900", ":vf@latest/latin-wght-normal")]),
]


EXTENSION = Path(__file__).resolve().parents[2] / "extension/vendor/fonts"


def copy_to_extension() -> None:
    import shutil

    if EXTENSION.exists():
        shutil.rmtree(EXTENSION)
    shutil.copytree(DEST, EXTENSION)


def main() -> None:
    import sys

    if "--extension-only" in sys.argv:  # copy what's already downloaded
        copy_to_extension()
        print(f"fonts → {EXTENSION}")
        return
    DEST.mkdir(parents=True, exist_ok=True)
    rules = ["/* Self-hosted faces for eva-ui (devtools/vendor_fonts.py). Latin subset. */"]
    with httpx.Client(follow_redirects=True, timeout=60) as http:
        for family, slug, files in FACES:
            for weight, suffix in files:
                name = f"{slug}-{weight.replace(' ', '-')}.woff2"
                response = http.get(f"{CDN}/{slug}{suffix}.woff2")
                response.raise_for_status()
                (DEST / name).write_bytes(response.content)
                rules.append(
                    f'@font-face {{ font-family: "{family}"; font-weight: {weight}; '
                    "font-style: normal; font-display: swap; "
                    f'src: url("{name}") format("woff2"); }}'
                )
                print(f"{name}: {len(response.content) // 1024} KB")
            licence = http.get(f"https://cdn.jsdelivr.net/npm/@fontsource/{slug}/LICENSE")
            if licence.status_code == 200:
                (DEST / f"{slug}.LICENSE.txt").write_text(licence.text)
    (DEST / "fonts.css").write_text("\n".join(rules) + "\n")
    copy_to_extension()
    print(f"fonts → {DEST} and {EXTENSION}")


if __name__ == "__main__":
    main()
