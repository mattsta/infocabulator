# 0002 — SQLite + FTS5 trigram for storage and search

**Status:** Accepted (2026-12-10)

## Context

Thousands to low hundreds-of-thousands of items, single user, local. Need
substring-style "I remember part of the title" search.

## Decision

stdlib `sqlite3`, WAL mode, hand-written repositories (no ORM), migrations via
`PRAGMA user_version`. Search uses an FTS5 virtual table with
`tokenize='trigram'`, owned exclusively by `SearchIndex`; repositories notify it
after mutations.

## Consequences

- Zero external services; one file to back up.
- Trigram gives substring + case-insensitive matching for free.
  − Terms shorter than 3 chars can't use the index (fall back to LIKE scan — fine at this scale).
  − No fuzzy/typo tolerance yet; revisit (e.g. spellfix or rapidfuzz re-rank) if needed.
