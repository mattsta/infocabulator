"""Key phrases without a model: frequent informative 1–3-word phrases.

A first, explainable baseline (iterate in 7.9): phrases may not start or end with a
stop word, are scored by frequency × length bonus, and must appear at least twice
in longer texts.
"""

from __future__ import annotations

import re
from collections import Counter

from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS

_TOKEN = re.compile(r"[^\W\d_][\w'+#-]*", re.UNICODE)
_BREAK = re.compile(r"[.!?;:,()\[\]{}\"“”|/\n\t]+|\s[-–—]\s")
_STOP = frozenset(ENGLISH_STOP_WORDS) | {
    "also",
    "just",
    "like",
    "use",
    "used",
    "using",
    "new",
    # reference/page furniture common in extracted text
    "edit",
    "doi",
    "isbn",
    "issn",
    "pmid",
    "arxiv",
    "retrieved",
    "archived",
    "original",
    "print",
    "version",
    "page",
    "pages",
    "click",
    "link",
    "links",
    "http",
    "https",
    "www",
}


def key_phrases(text: str, top: int = 15) -> list[str]:
    counts: Counter[str] = Counter()
    total = 0
    # Phrases never cross punctuation and never contain stop words.
    for segment in _BREAK.split(text):
        words = [w.lower() for w in _TOKEN.findall(segment)]
        total += len(words)
        for n in (1, 2, 3):
            for i in range(len(words) - n + 1):
                gram = words[i : i + n]
                if any(w in _STOP or len(w) < 3 for w in gram):
                    continue
                counts[" ".join(gram)] += 1
    if not counts:
        return []
    # fold simple plurals into the singular when both occur ("tasks" → "task")
    for phrase in [p for p in counts if p.endswith("s") and p[:-1] in counts]:
        counts[phrase[:-1]] += counts.pop(phrase)
    minimum = 2 if total > 150 else 1
    scored = [
        (count * (1 + 0.6 * (phrase.count(" "))), phrase)
        for phrase, count in counts.items()
        if count >= minimum
    ]
    scored.sort(key=lambda s: (-s[0], s[1]))
    chosen: list[str] = []
    for _, phrase in scored:
        # skip a phrase wholly contained in one already chosen ("rust" after "rust book")
        if any(f" {phrase} " in f" {c} " for c in chosen):
            continue
        chosen.append(phrase)
        if len(chosen) == top:
            break
    return chosen
