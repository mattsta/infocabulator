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
| M2 | Know the Content | Durations, watch progress, duplicates, dead links | **Done — pending real-browser verification** |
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

**Goal:** know *how long* things are and *how far along* you are.

- [x] Protocol: `page_meta` message (tab_uid, url, title, channel, duration, position, rate, paused)
- [x] Content script for YouTube: player duration/position; skips ads; only reports when the
      player's video id matches the URL (SPA-navigation safe) — `extension/content/youtube.js`
- [x] Duration resolver via YouTube Data API v3 when `INFOCAB_YOUTUBE_API_KEY` is set
      (one request per video; batching 50/request is a possible later optimization)
- [x] Keyless watch-page resolver: title, channel, `lengthSeconds`, publish date, scoped to the
      page's own `videoDetails` so recommendations can't leak in
- [x] Item fields surfaced: duration, progress bar, remaining time, thumbnail, published date
- [x] Duplicate detection + dead-content views — dashboard *Clean-up* page
- [x] Start-time awareness: `&t=` / `start=` / `#t=` seeds progress when unknown
- [x] Migration 2: `published_at`; resolved videos without a duration re-queued; worker
      re-queues orphaned pending items on start (self-healing)

**Acceptance:** for ≥95% of open YouTube tabs, duration is known without loading
the tab; progress updates within 15 s of pausing a video.

### Verification
- [x] 2026-12-10 — 94 automated tests green; ruff clean.
- [x] 2026-12-10 — Live check of the keyless watch-page resolver: real titles, channels,
      durations and publish dates for real videos in 0.3–1.1 s each; nonexistent id handled.
      Found and fixed a bug on the way: real pages carry an early JSON-LD `"uploadDate"`
      that stopped the download before the player data (regression test added).
- [x] 2026-12-10 — End-to-end (real server, simulated extension, live YouTube): 5 unloaded
      tabs resolved in 2.6 s incl. durations; `&t=1m` → progress 60 s; `page_meta` → progress
      updated; duplicate shown on Clean-up.
- [ ] Content script in real Firefox (reads `movie_player.getVideoData()` via `wrappedJSObject`)
      — not yet exercised in a browser.
- [ ] Measure coverage (≥95% target) and total time on the real ~800-tab session.

### Notes
- Keyless cost: two youtube.com requests per video (oEmbed ~1 KB + watch page ~1.5 MB), at
  ≤4 requests/s → roughly 7 min and ~1 GB for 800 videos, once. An API key makes it one
  small request per video.

---

## M3 — Organize

**Goal:** turn the pile into a structure without decision fatigue.

- [ ] Hierarchical tags (`learn/rust/async`) — CRUD, rename (cascades), merge
- [ ] Item status lifecycle `inbox → queued → watching → done | dropped`; priority 0–3; notes
- [ ] Named windows with a purpose line ("Rust deep-dive")
- [ ] Tab context menu (`menus` API): tag, status, priority, move to named window
- [ ] Triage screen: one inbox item at a time, single-key actions
- [ ] Saved views ("points of view"): named filter + sort + grouping, included in archive
- [ ] Sidebar grouping modes: by window, by tag, by channel, by site
- [ ] Archive v1.1: `views` section (optional, backward compatible)

**Acceptance:** an inbox of 100 items can be triaged with the keyboard alone in
under 10 minutes; tags/status survive export → import.

---

## M4 — Many Machines

**Goal:** every browser on every machine in the house reports to one hub server;
search and audit everything in one place, and pull things between machines.
Design: ADR-0007 (hub-and-spoke on the LAN).

### Provenance
- [ ] `hello` gains `machine_label` (set in extension options, e.g. "Studio Mac") and
      `platform` (os/arch from `runtime.getPlatformInfo`) — additive, no protocol bump
- [ ] Server records each agent's machine, browser, profile label, last remote address, first/last seen
- [ ] Item sightings: which agents/machines an item was open on, first/last seen per agent
- [ ] UI everywhere shows "where": machine › browser › window › tab

### Hub networking & security
- [ ] Configurable bind (`INFOCAB_HOST=0.0.0.0`) with an explicit LAN-mode warning
- [ ] Per-device tokens: `infocab pair <name>` issues a token; list / revoke; the
      owner token stays local-only
- [ ] TLS option (local CA via mkcert, or run over Tailscale) so tokens aren't
      sent in clear text on the LAN
- [ ] Extension: server URL may be a LAN host — request host permission at runtime
      (`optional_permissions`) instead of granting all hosts up front
- [ ] Stale agents: mark windows closed when an agent is offline > N minutes (fixes M1 backlog item)

### Cross-machine actions
- [ ] Search/filter by machine and browser; "open on other machines" badges in the sidebar
- [ ] **Summon**: bring a tab from machine B into this browser (open here at the same
      position/progress; optionally close it there)
- [ ] **Send**: push a tab or a whole window to another machine
- [ ] Remote management: close / unload / move tabs on a connected remote agent
      (protocol ops `close`, `discard`, `open_window`, `move`), confirmation for bulk actions
- [ ] Offline agents: queue commands until the agent reconnects (with expiry)

**Acceptance:** two machines connected to one hub; a search shows both machines'
tabs with provenance; summoning a tab from the other machine opens it here and
(optionally) closes it there; a revoked device token is refused immediately.

---

## M5 — Declutter

**Goal:** close tabs without fear.

- [ ] Unload (`tabs.discard`) single / window / by filter
- [ ] Stash: close tab, keep item + position + progress; restore reopens at timestamp
- [ ] Stash a whole window → restorable named session
- [ ] Optional bookmark-folder mirror of stashes (Firefox Sync carries them)
- [ ] Restore windows from an archive into the browser (server → extension `open_window`)
- [ ] Bulk "gather": move all tabs matching a filter into one window
- [ ] Closed-window housekeeping: forget / archive old layouts

**Acceptance:** stash 300 tabs and restore any of them with correct position and progress.

---

## M6 — Plan & Resurface

**Goal:** match the backlog to the time you actually have, and stop things
vanishing just because they were saved a long time ago.

### Plan time
- [ ] Remaining time = (duration − progress) ÷ preferred playback rate
- [ ] "I have N minutes": value-weighted knapsack (priority, age, partial-progress boost)
- [ ] Weekly planner: user-defined time slots, first-fit-decreasing bin packing
- [ ] Backlog stats: total hours, by tag/channel/machine, trend over time

### History & resurfacing
- [ ] Activity log: added, opened, watched (progress deltas), triaged, tagged, stashed, closed
- [ ] Timeline view: what came in vs what got consumed, per week
- [ ] Resurfacing queue: forgotten items (old, untouched, still unwatched) offered a
      few at a time with keep / drop / schedule actions
- [ ] Weekly digest page: new this week, finished, stalled half-watched, oldest untouched
- [ ] Per-tag and per-channel views over time (what you keep saving vs actually watching)

**Acceptance:** given slots and a queue, produces a plan whose per-slot total never
exceeds the slot and explains what didn't fit; the digest lists items untouched for
more than 30 days.

---

## M7 — Smarts

- [ ] Auto-grouping suggestions by channel / site / title-term clustering
- [ ] Optional LLM tag suggestions (pluggable provider; off by default; local-first)
- [ ] "Similar to this" across the whole library

---

## Unscheduled — Server-to-server federation

M4 makes one hub serve many machines. Federation is the next step: several
independent hubs (e.g. home and work) syncing with each other. Hooks already in
place: per-server `instance_id`, agent-namespaced sessions, the archive as a
replication payload. Two-way sync needs per-field timestamps and a conflict
policy — decide in a future ADR.
