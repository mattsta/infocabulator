# Roadmap & Project Status

This file is the **single source of truth for project management** — the index. Active
milestones have detailed, iterative plans in [`plans/`](plans/README.md). Update the
checkboxes and the status line of a milestone in the same change that does the
work. Rules of the road:

- A milestone is **Done** only when every acceptance criterion is demonstrably met
  (a test, or a written manual check in the milestone's _Verification_ notes).
- New scope goes into the right milestone's _Backlog_ list (or _Unscheduled_),
  never silently into the current one.
- Significant design choices get an ADR in `docs/decisions/` and are linked here.

Legend: `[x]` done · `[ ]` todo · `[~]` in progress / partial

---

## Status at a glance

| #   | Milestone            | Theme                                                                                 | Status                                       |
| --- | -------------------- | ------------------------------------------------------------------------------------- | -------------------------------------------- |
| M0  | Foundations          | Repo, docs, tooling, skeletons                                                        | **Done**                                     |
| M1  | See Everything       | Identity, sync, real titles, search, jump, archive v1                                 | **Done — pending real-browser verification** |
| M2  | Know the Content     | Durations & progress from live pages, duplicates, dead links                          | **Done — pending real-browser verification** |
| M3  | Organize             | Tags, status, priority, named windows, triage, saved views, two-way bridge            | **Done — pending real-browser verification** |
| M4  | Many Machines        | LAN hub, machine provenance, cross-machine search, summon & remote control            | **Done — pending real-network verification** |
| M5  | Declutter            | Stash / unload / restore, gather, window restore                                      | **Done — pending real-browser verification** |
| M6  | Plan & Resurface     | Time-fitting planner, activity history, resurfacing forgotten items                   | **Done — pending real-browser verification** |
| M7  | Know the pages       | Full page capture & extraction, then mechanical + semantic structure                  | **Done — pending real-browser verification** |
| M8  | Interface pass       | Modern UI libraries, richer visualizations, extension UX                              | In progress                                  |
| M9  | Production readiness | Backups, undo, service, doctor, fresh topics, live UI, palette, scale (islands first) | Done 0.12.0 — awaiting local verification    |

**Release checkpoint 0.9.0 (2026-12-21):** only open tabs matter by default everywhere; history expires (ADR-0013). Earlier: **0.8.1 (2026-12-21):** M0–M7 complete and verified in a real Firefox; see `CHANGELOG.md`. Automated gate: `make check`, `make e2e`, `make e2e-real`, `make e2e-firefox`; what remains manual is `docs/runbook.md` §8.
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

**Acceptance:** `make check` passes on a fresh clone. _(verified 2026-12-10)_

---

## M1 — See Everything ✅ (pending manual verification)

**Goal:** every open tab, across every window, is findable by its _real_ title —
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
   resolver running — without loading the tab. _(automated: resolver + sync tests; manual: see Verification)_
2. Clicking a result focuses the right window and tab. _(manual)_
3. Export → import into an empty database reproduces items, tags and window layouts. _(automated: `test_interchange.py`)_
4. Server restart loses nothing; extension reconnects on its own. _(manual)_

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

**Goal:** know _how long_ things are and _how far along_ you are — from pages you
actually open, with oEmbed as the only external lookup (ADR-0008).

- [x] Protocol: `page_meta` (tab_uid, url, title, channel, published_at, duration, position, rate, paused)
- [x] YouTube content script reads YouTube's in-page player data on load and on in-page
      navigation (title, channel, length, publish date — no playback needed); live position
      only after real playback; ads skipped; every value checked against the URL's video id
- [x] oEmbed paced ≤ 1 req/s with jitter; 429/503 pauses all YouTube lookups
      (Retry-After honoured, else 60 s doubling to 30 min)
- [x] Generic page-title fetching made opt-in (`INFOCAB_RESOLVE_PAGES=1`)
- [x] Item fields surfaced: duration, progress bar, remaining time, thumbnail, published date
- [x] Duplicate detection + dead-content views — dashboard _Clean-up_ page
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

---

## M3 — Organize ✅ (pending manual verification)

**Goal:** turn the pile into a structure without decision fatigue, and let the
dashboard drive the browser (ADR-0009).

### Two-way bridge

- [x] Commands are request/response; dashboard shows what the browser actually did
- [x] `hello.capabilities` (e.g. `tab_groups`) — UI only offers supported actions
- [x] New primitives: `set_window_title` (window name in the title bar, restored on
      reconnect), `group_tabs` / `ungroup_tabs` (native Firefox tab groups)
- [x] Tag hierarchy projected onto a native tab group: "Group tabs" on the Tags page or
      for any search ("gather everything matching this into one group")

### Organizing

- [x] Hierarchical tags: add/remove, rename/move a whole subtree (merges), delete subtree,
      usage counts incl. descendants — dashboard _Tags_ page
- [x] Status `inbox → queued → watching → done | dropped`, priority 0–3, notes, user title
      (never overwritten; empty hands back to automatic) — item page (✎)
- [x] Named windows with a purpose line — _Sessions_ page
- [x] Tab right-click menu: status, priority, most-used tags, "Organize in dashboard…"
- [x] Triage screen: one inbox item at a time (open tabs first, then oldest), single keys
      `q w d x 3 s`, `t` to type tags
- [x] Query language everywhere (sidebar, dashboard, views):
      `terms #tag is:queued is:open kind:video p:2 sort:length`
- [x] Saved views ("points of view"): named queries, shown as a nav bar; archive v1.1 `views`
- [ ] Sidebar grouping modes (by window / tag / channel / site) → moved to backlog

**Acceptance:** an inbox of 100 items can be triaged with the keyboard alone in
under 10 minutes; tags/status/views survive export → import; naming a window and
grouping a tag are visible in Firefox.

### Verification

- [x] 2026-12-10 — 114 automated tests green; ruff clean.
- [x] 2026-12-10 — Real server + simulated browser: triage advanced to the next item,
      "Group tabs" sent `group_tabs` with exactly the matching tab, naming a window sent
      `set_window_title`, both answered and confirmed in the dashboard; all pages 200.
- [ ] Real Firefox: right-click menu, window title prefix, native tab group creation
      (needs a Firefox with the tab-groups extension API), triage timing on a real inbox.

### Backlog

- Sidebar grouping modes; sidebar quick-tag input.
- Tag colours/descriptions editing UI (stored and exported already).

### M3.1 — Scalable views (from usability feedback, 2026-12-10)

- [x] Library columns are configurable (thumbnail, title, channel, site, status, priority,
      tags, length, watched %, left, added, updated, last open, last viewed, published, where);
      "make default"; saved views remember their columns (archive `views[].columns`)
- [x] Every sortable column header sorts; click again to reverse; the active sort and its
      direction are always stated. Sort syntax `sort:added` / `sort:-title` / `sort:+accessed`;
      empty values always last
- [x] Match count + paging ("show 200 more")
- [x] `site:` filter (subdomains included, `www.` ignored)
- [x] _Explore_ page: the same items as collapsible trees by tag hierarchy, domain →
      subdomain → section (YouTube: channel), channel, date added (year → month → day),
      status → priority, browser → window; counts, total length, open counts, bars sized by
      count or length; "list" links jump to the filtered library
- [x] Dashboard login link accepts `next=` for deep links
- [x] Verified: 141 tests; screenshots of Library (columns/sort) and Explore (domain tree)
      rendered in headless Chrome against a real server with live oEmbed data

### M3.2 — Live views & ground-truth dates (from usability feedback, 2026-12-10)

- [x] Library and Explore update live while typing and when a dropdown changes (no submit);
      region swap keeps focus, URL stays shareable, works without JS (`static/live.js`)
- [x] Ground-truth browser dates kept on the item: **last viewed** (Firefox lastAccessed,
      survives closing/stashing) and **tab opened** (stamped by the extension from now on;
      tabs predating the stamp are "unknown", never guessed); migration 8 backfills last viewed
- [x] Date filters for any date: `added:7d`, `opened:>2w`, `viewed:<30d`, `published:>1y`
      (`idle:` = `viewed:>`); sorts `opened`, `viewed`
- [x] Explore trees by tracked / opened / last viewed / published date (newest first, unknown last)
- [x] Columns: "Added" → **Tracked**; new **Opened**; every date column explains its source
- [x] `/` focuses the search box on Library and Explore
- [x] Verified in real headless Chrome via DevTools protocol: typing narrows the tree, dropdown
      redraws it by date, URL updates, no reload, focus kept; Library live too

---

## M4 — Many Machines ✅ (pending real-network verification)

**Goal:** every browser on every machine in the house reports to one hub server;
search and audit everything in one place, and pull things between machines.
Design: ADR-0007 (hub-and-spoke on the LAN).

### Provenance

- [x] `hello` gains `machine` (set in extension options, e.g. "Studio Mac") and `platform`
      (os/arch) — additive, no protocol bump
- [x] Server records each browser's machine, platform, last remote address, first/last seen
- [x] Item sightings: which browsers/machines an item was open on, first/last seen per browser
      (backfilled from existing placements on upgrade)
- [x] "Where" reads machine › window everywhere (dashboard, sidebar, API `placements[].where`)

### Hub networking & security

- [x] `INFOCAB_HOST=0.0.0.0` with startup notice; loud warning when exposed without TLS
- [x] Per-device tokens: `infocab pair NAME` / `devices` / `revoke`, dashboard _Devices_ page,
      `/api/devices`; tokens stored as SHA-256 only, shown once
- [x] Owner token accepted **only from loopback**; device management owner-only
- [x] TLS: `INFOCAB_TLS_CERT` / `INFOCAB_TLS_KEY` (e.g. mkcert); extension uses wss/https
- [x] Extension asks for host permission for a non-local hub at runtime (`optional_permissions`)
- [x] Stale browsers: windows closed after `INFOCAB_STALE_AGENT_HOURS` (72) of silence,
      layouts kept (fixes M1 backlog item)

### Cross-machine actions

- [x] `on:<machine>` filter; sidebar shows "on Studio Mac › Window 2" for tabs elsewhere
- [x] **Summon**: open an item here resuming videos (`&t=`); optionally close it everywhere else
      (sidebar Enter / Shift+Enter, dashboard item page, `/api/actions/summon`)
- [x] **Send window**: recreate a window (same tabs/order, unloaded except the first) on another
      machine, keep its name; optionally close the source
- [x] Remote close / unload of tabs on any browser (`close`, `discard` ops)
- [x] Offline browsers: queueable commands wait in an outbox and are delivered on reconnect
      (`INFOCAB_COMMAND_TTL_HOURS`, 24); focus commands are never queued
- [x] `command_result.data` (e.g. new `window_uid` from `open_window`)
- [x] Archive v1.2: agents carry `machine` / `platform`

**Acceptance:** two machines connected to one hub; a search shows both machines'
tabs with provenance; summoning a tab from the other machine opens it here and
(optionally) closes it there; a revoked device token is refused immediately.

### Verification

- [x] 2026-12-10 — 153 automated tests green; ruff clean.
- [x] 2026-12-10 — Real server over **TLS** (self-signed), two simulated browsers, one presenting
      as 192.168.1.20: owner token 200 locally / 401 remotely; device token 200 remotely / 403 on
      device management; provenance recorded; `on:studio` matched; summon opened on the laptop
      and closed on the studio; offline unload queued; revoked token refused.
- [ ] Two real machines on the LAN with real Firefox (permission prompt, wss through mkcert).

### Notes

- A **reverse proxy on the hub machine** (e.g. `tailscale serve`, nginx) makes remote requests
  arrive from 127.0.0.1. It must send `X-Forwarded-For` (uvicorn trusts it only from loopback),
  otherwise remote callers would look local and the owner token would work remotely.

---

## M5 — Declutter ✅ (pending real-browser verification)

**Goal:** close tabs without fear. Every destructive action **records first, then closes**.

- [x] Stash a tab, a whole window, or everything matching a search into a named stash
      (item, order, resume URL with video position, pinned, where it came from)
- [x] Restore a whole stash as a named window in any browser/machine (unloaded tabs except
      the first; stash removed unless "keep a copy"), or a single item
- [x] Restore closed/imported window layouts into any browser (Sessions → closed windows)
- [x] Unload (`discard`) / gather into one window (`move_tabs`) everything matching a search
- [x] `idle:30d` (not viewed for N d/w/mo/y) and `is:stashed` filters; "⧉ stash" badges
- [x] Offline browsers: stash is recorded immediately, the close waits in the outbox
- [x] Closed-window housekeeping: forget one layout, or all closed layouts older than N days
- [x] Archive v1.3: `stashes` (merge by name on import)
- [ ] Optional bookmark-folder mirror of stashes → backlog (needs `bookmarks` permission;
      decide with the M8 extension pass)

**Acceptance:** stash 300 tabs and restore any of them with correct position and progress.

### Verification

- [x] 2026-12-10 — 178 automated tests green; ruff clean.
- [x] Found and fixed a **serious bug** while testing: free-text terms were ignored by bulk
      browser actions (stash/unload/gather/group by search would have hit every tab matching
      the _other_ filters). The finder now always applies full-text itself; regression tests
      for stash and group.
- [x] Real server + simulated browser: named window stashed by query (4 videos, resume at 1:35),
      Stash page rendered and screenshot-checked.
- [ ] Real Firefox: stash/restore a 300-tab window; `move_tabs`, lazily-loaded restored tabs.

---

## M6 — Plan & Resurface ✅ (pending real-browser verification)

**Goal:** match the backlog to the time you actually have, and stop things
vanishing just because they were saved a long time ago.

### Measure

- [x] Activity log: added, opened, closed, status, tagged, stashed, restored, watched, focused
- [x] **Attention** per item: time it was the visible tab of a focused window (stretches capped
      at 10 min unless a video was playing) — labelled approximate; window-focus changes now
      trigger snapshots
- [x] **Played** time per item from the player (only plausible forward progress; seeks/rewinds
      ignored; playback speed accounted for)
- [x] Columns + sorts: Attention, Played

### Plan time

- [x] Remaining time = (length − watched) ÷ your playback speed, rounded **up**
- [x] "I have N minutes": optimal 0/1 knapsack on value (priority, started, queued, waiting),
      optional search to limit the pool, shows what didn't fit and how many have no known length
- [x] Weekly planner: your own text slots ("Saturday 2h"), first-fit-decreasing by value,
      never overfills; leftover backlog hours
- [x] Backlog stats: total hours, by top-level tag and by channel/site

### Resurface & review

- [x] Forgotten queue (inbox/queued, not viewed for 30 days, not snoozed), a few at a time:
      Keep (snooze 30 days) / Queue / Done / Drop
- [x] Weekly digest: new, finished, stalled halfway, oldest untouched; week totals
- [x] History by week: added / finished / dropped / played / attention
- [x] Saving vs getting through, by tag or by channel/site
- [x] Archive v1.5: item attention, played time, snooze
- [ ] Activity log in the archive → backlog (size/privacy decision)

**Acceptance:** given slots and a queue, produces a plan whose per-slot total never
exceeds the slot and explains what didn't fit; the digest lists items untouched for
more than 30 days.

### Verification

- [x] 2026-12-10 — 217 automated tests green (incl. a case where greedy-by-density is wrong
      and the optimizer finds the true best set; slots never overfilled); ruff clean.
- [x] Real server, live oEmbed data, simulated browser playing and switching tabs: attention and
      played time recorded; Plan and Review screenshot-checked (table alignment fixed after).
- [ ] Real Firefox: attention while reading, played time over a full video, a week of history.

---

## M7 — Know the pages, then find structure ✅ (pending real-browser verification)

**Goal:** every item is a real document, not a title — then find structure you didn't
create by hand, both _mechanical_ (browser facts) and _semantic_ (meaning), and keep
them apart. **Detailed plan: [`plans/M7-know-the-pages.md`](plans/M7-know-the-pages.md).**
Design: ADR-0010 (full page capture), ADR-0011 (retention levels: full / digest /
vectors / skip — process in memory, keep only what's needed), ADR-0012 (own embedding
implementation adapted from an earlier project).

### M7.1 Capture & extract (ADR-0010)

- [ ] All-sites capture script (thin): rendered HTML on load / in-page navigation / idle,
      gzip + size cap; injected into already-loaded tabs at startup
- [ ] Server extraction queue (Python): main text, metadata, OpenGraph, schema.org JSON-LD,
      headings, outgoing links, language; content hash + capture time; raw HTML kept short-term
- [ ] YouTube: full description, chapters, captions/transcript from the open page
- [ ] PDFs in Firefox's viewer: text layer
- [ ] Full-text search inside page text and transcripts, with snippets
- [ ] Reading time for articles (word count) → the M6 planner plans reading, not only videos
- [ ] Reading position (scroll) as progress → resume articles where you stopped
- [ ] "Read N unloaded tabs now": load a few at a time, capture, unload again (user-triggered)
- [ ] Skip list (empty by default); forget a site's captured content

### M7.2 Mechanical structure (no models)

- [ ] Opened together (same window, close in time), watched/read in sequence (activity log)
- [ ] Same content at different URLs (content hash / canonical URL) → real duplicates
- [ ] Link graph: which open/stashed items link to each other
- [ ] Derived-data table: source, model/method, confidence; never overwrites facts or your edits

### M7.3 Semantic structure (local models)

- [ ] Local embeddings via an existing embedding stack (llama-server + official GGUFs,
      reference-verified): EmbeddingGemma-300m default; bge-m3 / Qwen3-Embedding-0.6B for
      multilingual and long text; content-only text (channel/site shown beside, not embedded)
- [ ] Chunked page/transcript vectors; best-chunk ranking for "find where I read X"
- [ ] UMAP → HDBSCAN clusters with c-TF-IDF names and an "explain" panel (site/channel shares);
      stability reported per cluster, noise excluded from agreement scores
- [ ] Discovery: "similar to this", "these N tabs look like one topic", suggested tags/groups
      with accept/dismiss
- [ ] Extractive summaries and keyphrases; optional local-LLM labels (off by default)

---

## M8 — Interface pass (requested 2026-12-10)

Detailed plan: [`plans/M8-interface-pass.md`](plans/M8-interface-pass.md).

**Goal:** a stronger, more modern UI for organizing and information management, once the
data model has settled.

- [x] **Open without copying** (2026-12-10): clicking any item title (Library, Explore, Plan,
      Review, Stash, Sessions, item page, Triage) focuses the tab if it's open in the browser you're
      using, otherwise opens it there (videos resume) and says where else it's open; opening from a
      stash takes it out of the stash. Modified clicks and no-JS keep plain links. Verified in real
      headless Chrome: `activate` sent, no new page created, notice shown.
- [x] **Prune duplicates**: Clean-up → "Close all duplicate copies" / per-item "Keep one" (keeps
      the most recently viewed tab per browser; other machines untouched; offline → queued)
- [x] **Meaning workbench** (2026-12-21, 0.10.0): embeddings and clustering as one model on
      one page — Map (open pages laid out by meaning; colour by topic/tag/site/age; click,
      lasso, search-by-meaning marker with threshold), Structure (topics × tags/sites/when
      opened, bridges, outliers), Compare (overall, section × section, neighbourhoods, phrases),
      Model (coverage, re-run with parameters, per-topic bars and near misses). ADR-0014.
      Verified with real mouse input in headless Chrome on a copy of the real library.
- [x] **eva-ui and a layout system** (2026-12-21, 0.11.0): the user's UI kit vendored with
      self-hosted fonts; our grid/page anatomy on its tokens; every page rebuilt with its
      components; six themes; map colours and shapes per theme. ADR-0015.
- [ ] Evaluate modern UI libraries for dense data (virtualized sortable/resizable tables,
      tree/outline views, drag-and-drop between groups, keyboard command palette) —
      **revisit ADR-0001** (minimal JS) with a new ADR before adopting a frontend stack
- [ ] Interactive visualizations on demand (treemap/sunburst of the Explore trees,
      timelines of added vs consumed)
- [ ] Sidebar/extension UX pass (grouping modes, quick-tag, inline actions)
- [ ] Usability review against a real 800-tab session

---

## M9 — Production readiness (requested 2026-12-21)

Detailed plan: [`plans/M9-production-readiness.md`](plans/M9-production-readiness.md).

**Goal:** run day to day on several machines — each install its own island — without
babysitting: starts by itself, backs itself up, keeps derived data fresh, undoes misclicks,
reports its own health, updates live. Multi-machine networking and extension signing are
deliberately deferred (backlog in the plan).

**Status:** all 14 iterations done (0.12.0, 2026-12-21); every gate green. Remaining is the
user's: install the service, a day of real use, then the other machines (plan →
"Verification before distribution").

**After M9 (0.12.1, 2026-12-21, from the user's feedback):**

- [x] Discover → Split… a topic that mixes unrelated pages; Topic detail (ADR-0017)
- [x] README: install on a new machine (macOS/Linux), run and maintain; runbook §4d;
      `make coldstart` proves a fresh clone installs and runs
- [x] Repository ready to publish: local paths and private project names removed from all
      files and all history; `tests/test_conformance.py` guards layering, a pure domain,
      the module map, docstrings, machine-specific paths and documented make targets
- [x] Synthetic walkthrough: every screen photographed for the README (`make walkthrough`);
      it found and fixed: questions got no meaning matches, badge spacing, a duplicated split
      option, empty collapsible frames, the Triage title font, a capture-count plural
- [ ] Full QA walkthrough of every feature and integration (the user), then live use on
      several machines and the public release

## Unscheduled — Server-to-server federation

M4 makes one hub serve many machines. Federation is the next step: several
independent hubs (e.g. home and work) syncing with each other. Hooks already in
place: per-server `instance_id`, agent-namespaced sessions, the archive as a
replication payload. Two-way sync needs per-field timestamps and a conflict
policy — decide in a future ADR.
