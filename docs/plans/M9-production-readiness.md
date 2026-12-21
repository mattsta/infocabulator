# M9 — Production readiness: safe, self-managing, live

**Status:** in progress · **Started:** 2026-12-21 · **ADRs:** 0013 (active only), 0015 (UI)

## Goal

Run Infocabulator day to day on several machines — **each install its own island** — without
babysitting it: it starts by itself, backs itself up, keeps its derived data fresh, never loses
work to a misclick, tells you when something is wrong, and updates the screen as things change.

## Scope decisions (user, 2026-12-21)

- **Islands first.** Every install is independent. Multi-machine hub verification, pairing on a
  real network and network hardening move to the backlog (below).
- **Dev-loaded extension.** The extension stays a temporary/dev add-on; signing, update URLs
  and official releases come later.
- Everything else from the pre-production review is in scope, built in the order below, each
  iteration tested, verified with `devtools`, documented and committed.

## Iterations

### A · Never lose data

#### 9.1 — Backups · `done` (2026-12-21)

- [x] `storage/backups.py`: consistent online snapshot of the SQLite database
      (`VACUUM INTO` a temp file → atomic rename), gzip, named by time and reason
- [x] Rotation: keep the last 7 daily, 4 weekly, and the 5 most recent "before" snapshots
- [x] Automatic: nightly (housekeeping), **before every schema migration**, **before every
      history-expiry pass that would delete something**
- [x] CLI: `infocab backup` (now), `infocab backups` (list), `infocab restore FILE` (refuses
      while the server runs; keeps the current database as a snapshot first)
- [x] System page: last backup age + size on a System panel; warn when older than 2 days
- Verified on a copy of the real database: 23 MB → 8.4 MB gzipped in < 1 s; restore passes
  `integrity_check` with all 715 items and keeps the previous database as `before-restore`.
- **Accept:** a restored snapshot opens and passes `PRAGMA integrity_check`; rotation keeps
  exactly the documented set; a migration on an old database leaves a "before-migration"
  snapshot behind.

#### 9.2 — Undo for actions on tabs and suggestions · `done` (2026-12-21)

- [x] Action log (migration): one row per bulk action — kind, when, what it touched (tabs
      with window/index/URL, item keys, tags, decisions), and whether it was undone
- [x] Logged: close duplicates / keep one, stash & close (window, matching, map, discover),
      unload, tag all, dismiss/accept suggestion, close tab
- [x] Undo per kind: reopen closed tabs (in their window if it still exists, otherwise a new
      one) and take them out of the stash they went to; re-load unloaded tabs is not needed
      (unload loses nothing) — not undoable, say so; remove added tags; forget the decision
- [x] UI: every action result carries **Undo** (the banner now; a toast in 9.10), plus an
      _Activity_ page of the last 24 h with Undo; `u` presses Undo
- Verified in real Firefox (`devtools firefox --only undo`): close a duplicate → Undo → the
  tab is back in its window. New browser primitive `reopen` (protocol.md).
- **Accept:** each logged kind round-trips (do → undo → same state) in tests; real Firefox:
  keep-one then undo reopens the closed tab.

### B · Start and run by itself

#### 9.3 — Run as a service · `done` (2026-12-21) — install on a machine is the user's step

- [x] `infocab service install|uninstall|status`: macOS LaunchAgent (starts at login, restarts
      on crash, logs to `<data>/logs/server.log`), Linux systemd **user** unit
- [x] Writes only the per-user agent file; prints exactly what it did; `--dry-run` shows the
      file without installing
- [x] Log rotation for the server log
- **Accept:** generated plist/unit validated (`plutil -lint` on macOS); install/uninstall
  round-trip in a temporary home in tests; never touches the real home in tests.

#### 9.4 — `infocab doctor` and a System panel · `done` (2026-12-21)

- [x] Checks: server reachable, database integrity, migrations current, disk space, backup
      freshness, embedding model + llama-server, catch-up state, capture health (pages,
      PDFs, transcripts in the last 7 days), browsers connected and their extension versions,
      topic run age, history size and next expiry
- [x] `infocab doctor` prints ✓/!/✗ lines with what to do; exit code for scripts
- [x] Dashboard **System** page with the same checks (eva status plates / badges)
- **Accept:** each check has a failing and a passing test; the page renders in all themes.

### C · Keep derived data fresh and accurate

#### 9.5 — Topics refresh themselves · `done` (2026-12-21)

