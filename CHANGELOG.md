# Changelog

Versions are shared by the server and the extension. Milestones: `docs/roadmap.md`.

## 0.12.2 — 2026-12-29 · a tour, questions answered, every tool a command

- **A tour of every screen** (README → Tour, `docs/tour.md`): screenshots of an invented
  library, sharp at 2×, regenerated from the real app by `make walkthrough`. It also fails
  when search by meaning misses a question or answers an unrelated one.
- **Search by meaning answers questions:** "how do I cancel a task" found nothing (questions
  score below the old fixed cut-off); matches now need ≥ 0.25 and to be within 0.08 of the
  best one.
- **Meaning map: eight topics coloured at once** — the three validated colours × a shape per
  topic (● ■ ▲ ◆ ▼ ✚ ★ ▶), every combination unique; neighbouring clusters get different
  colours.
- README: a **security and privacy** section (local only, tokens, host check, what leaves the
  machine, LAN mode status).
- CI on GitHub Actions (Linux and macOS): `make check` and `make coldstart` on every push.
- `make e2e-real` reads saved copies of its real pages (`uv run infocab-fixtures` refreshes
  them), so it runs offline and gives the same result every time.
- `INFOCAB_LOOKUPS=0`: no outbound lookups at all (fully offline). All checks run offline.
- Every tool is a `uv run` command (`infocab-check`, `infocab-walkthrough`, `infocab-scale`,
  `infocab-coldstart`, …); the conformance test rejects running modules through the
  interpreter directly.
- Fixed: Columns / Save view drew an empty box when closed; Triage showed the page title in
  the condensed label font.

## 0.12.1 — 2026-12-21 · split a mixed topic; install anywhere

- **Discover → Split…** for a topic that mixes unrelated pages: the ways its pages separate
  by meaning, cleanest first, each group named and listed — choose one, or tick pages to make
  them their own topic. Kept when topics refresh; new pages join the closest group; "Merge
  split topics back" forgets them.
- **Topic detail:** Broader / Automatic / Finer.
- **README: install on a new machine** (macOS and Linux, per-OS prerequisites), run and
  maintain (backups, restore, upgrade, move, uninstall, data dir); runbook §4d.
- `make models | doctor | service | backup | coldstart`; `make coldstart` clones the
  repository into an empty folder, installs, starts, opens the dashboard, runs doctor and the
  tests — proof that nothing depends on the development machine.
- Fixed: `doctor` said ✓ Meaning model when the model file wasn't installed or
  `llama-server` was missing.
- devtools run on Linux too (Chrome/Firefox found in the usual places; `INFOCAB_CHROME`,
  `INFOCAB_FIREFOX`); `devtools.topic_split` shows what Split would offer, on a copy.

## 0.12.0 — 2026-12-21 · production readiness (M9)

Never lose data

- **Backups:** nightly, before history expiry, before migrations and before a restore;
  rotated (7 daily, 4 weekly); `infocab backup | backups | restore`; "Back up now" on System.
- **Undo** for stash, close duplicates, keep one, close tabs, tag and Discover decisions:
  tabs reopen in their window (new `reopen` command); Activity page lists recent actions.

Runs by itself

- `infocab service install|uninstall|status` — launchd (macOS) / systemd user unit, log file
  with rotation.
- `infocab doctor` and the **System** page: browsers and extension version, database,
  disk, backups, meaning model, catch-up, page captures, topics, history.

Fresh, accurate data

- Topics refresh by themselves when the open tabs have changed (hourly at most).
- **Background reading:** unloaded tabs are read a few at a time while you're away (Firefox
  idle state), toggle on Content.
- Address churn (a map rewriting `?bbox=` on every pan) no longer fills history.

Live and quick

- Dashboard pages update live (server-sent events): header counts, reading progress, new
  topics.
- Results appear as **toasts with Undo**.
- **⌘K / Ctrl-K command palette:** sections, tags, saved views, open pages, actions.
- The extension's sidebar and options use eva-ui; the dashboard's theme applies there too.

Fast at scale, safer

- `make scale`: 800 tabs / 2 000 items, every page timed against a budget (all ≤ 0.04 s;
  topic run 4.3 s; meaning map 0.73 s first).
- Host check: requests by an unknown host name are refused (DNS rebinding);
  `INFOCAB_ALLOWED_HOSTS`.
- Fixed: a close the browser never confirmed was journaled (Undo would have duplicated the
  tab). devtools: the check runner can no longer report a check it didn't run as passed.

## 0.11.1 — 2026-12-21 · readable text

- Everything you read — page titles, lists, tables, descriptions, panels — uses the system's
  standard UI font (SF Pro on macOS, Segoe UI on Windows; Geist in Modern and Mono) at
  14px. eva's condensed face stays for small uppercase labels, buttons and navigation.
- Item titles are plain until hovered (no permanent underline).

