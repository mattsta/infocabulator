"""Extractive summaries (M7.9): the page's own sentences that best cover its key phrases.

No model: explainable and instant. Because a summary *is* page text, it is kept only
at the `full` retention level (ADR-0011).
"""

from __future__ import annotations

import re

_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(])")
MIN_WORDS, MAX_WORDS = 8, 60


def summarize(text: str, phrases: tuple[str, ...] | list[str], sentences: int = 3) -> str:
    candidates = [
        (i, s.strip())
        for i, s in enumerate(_SENTENCE.split(" ".join(text.split())))
        if MIN_WORDS <= len(s.split()) <= MAX_WORDS
    ]
    if not candidates:
        return ""
    keys = [p.lower() for p in phrases[:15]]

    def score(item: tuple[int, str]) -> float:
        position, sentence = item
        lowered = sentence.lower()
        coverage = sum(1 + p.count(" ") for p in keys if p in lowered)
        return coverage + 1.5 / (1 + position)  # gentle preference for the opening

    best = sorted(candidates, key=score, reverse=True)[:sentences]
    return " ".join(s for _, s in sorted(best))
