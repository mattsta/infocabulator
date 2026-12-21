"""What would Split do to each topic? Dry run on a copy of a library (never the original).

    uv run python -m devtools.topic_split [--library PATH] [--topic WORDS]

For every topic of the latest run: the split options Discover → Split… would offer, cleanest
first, with the pages in each group — to judge the split rule on real data.
"""

from __future__ import annotations

import argparse
import sqlite3
import tempfile
from pathlib import Path

import numpy as np

from infocabulator.config import Settings
from infocabulator.services.topics import TopicService
from infocabulator.storage import Store


def copy_of(library: Path, into: Path) -> Path:
    """A consistent copy via SQLite's online backup (the server may be running)."""
    target = into / "library.sqlite3"
    source = sqlite3.connect(f"file:{library}?mode=ro", uri=True)
    with sqlite3.connect(target) as dest:
        source.backup(dest)
    source.close()
    return target


def neighbours(store: Store, profile: str, keys: list[str], title) -> None:
    """Each page's 3 most similar pages in the topic (are there real sub-groups?)."""
    matrix = store.vectors.matrix(profile, pooled=True)
    index = {k: i for i, k in enumerate(matrix.keys)}
    keys = [k for k in keys if k in index]
    vecs = matrix.vectors[[index[k] for k in keys]]
    sims = vecs @ vecs.T
    np.fill_diagonal(sims, -1)
    print(f"   similarity: median {np.median(sims[sims > -1]):.2f}")
    for i, k in enumerate(keys):
        near = ", ".join(
            f"{title(keys[j])[:24]} {sims[i, j]:.2f}" for j in np.argsort(-sims[i])[:3]
        )
        print(f"      {title(k)[:34]:<34} → {near}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--library", type=Path, default=Settings.from_env().db_path)
    parser.add_argument("--topic", default="", help="only topics whose name contains this")
    parser.add_argument(
        "--neighbours", action="store_true", help="each page's 3 closest pages in the topic"
    )
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="infocab-split-") as tmp:
        store = Store.open(copy_of(args.library, Path(tmp)))
        run = store.topics.latest()
        if run is None:
            print("no topic run in that library")
            return 1
        service = TopicService(store, run.profile)
        for t in run.topics:
            if args.topic.lower() not in t.title.lower():
                continue
            _, options = service.split_options(t.cluster)
            items = store.items.get_many([k for k, _ in t.members])

            def title(k: str, items=items) -> str:
                return items[k].display_title[:70] if k in items else k

            print(f"\n== {t.title}  ({len(t.members)} pages, cohesion {t.cohesion:.2f})")
            if args.neighbours:
                neighbours(store, run.profile, [k for k, _ in t.members], title)
            if not options:
                print("   no clean split")
            for n, o in enumerate(options, 1):
                print(f"   option {n}: separation {o.score:.3f}")
                for name, group in o.groups:
                    print(f"     [{name or 'no shared words'}]  {' | '.join(map(title, group))}")
                if o.loose:
                    print(f"     [left out]  {' | '.join(map(title, o.loose))}")
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
