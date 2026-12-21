# Architecture

## 1. Shape of the system

Two processes, one responsibility each:

| Component                    | Language                       | Responsibility                                                                                             | Must NOT                                                            |
| ---------------------------- | ------------------------------ | ---------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------- |
| **Extension** (`extension/`) | plain JS, ES modules, no build | Observe the browser, give tabs/windows stable IDs, ship snapshots, execute commands, host a thin search UI | hold business logic, persist domain data, talk to third-party sites |
| **Server** (`server/`)       | Python ≥3.12                   | Own all data, identity rules, metadata resolution, search, organization, export/import, dashboard          | touch the browser directly (it only _asks_ the extension)           |

The extension is deliberately dumb: if the browser APIs required JS, it lives
there; everything else is Python. (ADR-0001)

## 2. Core concepts

**Item** — a piece of content, independent of where it is open.
Identity comes from the content (`domain/identity.py`):

| URL shape                                                                      | Item key                                                                                 | Kind                        |
| ------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------- | --------------------------- |
| `youtube.com/watch?v=ID`, `youtu.be/ID`, `/shorts/ID`, `/live/ID`, `/embed/ID` | `yt:ID`                                                                                  | `video`                     |
| `youtube.com/playlist?list=L`                                                  | `ytpl:L`                                                                                 | `playlist`                  |
| other `http(s)`                                                                | `url:` + normalized URL (lower-case host, no fragment, no tracking params, sorted query) | `page`                      |
| `about:`, `moz-extension:`, `file:` …                                          | `internal:` + URL                                                                        | `internal` (never resolved) |

**Agent** — one browser profile running the extension (`agent_id`, a UUID in
`storage.local`). **Window** and **Placement** (an open tab) are namespaced by
agent, which is what later lets several browsers/machines share one server.

**Placement** — "item X is tab #i in window W of agent A". Tabs are identified
by a `tab_uid` stored with `browser.sessions.setTabValue`, which Firefox
restores along with the tab across restarts. (ADR-0003)

```
Agent 1─* Window 1─* Placement *─1 Item *─* Tag
```

When a window disappears from a snapshot it is marked closed but keeps its
last placements — a free "last known layout" that M4 turns into restorable stashes.

## 3. Module map (server)

```
infocabulator/
  domain/          pure logic, no I/O
    identity.py      URL → Identity(key, kind, canonical_url)
    titles.py        clean_title(), is_meaningful_title()
    tags.py          tag path normalization
    models.py        Item (+ title ranking, merge rules), Placement, WindowRecord, Agent,
                     ObservedTab/ObservedWindow (what a browser reports)
    time.py          Clock type, utcnow()
  storage/         SQLite persistence; each repository owns its tables
    database.py      connection, re-entrant transactions, migrations runner
    migrations.py    ordered schema migrations (PRAGMA user_version)
    items.py         ItemRepository
    sessions.py      SessionRepository (agents, windows, placements)
    tags.py          TagRepository
    jobs.py          JobRepository (resolution queue)
    search_index.py  SearchIndex (owns the FTS5 table)
    meta.py          key/value (instance_id)
    store.py         Store — façade wiring repositories to one Database
  services/        use-cases orchestrating repositories
    session_sync.py  snapshot → items/placements/jobs
    search.py        query → ranked hits with placements
  resolution/      metadata acquisition
    base.py          Resolver protocol, Metadata, ResolveResult
    youtube.py       oEmbed resolver
    pages.py         generic <title>/og:title resolver
    throttle.py      per-host minimum interval
    worker.py        background loop: due jobs → resolvers → item updates, backoff
  interchange/     archive format (export/import)
  bridge/          extension wire protocol + live connection hub
  api/             FastAPI app: REST, WebSocket, dashboard (Jinja, zero JS)
  container.py     composition root (the only place that wires things together)
  cli.py           `infocab serve|token|export|import|schema`
```

Dependency direction: `api/bridge → services/resolution/interchange → storage → domain`.
`domain` imports nothing from the project; nothing imports `api`.

## 4. Key flows

### 4.1 Session sync

1. Any tab/window event in the browser → background schedules a snapshot
   (debounce 750 ms, max wait 5 s). (ADR-0004)
