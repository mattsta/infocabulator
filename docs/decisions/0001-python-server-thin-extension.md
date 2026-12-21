# 0001 — Python server owns logic; extension is a thin bridge

**Status:** Accepted (2026-12-10)

## Context

We want modern, well-encapsulated code with minimal JS/TS. Browser APIs are only
reachable from an extension, but nothing else (identity rules, metadata
fetching, search, organization, export) needs to run in the browser. We also
want the data to outlive any one browser and be shareable across browsers later.

## Decision

A local Python server (FastAPI, pydantic v2, SQLite) owns all domain logic and
data. The extension is plain-JS ES modules with **no build step**, limited to:
tab/window identity, snapshots, executing commands, and a small search sidebar.
The dashboard is server-rendered HTML with no client JS.

_Amendment (M3, 2026-12-10):_ one ~20-line progressive-enhancement script,
`static/keys.js`, maps single keys to buttons marked `data-key` (keyboard triage).
Every page still works without it.

_Amendment (M3.2):_ `static/live.js` (~40 lines, also progressive enhancement) refreshes a
page region while typing by fetching the same server-rendered page and swapping the
region — the server stays the only producer of HTML.

## Consequences

- Logic is testable with pytest; one language for the domain.
- Data survives browser profile loss; multiple browsers can share one server.
  − The server must be running for search to work (sidebar shows a clear offline state).
  − A localhost API needs auth (token) — see architecture §5.
