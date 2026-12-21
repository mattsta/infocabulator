# 0013 — Only open tabs matter: active by default everywhere; history expires

**Status:** Accepted (2026-12-21)

## Context

Every tab URL the extension ever sees becomes an item. Left running for months or years,
that is de facto everything ever visited — a page open for one second, every `?bbox=` a map
app rewrote, every dashboard search. Until 0.8.3 most views, counts, suggestions and
background jobs covered _all_ items, with "open" as an optional filter (`is:open`). On the
real library, 137 open tabs sat among ~460 closed items: Discover mixed them, topics formed
around history, the header counted it, and the embedding/lookup jobs worked on it.

The user: "We only care about what is actively open … only active things by default
everywhere."

## Decision

1. **One definition.** `storage/active.py` defines _active_: open as a tab in a window that
   is open now. SQL uses `active_sql()`; Python uses `Store.active` (`ActiveItems`).
   Nothing else re-derives it (a test fails if item code checks `windows.is_open` itself).
2. **Active is the default everywhere.** The query model has a `scope` (`ACTIVE` default,
   `CLOSED`, `ANY`) instead of an optional open filter. Every search, list, count and
   suggestion — Library, Explore, Discover, Plan, Review, Triage, Tags, header, `/api/search`,
   `/api/status`, sidebar — shows active items unless the query says `is:closed` / `is:any`
   (or a visible switch does). `is:stashed` alone means any scope (stashed tabs are closed).
3. **Background work is active-only.** Embedding catch-up, oEmbed title lookups and topic
   finding never process history.
4. **History expires.** Housekeeping forgets closed items that were never curated (no tags,
   notes, priority, status change, stash) once they have been closed for
   `INFOCAB_HISTORY_DAYS` (default 30; `0` keeps everything). Curated items are kept.
   History is visible only as a count ("N in history") linking to `is:closed`.

Export stays complete (a backup includes the history that is still kept).

## Consequences

- The library stays proportional to what is open, not to how long the extension has run.
- Searches never surface pages you closed months ago unless you ask (`is:any`).
- Forgetting is irreversible for untouched history; anything worth keeping is kept by
  touching it (a tag is enough), and the window can be widened or disabled.
- Tests that created items without open tabs now open them first — the real precondition.