- [x] Recompute in the background when the open set has changed enough (Jaccard of open
      pages vs the run's pages < 0.8), at most hourly; never on every change
- [x] Runs record their scope; Discover/Meaning show "found 2 h ago over 86 open pages"
      prominently and flag a run made over a different scope
- [x] Stable ids/labels carry over (already), so refreshes don't reshuffle colours or names
- **Accept:** closing 30% of tabs triggers one refresh; closing one tab doesn't.

#### 9.6 — Read unloaded tabs gradually · `done` (2026-12-21)

- [x] Background trickle: a few unloaded, never-read tabs per interval, one at a time, only
      while a browser is connected and **idle** (no tab activity for a minute), pausing on
      failures; on by default, switch on the Content page
- [x] Coverage shown as progress ("612 of 800 open pages read")
- Idle comes from the extension (Firefox `idle` permission, new `idle` message).
  Verified in real Firefox: idle reported; a lazy tab read by the trickle.
- **Accept:** fake-browser test: reads proceed while idle, pause on activity, stop on errors;
  real Firefox: a lazy tab gets read by the trickle.

#### 9.7 — No history from address churn · `done` (2026-12-21)

- [x] When a tab's address changes only in query/fragment on the same page path (map apps,
      filters), the previous item is forgotten immediately **if** it was untouched, seen only
      in that tab and existed for under 10 minutes
- [x] Never for identities where the query _is_ the page (YouTube `v=`, playlists)
- **Accept:** a tab panned through 12 `?bbox=` URLs leaves 1 item; a curated or older item
  stays.

#### 9.8 — Capture health · `done` (2026-12-21)

- [x] Counters per source (page, PDF, transcript, YouTube description) per day; the System
      page and doctor warn when a source that used to work goes quiet (e.g. transcripts 0 in 7
      days after earlier successes — YouTube changed its format again)
- **Accept:** synthetic counters trigger and clear the warning.

### D · Live, quick to use

#### 9.9 — Live dashboard · `done` (2026-12-21)

- [x] Server-sent events (`/ui/events`): status (open/tabs/history/browsers/jobs), reader
      progress, topic runs finished, action results
- [x] Status strip, Content progress (replaces page refresh), Discover/Meaning "new topics
      available" update without reloading; reconnects by itself
- **Accept:** a snapshot from a simulated browser updates an open page's counts within 2 s.

#### 9.10 — Toasts with Undo · `done` (2026-12-21)

- [x] Action results as eva toasts (top layer, inside the shell) with an Undo button when the
      action is undoable; banners remain as a no-JS fallback
- **Accept:** real input: keep-one → toast → Undo → tab back.

#### 9.11 — Command palette · `done` (2026-12-21)

- [x] `⌘K` / `Ctrl-K` anywhere: jump to sections, tags, saved views, open items (title +
      meaning), and run actions (find topics, read now, back up now); server-side ranking,
      small client module; fully keyboard-driven
- **Accept:** real input: ⌘K, type, Enter opens the chosen page / focuses the tab.

#### 9.12 — Extension pages in eva · `done` (2026-12-21)

- [x] Sidebar and options restyled with eva tokens (CSS only, extension stays thin): same
      themes, readable font, current-tab context
- **Accept:** web-ext lint clean; real Firefox screenshot of the sidebar.

### E · Fast at real scale

#### 9.13 — Load test and budgets · `done` (2026-12-21)

- [x] `devtools scale`: synthetic 800 open tabs in 40 windows, 2 000 items with vectors and
      sections, captures, tags; time snapshot sync, Library, Explore, Discover, Meaning map
      (first + cached), topic run, doctor, search by meaning
- [x] Budgets in the check (fail when exceeded); fix whatever exceeds them
- **Accept:** budgets documented in the runbook and enforced by the check.

#### 9.14 — Host check for the local server · `done` (2026-12-21)

- [x] Reject requests whose Host is not this server's address (defence against DNS
      rebinding even on localhost); configurable allowlist
- **Accept:** tests for allowed/blocked hosts; extension and dashboard unaffected.

## Backlog (deprioritized 2026-12-21)

- Multi-machine on a real network: pairing, TLS, sleeping hub, offline queues end to end
- Network hardening review for a LAN-exposed hub
- Extension signing (unlisted), update URL, official releases

## Verification before distribution

1. `make check`, `make e2e`, `make e2e-real`, `make e2e-pages`, `make e2e-firefox`,
   `devtools scale`, `infocab doctor` all green on the main machine
2. A day of real use on the main machine with the service installed
3. Then install on the other machines (each an island): `make setup`, `infocab models install`,
   `infocab service install`, load the extension, `infocab doctor`

## Change log

- 2026-12-21 — 9.14 done; all 14 iterations complete. Gates green: make check, e2e, e2e-real,
  e2e-firefox (11 checks in real Firefox), e2e-pages, scale. Released as 0.12.0. Next: the
  user's local verification (service install, a day of real use), then other machines.
- 2026-12-21 — 9.13: every budget met with a wide margin (largest: topic run 4.3 s of 60 s); no
  fixes needed. The check also asserts each page's content, so a fast empty page can't pass.
- 2026-12-21 — 9.3–9.10 done (service, doctor, topic refresh, background reading, churn, capture
  health, live dashboard, toasts). Found and fixed: a close the browser never confirmed was
  journaled (Undo would have duplicated the tab).
- 2026-12-21 — 9.1 backups, 9.2 undo done. `devtools` refuses to launch Firefox while an update is staged (its updater asks for a password).

- 2026-12-21 — Plan created from the pre-production review; islands-first and dev-loaded
  extension decided; network items moved to the backlog.