2. Snapshot = every normal window with every tab: uid, index, url, title,
   pinned, discarded, active, lastAccessed.
3. `SessionSync.apply_snapshot` in one transaction:
   identify each URL → load/create items → offer titles → save changed items →
   enqueue jobs for incomplete items → replace placements for windows present →
   mark missing windows closed.
4. The worker is woken if new jobs were queued.

### 4.2 Title truth

Titles are _offered_ to an item with a source; a lower-ranked source can never
overwrite a higher one, equal rank refreshes:

`session (restored tab) < page fetch < live tab < oEmbed < user`

Live titles from YouTube are briefly wrong during SPA navigation (URL changes
before title); oEmbed outranks them for videos and every video is resolved
through oEmbed anyway (it also supplies the channel).

### 4.3 Resolution

External lookups are deliberately minimal (ADR-0008): **oEmbed** for videos and
playlists (title, channel, thumbnail), paced ≤ 1 req/s with a host-wide pause on
429/503; generic page titles only if opted in. Duration, progress and publish date
come only from loaded pages via the content script's `page_meta` (M2).

Job queue in SQLite (survives restarts). Worker takes due jobs, runs the
resolver chain for the item kind; outcomes: _found_ → apply, _gone_ → mark
unavailable, _retry_ → backoff `60 s × 4^attempts` (≤ 6 h, ≤ 6 attempts),
_unsupported_ → next resolver. Requests are throttled per host; push-back pauses the whole host.

### 4.4 Search

FTS5 with the `trigram` tokenizer over title, channel, url, tags, notes —
substring matching, case-insensitive, instant at 10⁵ items. Terms < 3 chars use
`LIKE`. Hits with an open placement rank first.

### 4.5 Commands (server → browser) — ADR-0009

Dashboard/API → `BrowserActions` (bridge layer: turns a decision into primitive
commands) → `AgentHub.request` → the agent's WebSocket → `background/commands.js`
executes one WebExtension call → `command_result` resolves the awaiting request.
Primitives: `activate`, `open`, `set_window_title`, `group_tabs`, `ungroup_tabs`.
Browsers advertise optional features in `hello.capabilities`. The sidebar
bypasses the server for jumping (it can call tab APIs itself).

### 4.7 Declutter (M5)

`bridge/declutter.py` _records first, then closes_: tabs become entries of a named
stash (resume URL, order, source) in one transaction before any `close` command is
sent, so a failed or offline close never loses anything. Restoring reuses
`open_window`; the new window inherits the stash name via the command's result data.

### 4.8 Activity, attention and planning (M6)

`storage/events.py` is an append-only activity log written by snapshot sync
(added/opened/closed), curation (status/tags), declutter (stash/restore) and the
player (watched). `services/activity.py` measures attention from active-tab /
window-focus changes (stretches capped unless playing). `domain/planning.py` holds
the pure maths (remaining time, value, knapsack, first-fit-decreasing week plan);
`services/planner.py` and `services/review.py` feed the Plan and Review pages.

### 4.9 Page content and structure (M7 — ADR-0010/0011/0012)

One ingestion pipeline for pages, transcripts and PDFs: the extension ships the rendered
page; the server extracts, normalizes, chunks, embeds and derives **in memory**, then a
per-site **retention level** (`full` / `digest` / `vectors` / `skip`) decides what is
written. Captured content and derived data live in their own tables, separate from
browser facts. Local embeddings run on `llama-server` with official GGUF models, adapted
from an earlier project of the author's: `embedding/` (profiles, supervised llama-server, chunker),
`services/embedding.py` (chunk → embed, backfill), `services/semantic.py` (meaning search,
similar items), `services/topics.py` (UMAP → HDBSCAN → stability filter → names),
`services/discovery.py` (facts-based suggestions + decisions). Search is hybrid: exact matches,
then words inside pages, then meaning; bulk browser actions use exact matches only.
Detailed plan: `docs/plans/M7-know-the-pages.md`.

### 4.6 Query language & organizing (M3)

