# M8 — Interface pass

**Status:** in progress (early items shipped) · **ADRs:** 0001 (to be revisited)

## Goal

A stronger, more modern UI for organizing and information management once the data
model has settled.

## Shipped

- 2026-12-10 — Open without copying (any item title focuses an open tab or opens it in the
  browser you're using); Clean-up prunes duplicate copies.

## Iterations (outline — detailed when M7.3 lands)

- 8.1 Evaluate UI stacks for dense data (virtualized sortable/resizable tables, tree/outline
  views, drag-and-drop, command palette) → ADR superseding/amending ADR-0001
- 8.2 **Meaning workbench** — embeddings and clustering as one model with one interface
  (detailed below); then treemap/sunburst for Explore, timelines (added vs consumed)
- 8.3 Extension/sidebar pass: grouping modes, quick-tag, inline actions
- 8.4 Usability review against a real 800-tab session (user-led)

## 8.2 Meaning workbench (design, 2026-12-21)

Today the meaning features are separate screens over the same vectors: *search by meaning*
and *Similar to this* (embeddings), *Topics* on Discover and Explore (clustering). You can't
see why two pages are near each other, how sure a topic is, or how derived structure
compares with your own tags.

**One model, four layers** — each built on the one below, each explainable from it:

| Layer | What it is | Evidence shown |
|---|---|---|
| 1. Vectors | Each open page: one overall vector + one per section (headings, transcript moments) | which section, how much of the page is read |
| 2. Neighbours | Similarity between pages; a meaning search is a point among them | score, and the two sections that matched |
| 3. Topics | Clusters over the neighbours: core members + "also fits" (multi-topic) | cohesion, stability, the bar, near misses, naming terms |
| 4. Your structure | Tags, groups, stashes, accepted/dismissed suggestions | ground truth — compared against 2–3 |

**One page, "Meaning"** (open tabs by default, ADR-0013):

- **Map**: every open page as a dot in a 2-D layout of the same vectors (UMAP 2-D, computed
  in Python); colour by *topic*, *tag*, *site* or *age* — switching topic↔tag shows derived
  vs ground truth at a glance; multi-topic pages drawn with a split ring.
- **Click a page** → side panel: its topics (core / also fits via section …), nearest
  neighbours with scores and matching sections, its tags; actions: open/focus, tag, group.
- **Select an area** (lasso/brush) → the same actions on the selection.
- **Search by meaning** → the query appears as a marker; matches highlight; a similarity
  threshold slider shows where "related" stops.
- **Topics list**: rename, accept as tag, dismiss; per topic: why (terms, sites), stability,
  the bar and the closest pages outside it.
- **Operator panel**: model profile, coverage (read pages with sections, e.g. 22 of 90),
  last run's parameters, re-run with different ones (min size, reducer), catch-up and idle
  health — what `devtools discover` prints today, in the dashboard.

**Implementation** — Python computes everything (layout, neighbours, topics, bars) and serves
JSON; the browser only draws. The map needs one small client-side module (canvas scatter,
pan/zoom, lasso) — plain JS, no build step, or one vendored library if the user prefers;
decide by ADR amending ADR-0001.

**Acceptance**: on a real session, a page's topics, neighbours and tags are visible from one
click; a topic can be checked (why, how sure, what's just outside) and turned into a tag in
two clicks; derived topics and tags can be compared on the same map.

## Change log

- 2026-12-21 — 8.2 redesigned as the Meaning workbench (embeddings + clustering unified).

- 2026-12-10 — Plan created; first items shipped.
