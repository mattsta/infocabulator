# 0003 — Content-derived item keys; session-persisted tab UIDs

**Status:** Accepted (2026-12-10)

## Context

Firefox tab ids change on every restart, and restored-but-unloaded tabs often
report the URL as their title. Metadata must stay attached across restarts.

## Decision

Separate **what** (Item, keyed by content: `yt:<id>`, `ytpl:<id>`, normalized
`url:`) from **where** (Placement, keyed by `agent_id` + `tab_uid`).
`tab_uid`/`window_uid` are random UUIDs stored with
`browser.sessions.setTabValue/setWindowValue`, which Firefox restores with the
session. Duplicated tabs inherit values, so the extension re-mints a uid when
two live tabs claim the same one.

## Consequences

- Titles/tags/progress belong to the content and survive any tab churn.
- The same video open in 3 tabs is one item — duplicates become visible.
  − URL normalization rules must be conservative (dropping a meaningful query
  param would merge distinct pages); the tracking-param list is explicit.