`domain/query.py` parses `terms #tag is:queued is:any kind:video p:2 sort:length` (scope: open items unless `is:closed`/`is:any`)
into an `ItemQuery`; `storage/item_query.py` (`ItemFinder`, read-only, joins
items/tags/placements/windows) applies filters, FTS supplies relevance order.
Sorting is a `SortSpec` (field + direction) over any column; SQLite gets a
`host(url)` function so site sorting/filtering stays in SQL. `ItemFinder` is the
_only_ way to turn a query into items and always applies the free-text part itself
(a bulk action once ignored it — see roadmap M5). Saved views are named
query strings plus dashboard columns. `services/explore.py` arranges the same
search results as trees along a chosen dimension (tag, domain, channel, date,
status, window). `services/curation.py` holds human edits
(status, priority, notes, user titles, tags, window names, views) and triage order.

### 4.13 Interface (ADR-0015)

The dashboard is built on eva-ui, vendored in `api/static/vendor/eva-ui/` (with self-hosted
fonts in `vendor/fonts/`). `static/app.css` is our layout system on eva tokens: app shell,
page anatomy (`_ui.html` → `page_head`), 12-column grid of panels, toolbars, tables. Every
template uses eva components; the theme is a cookie rendered server-side.

### 4.12 Meaning (M8.2, ADR-0014)

`services/meaning.py` is the meaning model over open pages: vectors → neighbours → topics →
your structure. It computes the 2-D map layout, neighbours with matching sections, query
placement, outliers, bridges, cross-tables and comparisons; `api/routes_meaning.py` renders the
Map/Structure/Compare/Model pages and HTML fragments; `static/meaning.js` only draws the map
and swaps fragments. Map positions are kept (`storage/map_positions.py`): new pages are placed
by nearest neighbours, _Re-arrange_ re-lays and Procrustes-aligns onto the old map; topics carry
a `stable_id` across runs (member overlap) with stability hysteresis.

### 4.11 What is active (ADR-0013)

`storage/active.py` is the one definition of _active_ (open in an open window): `active_sql()`
for SQL, `Store.active` for Python. The query model's `scope` defaults to `ACTIVE`; every view,
count and background job starts from the active set. Housekeeping forgets untouched history
after `history_days` via `Store.forget_history` (each repository removes what it owns).

### 4.10 End-to-end tooling (`server/devtools/`)

Not shipped in the package. `harness.py` runs the real app in-process (uvicorn in a thread,
throwaway data dir) and speaks the wire protocol as a simulated browser; `chrome.py` drives
headless Chrome over the DevTools protocol for real pages and screenshots; `firefox.py`
drives a real headless Firefox over Marionette (installs the extension, privileged tab
control, response recording); `checks.py` / `firefox_checks.py` hold the named checks behind
`make e2e`, `make e2e-real`, `make e2e-firefox`.

## 5. Security

Server binds to 127.0.0.1 by default. Every request needs a token as
`Authorization: Bearer`, `?token=` on the WebSocket, or an HttpOnly SameSite
cookie set by `/ui/login`:

- the **owner token** (data dir, mode 0600) — accepted only from loopback;
- **device tokens** (M4) — issued by pairing, stored as SHA-256, revocable,
  usable from the network when the hub binds beyond loopback (ideally with TLS).
  Device management is owner-only. Outbound requests: YouTube oEmbed and (configurable)
  page-title fetches only. No cookies are sent to third-party sites.

## 6. Data directory

`platformdirs.user_data_dir("infocabulator")` (macOS: `~/Library/Application Support/infocabulator`),
override with `INFOCAB_DATA_DIR`. Contains `infocab.sqlite3` and `token`.

## 7. Multiple machines (M4) and federation (unscheduled)

**M4 — LAN hub (ADR-0007):** one server, many extensions across machines. Already
supported by the model: agents are namespaced, so remote browsers are just more
agents. M4 adds per-device tokens, optional TLS, machine provenance
(`machine_label`, platform, remote address, item sightings) and cross-machine
commands (summon, send, close, discard, open_window, move).

**Federation (unscheduled):** several hubs syncing with each other. Hooks in place:
server `instance_id`, agent-namespaced sessions, archive as replication payload,
protocol versioning in `hello`. Two-way sync needs per-field timestamps and a
conflict policy — future ADR.
