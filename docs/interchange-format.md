# Interchange Format — `infocabulator.archive` v1

A single JSON document capturing everything you have organized: items and
their metadata, the tag hierarchy, and the window/tab layout of every browser
profile the server has seen. It is the backup format, the migration format,
and (later) the replication payload between machines.

- Models: `server/src/infocabulator/interchange/archive.py` (source of truth)
- JSON Schema: `docs/schemas/archive-v1.schema.json` (`infocab schema` regenerates it)

## Shape

```jsonc
{
  "format": "infocabulator.archive",
  "version": 1,
  "exported_at": "2026-12-10T12:00:00Z",
  "source": {
    "app": "infocabulator",
    "app_version": "0.1.0",
    "instance_id": "uuid",
  },
  "tags": [{ "path": "learn/rust", "color": null, "description": "" }],
  "items": [
    {
      "key": "yt:dQw4w9WgXcQ",
      "kind": "video",
      "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
      "title": "…",
      "title_source": "oembed",
      "channel": "…",
      "thumbnail_url": "…",
      "duration_sec": 213,
      "progress_sec": null,
      "published_at": "2009-10-25T06:57:33Z",
      "status": "inbox",
      "priority": 0,
      "notes": "",
      "tags": ["learn/rust"],
      "resolution": "resolved",
      "added_at": "…",
      "updated_at": "…",
      "last_seen_at": "…",
    },
  ],
  "agents": [
    {
      "agent_id": "uuid",
      "label": "",
      "browser": "Firefox 146.0",
      "last_seen_at": "…",
      "windows": [
        {
          "window_uid": "uuid",
          "name": "",
          "purpose": "",
          "is_open": true,
          "last_seen_at": "…",
          "tabs": [
            {
              "tab_uid": "uuid",
              "index": 0,
              "item_key": "yt:…",
              "url": "…",
              "pinned": false,
            },
          ],
        },
      ],
    },
  ],
}
```

## Import semantics

`infocab import FILE --mode merge|replace` or `POST /api/import?mode=…`

**replace** — wipe items, tags, agents, windows, placements; then load.

**merge** (default) — per item:

- new key → inserted as-is
- existing key →
  - title: offered with its `title_source`; ranking decides (see architecture §4.2)
  - channel / thumbnail / duration: fill if missing
  - progress: max of both
  - status / priority / notes: taken from whichever side has the newer `updated_at`
  - tags: union
- tags: created if missing
- windows/tabs: upserted under their original `agent_id`; imported windows are
  marked **closed** (they describe another place/time, not this browser now)

## Compatibility rules

- Readers reject unknown `format` or a higher major `version`.
- Unknown fields are ignored, so v1 readers can read v1.x archives.
- v1.1 (M2): optional item `published_at`.
- v1.2 (M4): optional agent `machine` and `platform`.
- v1.5 (M6): optional item `focus_sec` (attention), `watch_sec` (played), `snoozed_until`.
- v1.4 (M3.2): optional item `first_opened_at` (tab-open stamp) and `last_viewed_at`
  (browser lastAccessed).
- v1.3 (M5): optional top-level `stashes`:
  `[{ "name", "purpose", "source", "created_at", "entries": [{ "item_key", "url", "pinned", "stashed_at" }] }]`;
  merged by name on import (entries for known items appended once).
- v1.1 (M3): optional top-level `views`: `[{ "name", "query", "description", "columns" }]` —
  `query` uses the search language (`#tag is:queued sort:-added …`); `columns` lists dashboard
  column keys (empty = default set).
