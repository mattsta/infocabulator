# 0017 — Splitting a topic is your choice, stored as page groups

**Status:** Accepted (2026-12-21)

## Context

Topics come from clustering meaning vectors (ADR-0012, M7.8). On real pages a topic can mix
unrelated things — one held a group of startup blog posts together with the pages of an
unrelated errand (reviews, a booking widget, map directions). Splitting it automatically was
tried on those pages: average linkage was
fooled by near-empty "hub" pages close to everything; neighbour-graph (spectral) clustering
found the human split but ranked it third. No single automatic rule was right, and re-rolling
the clustering would just give a different wrong answer.

## Decision

1. **Offer, don't decide.** Discover → Split… shows the ways a topic's pages separate
   (two methods, 2–4 groups, pages that fit another group better left out, ranked by
   silhouette × share kept), each group named and listed in full, plus picking pages by hand.
   Nothing changes until you choose — the same rule as every Discover suggestion.
2. **Store the choice, not the parameters.** A split is saved as the topic's pages and the
   groups you chose (`SplitRecord`). After every clustering it is re-applied to the cluster
   that is the same topic (shared pages); new pages join the nearest group; pages you left
   out stay out. Re-running the clustering can't undo your decision.
3. **One global knob** for granularity — Topic detail (broader / automatic / finer) — instead
   of per-topic parameters.

## Consequences

- Topics stay as you shaped them across refreshes; "Merge split topics back" forgets every
  split.
- Splits are stored in `meta` (at most 50), not in the schema; a stale split (its pages
  gone) simply stops applying.
- The quality of the options depends on the meaning vectors; `devtools.topic_split` shows
  what would be offered for every topic, on a copy, to judge changes to the rule.
