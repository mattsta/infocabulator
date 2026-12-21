# 0015 — eva-ui as the dashboard's UI kit, with our own layout system

**Status:** Accepted (2026-12-21) · supersedes the hand-written `style.css`; amends ADR-0014

## Context

The dashboard grew page by page on a small hand-written stylesheet: no grid, no shared page
anatomy, controls placed ad hoc (the user: "You're not using a grid system. You're not using
a design system."). The user's own UI kit, eva-ui — plain CSS and ES modules, no build step,
six themes — was designed for exactly this kind of control-room interface.

## Decision

1. **Vendor eva-ui** privately into `api/static/vendor/eva-ui/` (css, js, licence; not the
   opt-in WebGPU post layer, demos, docs site or tests). `devtools.vendor_eva` copies it and
   records the source commit in `VENDORED.md`. Never edit vendored files.
2. **Self-host the fonts** (`static/vendor/fonts/`, latin woff2 + SIL OFL licences, our own
   `@font-face`) via `devtools.vendor_fonts` — the dashboard makes no request to Google or
   any other outside service.
3. **Our layout system** in `static/app.css`, unlayered (beats eva-ui's `@layer eva`), using
   only eva tokens: spacing scale, app shell (top bar with section nav, status strip), page
   anatomy (kicker, title, description, actions; sub-navigation), a 12-column grid with
   `span-N` panels, toolbars of `.eva-field`s, tiles, lists, tables, heat tables, the map.
4. **eva-ui components everywhere**: `eva-btn`, `eva-input`/`eva-textarea`/`select.eva-input`
   (native select: eva's customizable select needs a Chrome-only feature), `eva-seg`,
   `eva-slider`, `eva-table`, `eva-badge`, `eva-alert`, `eva-collapsible`, `eva-stat-tile`,
   `eva-progress`.
5. **Themes**: all six, chosen in the status strip, kept in a cookie so the server renders
   the right one (no flash). Default: `original`.
6. **Map colours per theme**: three slots validated all-pairs on each coloured theme's
   surface; grayscale themes use three grays; every slot also has its own shape.

7. **Reading text uses a standard face** (user, 2026-12-21: the condensed face "is too
   compressed and squishy"): `--read` is the system UI font (Geist in Modern/Mono) for
   titles, lists, tables and descriptions; eva's telop face only for labels, buttons, nav.

## Consequences

- One page anatomy and grid for every page; pages differ in content, not in structure.
- The UI follows the kit's future improvements by re-vendoring.
- `devtools pages` screenshots every page in every theme and fails on script errors.