## 0.11.0 — 2026-12-21 · eva-ui and a real layout system

- **The dashboard is rebuilt on eva-ui**, the project's UI kit (vendored privately, ADR-0015):
  buttons, inputs, selects, segmented controls, sliders, tables, badges, alerts, collapsibles,
  stat tiles and progress bars from the kit on every page.
- **A layout system** (`static/app.css`): app shell (top bar with every section visible,
  status strip), one page anatomy (kicker, title, description, actions, sub-navigation) and
  a 12-column grid of panels, on eva tokens — every page uses it.
- **Six themes** (Original default, Red, Episode B/W, Sound only, Modern, Mono), chosen in the
  status strip and remembered; rendered server-side, no flash.
- **Fonts are self-hosted** (no Google Fonts requests).
- **Meaning map**: colours validated per theme, plus a shape per coloured group (works in
  the grayscale themes); colour-by is a segmented control.
- Fixed: Content's "with meaning" count included closed items (now open items only).
- `make e2e-pages` / `devtools pages`: every page, full length, in every theme; script errors
  fail. `devtools.vendor_eva`, `devtools.vendor_fonts`, `devtools.shot`.

## 0.10.2 — 2026-12-21 · a slider that does something; where you are

- **"Related above" works live** for whatever is in focus — a clicked page or a placed search:
  lines join it to every page above the threshold, the rest fade, a count reads "14 pages
  related to this page above 0.50", and the panel's list filters — all while dragging. With
  nothing in focus the slider is disabled and says what to do (it used to look live and do
  nothing unless a search was placed).
- **The current section is marked** in the top navigation (bold, underlined, `aria-current`);
  item pages count as Library.
- Fixed: the map tooltip and table showed topic ids ("t2") instead of names.

## 0.10.1 — 2026-12-21 · a map that stays put

