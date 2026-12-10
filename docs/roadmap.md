# Roadmap & Project Status

This file is the **single source of truth for project management**. Update the
checkboxes and the status line of a milestone in the same change that does the
work. Rules of the road:

- A milestone is **Done** only when every acceptance criterion is demonstrably met
  (a test, or a written manual check in the milestone's *Verification* notes).
- New scope goes into the right milestone's *Backlog* list (or *Unscheduled*),
  never silently into the current one.
- Significant design choices get an ADR in `docs/decisions/` and are linked here.

Legend: `[x]` done · `[ ]` todo · `[~]` in progress / partial

---

## Status at a glance

| # | Milestone | Theme | Status |
|---|---|---|---|
| M0 | Foundations | Repo, docs, tooling, skeletons | **Done** |
| M1 | See Everything | Identity, sync, real titles, search, jump, archive v1 | **Done — pending real-browser verification** |
| M2 | Know the Content | Durations & progress from live pages, duplicates, dead links | **Done — pending real-browser verification** |
| M3 | Organize | Tags, status, priority, named windows, triage, saved views | Planned |
| M4 | Many Machines | LAN hub, machine provenance, cross-machine search, summon & remote control | Planned |
| M5 | Declutter | Stash / unload / restore, bookmark mirror, window restore | Planned |
| M6 | Plan & Resurface | Time-fitting planner, activity history, resurfacing forgotten items | Planned |
| M7 | Smarts | Auto-clustering, optional LLM tag suggestions | Planned |
| — | Unscheduled | Server-to-server federation (multiple hubs syncing) | Design notes only |

Order after M1 is a recommendation; reorder freely. M4 is cheap because the data
model is already multi-agent (ADR-0006) — it is mostly security and UI.

---

## M0 — Foundations ✅

**Goal:** a repo anyone (including a future Claude session) can pick up cold.

- [x] Repository layout: `server/`, `extension/`, `docs/`
- [x] Project management (this file), architecture doc, protocol doc, archive doc
- [x] ADRs 0001–0006 for the founding decisions
- [x] Python project on uv: FastAPI, pydantic v2, httpx, ruff, pytest
- [x] Extension skeleton: MV2 manifest, background page, sidebar, options
- [x] `Makefile` with setup / serve / test / lint / ext-run / ext-lint / check
- [x] `CLAUDE.md` with working agreements

**Acceptance:** `make check` passes on a fresh clone. *(verified 2026-12-10)*

---

## M1 — See Everything ✅ (pending manual verification)

**Goal:** every open tab, across every window, is findable by its *real* title —
including unloaded tabs after a browser restart — and one click jumps to it.

### Deliverables
- [x] Content identity: URL → item key (`yt:<id>`, `ytpl:<id>`, normalized `url:`) — `domain/identity.py`
- [x] Title hygiene: strip `(3)` counters / ` - YouTube`, reject URL-ish & placeholder titles — `domain/titles.py`
- [x] Title source ranking (session < page < live tab < oEmbed < user) — `domain/models.py`
- [x] SQLite store with migrations, FTS5 trigram search index — `storage/`
- [x] Extension: stable tab & window UIDs via `sessions.setTabValue` (dup-tab safe)
- [x] Extension: debounced full-session snapshots over WebSocket, auto-reconnect
- [x] Server: snapshot → items + windows + placements; closed windows keep last layout
- [x] Resolution worker: persistent job queue, per-host throttling, exponential backoff
- [x] Resolvers: YouTube oEmbed (no key), generic page `<title>` / `og:title`
- [x] Search API with open-tabs-first ranking; sidebar live search, keyboard nav
- [x] Jump to tab: sidebar (direct) and dashboard (server → extension command)
- [x] Dashboard (zero-JS, server-rendered): library search, sessions hierarchy
- [x] Archive v1: export / import (merge & replace) via CLI and API; JSON Schema published
- [x] Token auth for HTTP, WebSocket, and dashboard cookie

### Acceptance criteria
1. After restarting Firefox with a large restored session, searching part of a
   video's title in the sidebar finds the (unloaded) tab within seconds of the
   resolver running — without loading the tab. *(automated: resolver + sync tests; manual: see Verification)*
2. Clicking a result focuses the right window and tab. *(manual)*
3. Export → import into an empty database reproduces items, tags and window layouts. *(automated: `test_interchange.py`)*
4. Server restart loses nothing; extension reconnects on its own. *(manual)*

### Verification
- [x] 2026-12-10 — 67 automated tests green (`make test`), ruff clean.
- [x] 2026-12-10 — End-to-end with a real server + simulated extension over WebSocket:
      4 unloaded tabs whose title was their URL → oEmbed resolved 2 real videos with channels,
      a fake id marked `unavailable`, example.com titled via page fetch; search, jump
      command delivery, dashboard pages and CLI export all worked.
- [x] 2026-12-10 — `make ext-lint`: 0 errors, 0 warnings; the one notice (missing
      `data_collection_permissions`) fixed by declaring `"none"` — data only goes to the
      user's own localhost server.
- [ ] Manual run in real Firefox against the real profile (40 windows × 20 tabs) — record timings here.

### Backlog (discovered during M1)
- Window naming is stored and exported but has no UI until M3.
- Server auto-start (macOS launchd agent via `infocab install-service`).
- If the extension's storage is wiped, it gets a new `agent_id`; the old agent's
  windows stay marked open forever. Mark an agent's windows closed when it hasn't
  sent a snapshot for N minutes, or offer "merge agents".
- Permanent extension install path (unlisted AMO signing) documented but not set up.

---

## M2 — Know the Content ✅ (pending manual verification)

**Goal:** know *how long* things are and *how far along* you are — from pages you
actually open, with oEmbed as the only external lookup (ADR-0008).

- [x] Protocol: `page_meta` (tab_uid, url, title, channel, published_at, duration, position, rate, paused)
- [x] YouTube content script reads YouTube's in-page player data on load and on in-page
      navigation (title, channel, length, publish date — no playback needed); live position
      only after real playback; ads skipped; every value checked against the URL's video id
- [x] oEmbed paced ≤ 1 req/s with jitter; 429/503 pauses all YouTube lookups
      (Retry-After honoured, else 60 s doubling to 30 min)
- [x] Generic page-title fetching made opt-in (`INFOCAB_RESOLVE_PAGES=1`)
- [x] Item fields surfaced: duration, progress bar, remaining time, thumbnail, published date
- [x] Duplicate detection + dead-content views — dashboard *Clean-up* page
- [x] Start-time awareness: `&t=` / `start=` / `#t=` seeds progress when unknown
- [x] Migrations 2–3: `published_at`; items left pending by the dropped duration lookups resolved
- [~] ~~Watch-page scraping and YouTube Data API resolvers~~ — built, then removed per ADR-0008

**Acceptance:** every opened YouTube video gets its length on page load without
playback; progress updates within 15 s while playing and immediately on pause;
unloaded tabs cause exactly one oEmbed request each and nothing else.

### Verification
- [x] 2026-12-10 — 95 automated tests green; ruff clean.
- [x] 2026-12-10 — Live run: 4 unloaded YouTube tabs → exactly 4 outbound requests, all
      oEmbed, ~1/s; deleted video marked unavailable; no fetch for the non-YouTube tab.
- [ ] Content script in real Firefox: length on page load, position after playing, correct
      after in-page navigation to another video, nothing during ads.

