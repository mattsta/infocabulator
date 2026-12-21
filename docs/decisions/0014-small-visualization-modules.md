# 0014 — Small plain-JS visualization modules for the dashboard

**Status:** Accepted (2026-12-21) · amends ADR-0001

## Context

ADR-0001 keeps logic in Python and the browser thin. The Meaning map (M8.2) needs
interaction no server-rendered page can give: drawing hundreds of points, pan/zoom, hover,
lasso selection.

## Decision

The dashboard may include **small, single-purpose plain-JS modules** for visualization
(`static/meaning.js`): no build step, no framework, no third-party library. They only draw
and route input. Everything else stays in Python — layout, grouping, colours' meaning,
scores, placements — served as JSON or as **server-rendered HTML fragments** that the module
swaps in. Colours come from CSS variables validated with the dataviz palette checks (a
scatter keeps at most three categorical colours apart for every reader; the rest is neutral,
with direct text labels so identity never relies on colour alone).

## Consequences

- One new browser file (~350 lines) instead of a toolchain; testable end to end with real
  input (`devtools meaning`).
- A future need beyond this (virtualized tables, graphs) is a new ADR, not a silent drift.