Closing a tab used to reshuffle the whole map and its colours (measured: pages moved 68% of
the map's width on average). Now:

- **Positions are kept.** Each page keeps its place; closing a tab removes only its dot; a new
  page is placed among its nearest neighbours; a reopened tab returns to its old spot.
  **Re-arrange** lays out afresh (deterministic: same pages → same map) and aligns the result
  onto the old map (rotation/flip/scale), so pages move only as much as their relationships
  changed (9% after closing one page, vs 68% unaligned).
- **Colours follow groups, not ranks.** Three fixed colour slots, remembered across reloads;
  removing one group never repaints the others.
- **Topics keep their identity across runs:** matched to the previous topic sharing most pages
  (≥ 25%), keeping its id and any name you gave it; existing topics survive down to 35%
  stability (new ones need 50%), so topics near the edge don't flicker in and out.
- Migration 14 (map positions; topic stable ids). `devtools meaning` now closes a tab, reloads
  and requires that nothing else moved or changed colour.

## 0.10.0 — 2026-12-21 · Meaning workbench (M8.2)

One model, one page for everything meaning-based, over open tabs:

- **Map:** every open page placed by meaning. Colour by topic (derived), tag (yours), site or
  age — three groups coloured at a time (click the legend), the rest neutral, topics labelled
  on the map. Hover for the title; click for the page's topics (core / also fits via section),
  nearest pages with the sections that matched, key phrases; **Shift-drag** to select an area
  and tag / group / stash it; **search by meaning** places a ◆ among its matches, with a
  threshold slider. A table lists every page on the map.
- **Structure:** topics against your tags, sites or when pages were opened (heat tables);
  **bridges** (pages between two topics); **outliers** (pages unlike any other open page).
- **Compare:** two pages — overall similarity, section × section, neighbourhoods (near both /
  only one; works for unread pages), shared and distinct key phrases.
- **Model:** coverage (open / with a vector / read), the topic run's parameters, re-run with
  others, and per topic the "also fits" bar and the closest pages outside it.
- ADR-0014: small plain-JS visualization modules (`static/meaning.js`); logic stays in Python.
- `devtools meaning`: drives the map with real mouse input; screenshots in both themes.

## 0.9.1 — 2026-12-21 · pages can belong to several topics

- **Multi-topic membership:** topics keep their core (from clustering) and gain
  **"also fits"** pages — a page joins when its best section is as close to the topic's
  centre as the topic's typical core members are (each topic sets its own bar). Discover
  lists them with the matching section; Explore → Topic shows a page under every topic.
- Topics whose pages share no naming words are named after their most typical page.
- Migration 13 (topic members keyed by run, topic and item).
- `devtools discover` reports per-topic bars, near misses and how many open pages are read.

## 0.9.0 — 2026-12-21 · only open tabs matter (ADR-0013)

- **Active by default, everywhere:** every page, count, search and suggestion covers items
  open now — Library, Explore, Discover, Plan, Review, Triage, Tags, the header, the sidebar,
  `/api/search`, `/api/status`. History appears only when asked: `is:any` (open and closed)
  or `is:closed`. The header shows "N open items · M tabs · K in history".
- **Background work skips history:** embedding catch-up, YouTube title lookups and topics
  only process open items.
- **History expires:** closed items you never curated (no tag, note, priority, status or
  stash) are forgotten 30 days after they were last open — `INFOCAB_HISTORY_DAYS`, `0` keeps
  everything. Curated items are kept. Without this, months of running would accumulate every
  URL any tab ever showed.
- **One definition of "open":** `storage/active.py`; a test fails if other code re-derives it.

## 0.8.3 — 2026-12-21 · Discover you can use

- **Open tabs by default:** Discover looked at every item ever seen, including closed tabs.
  It now shows open tabs, with a switch to "Everything, including closed tabs"; topics are
  found within the chosen scope, and every row says _open_ or _closed_.
- **Nothing hidden:** no more "… N more" in Discover or Explore — every member is listed.
  The same title on the same site (a map page saved at 12 `?bbox=` URLs) is one row with
  a count that expands to each URL.
- **The dashboard is not part of your library:** its own pages (`127.0.0.1:8737/ui…`) are
  internal, like `about:` pages; existing ones are reclassified at startup.
- **Linked to each other** now counts links between _different_ sites only (links within a
  site were menus — GitHub's header, X's sidebar — and tied whole sites together), says
  what it means, and reports a web of more than 12 pages instead of suggesting it.
- **Opened together** says how many open tabs have a known opening time.
- `devtools discover --library PATH`: checks Discover on a copy of a real library.

## 0.8.2 — 2026-12-21 · quiet server

- **Fixed: `make serve` flooded the log** with a model health check and an HTTP line for
  every embedding request during the first catch-up. Now: one health check (re-checked only
  after a failure, with a restart and retry), HTTP lines only at `--log-level debug`, and
  one "embedding: caught up — N items" line. Measured on a copy of a real 598-item library:
  catch-up 7.3 s, 1 health check (was ~310), 0 requests while idle.
- `devtools idle` check (in `make e2e-real`); `--library PATH` runs any check on a copy
  of a real library.

## 0.8.1 — 2026-12-21 · verified in real Firefox

- **Fixed: tab groups never worked in real Firefox** — the manifest lacked the `tabGroups`
  permission, so _Group in browser_ reported "no tab-group API". Reload the extension and
  accept the new permission.
- **Fixed: YouTube transcripts** — YouTube's "Show transcript" now calls
  `youtubei/v1/get_panel` with a new segment format; the extension reads both formats.
- `make e2e-firefox`: the real extension in a real headless Firefox, 8 checks — connect,
  page and PDF capture, meaning search, focus without duplicates, scroll resume, tab groups,
  reading unloaded tabs, transcripts. All pass on Firefox 162.

## 0.8.0 — 2026-12-21 · M7 Know the pages

First release checkpoint. Everything below is automated-tested; items marked in the
runbook's release checklist still need a pass in a real Firefox session.

- **Page content:** pages are read by the browser as they load (articles, PDFs, YouTube
  transcripts) and processed locally: text, key phrases, fingerprints, meaning vectors.
  Retention per site: `full`, `digest` (default, no page text kept), `vectors`, `skip`.
- **Search** in three tiers: titles, words inside pages, meaning — with snippets or the
  matched section, and ▶ m:ss jumps into videos. Bulk actions use exact matches only.
- **Reading:** reading time feeds the planner; scroll position resumes on open.
- **Read unloaded tabs** after a restart, a few at a time, then unloads them again.
- **Discover:** topics by meaning, tabs opened together, same content at different URLs,
  pages linking to each other — applied only when you accept (tag, tab group, stash,
  keep one copy) or dismissed for good. Explore gains a Topic view.
- **Summaries** from a page's own sentences (`full` only); optional local chat model names
  topics (`INFOCAB_LLM_URL`).
- **Models:** `infocab models install | check | verify`; EmbeddingGemma 300M by default.
- **Tooling:** `make e2e` / `make e2e-real` (reusable `server/devtools/`).
- Requires Firefox 139+ (tab groups).
- Fixed: relative-date filters (`added:7d`) used the wall clock instead of the app clock.

## Earlier milestones (pre-release)

- **M6 Plan & Resurface** — time-fitting planner, activity history, review of forgotten items.
- **M5 Declutter** — stash / unload / restore, gather, window restore.
- **M4 Many Machines** — LAN hub, paired devices, machine provenance, summon & remote control.
- **M3 Organize** — tags, status, priority, named windows, triage, saved views, two-way bridge.
- **M2 Know the Content** — durations and progress from live pages, duplicates, dead links.
- **M1 See Everything** — stable identity, sync, real titles (oEmbed), search, jump, archive v1.
- **M0 Foundations** — repository, docs, tooling.
