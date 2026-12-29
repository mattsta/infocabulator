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

Generated from the code — each module's docstring, first line
(`cd server && uv run infocab-module-map`); `tests/test_conformance.py` fails
when a module is missing here.

```
infocabulator/
  api/                HTTP / WebSocket / dashboard surface
    app.py            FastAPI application factory
    columns.py        Library table columns: what can be shown, how each one sorts, and the defaults
    deps.py           Request helpers shared by the routes: the container, and who is calling (token or cookie)
    hosts.py          Host check (M9.14): refuse requests addressed to a name this server doesn't answer to
    routes_api.py     JSON API used by the extension sidebar, the dashboard, and scripts
    routes_live.py    Live dashboard (M9.9): server-sent events for what changes while a page is open
    routes_meaning.py The Meaning screens (M8.2): map, structure, compare, model
    routes_ui.py      Server-rendered dashboard
    routes_ws.py      WebSocket endpoint for the browser extension (docs/protocol.md)
    schemas.py        HTTP response/request shapes. Built from domain objects; never persisted
  auth.py             Who is calling: the local owner, or a paired device (architecture §5, ADR-0007)
  bridge/             Extension wire protocol and live connection hub
    actions.py        Browser actions: server-side decisions projected onto browsers via primitive commands
    declutter.py      Declutter (M5): close tabs without fear
    hub.py            Registry of live extension connections; routes commands and awaits their results
    journal.py        The action journal (M9.2): record what a user action did, so it can be undone
    protocol.py       Wire protocol v1 between extension and server — see docs/protocol.md
    trickle.py        Read unloaded tabs gradually, in the background (M9.6)
  cli.py              ``infocab`` command line: serve, token, doctor, service, backup/restore, models, pair,
  config.py           Runtime settings, from environment variables with sensible local defaults
  container.py        Composition root — the only place that knows how the pieces fit together
  content/            Page content (M7): extraction, fingerprints, key phrases, retention policy
    extract.py        Extract what a captured page says: main text, metadata, structure, links
    fingerprint.py    Content fingerprints: exact (hash of normalized text) and near-duplicate (MinHash)
    keyphrases.py     Key phrases without a model: frequent informative 1–3-word phrases
    policy.py         Retention levels (ADR-0011): what is kept on disk after in-memory processing
    summary.py        Extractive summaries (M7.9): the page's own sentences that best cover its key phrases
  domain/             Pure domain logic: no I/O, no framework imports
    durations.py      Parsing of the duration / offset notations we meet in the wild
    identity.py       Content identity: turn any URL into a stable item key
    models.py         Domain entities. Pure data + the rules that govern how they change
    planning.py       Fitting the backlog into time you actually have (M6). Pure functions, no I/O
    query.py          Search query language shared by the sidebar, dashboard and saved views
    tags.py           Hierarchical tag paths, e.g. ``learn/rust/async``
    time.py           Time: the injectable Clock type and timezone-aware UTC now
    titles.py         Title hygiene: clean browser/site noise and reject placeholder titles
  embedding/          Local embeddings (M7.6, ADR-0012): adapted from an earlier project of the author's
    chunking.py       Structure-aware chunking of a text into spans that each fit a token budget
    install.py        Put a profile's GGUF file in place: link from a folder you already have, or download it
    profiles.py       Embedding model profiles: how each model must be run and prompted
    runtime.py        One ``llama-server --embeddings`` per profile, started and supervised by our server
  interchange/        Versioned archive format for export / import
    archive.py        ``infocabulator.archive`` v1 — see docs/interchange-format.md
    exporter.py       Export the library as a versioned archive (docs/interchange-format.md)
    importer.py       Import an archive: replace the library, or merge it into the current one
  resolution/         Metadata acquisition from external sources
    base.py           Resolver contract. A resolver knows one source and nothing about storage
    pages.py          Generic page title: fetch the document head (no cookies) and read <title> / og:title
    throttle.py       Polite per-host request pacing with a circuit breaker for push-back (429/503)
    worker.py         Background loop: due jobs → resolver chain → item updates, with backoff
    youtube.py        YouTube oEmbed: title, channel and thumbnail without an API key or loading the tab
  service.py          Run the server as a per-user service (M9.3): starts at login, restarts if it crashes
  services/           Use-cases orchestrating repositories
    activity.py       Attention (M6): how long an item was actually in front of you
    curation.py       Human organization: status, priority, notes, titles, tags, window names, saved views
    discovery.py      Discovery (M7.7/7.8): structure you didn't create by hand, offered as suggestions
    embedding.py      Turning content into vectors (M7.6): chunk → embed → store; plus query vectors
    explore.py        Explore: the same items arranged as trees along different hierarchies
    health.py         Health checks (M9.4, M9.8): is this install working, and if not, what to do
    housekeeping.py   Periodic upkeep: retire silent browsers' windows, drop expired queued commands, and
    ingest.py         Ingestion (M7, ADR-0010/0011): captured page → extract → retain
    llm.py            Optional local language model (M7.9) for naming topics. Off unless INFOCAB_LLM_URL is set
    meaning.py        The meaning model (M8.2): one place that turns stored vectors into everything the
    overview.py       Read model: agents → windows → tabs with resolved titles (the 'sessions' hierarchy)
    palette.py        Command palette (M9.11): everything you can go to or do, ranked for what you typed
    planner.py        Plan time (M6): what fits in the next N minutes, and a week of slots
    playback.py       Apply what a content script saw inside a loaded page (player duration, position, …)
    review.py         Resurface & review (M6): bring back what got forgotten; show what actually happened
    search.py         Query → ranked hits, each with every place the item is (or was last) open
    semantic.py       Meaning search and "similar to this" (M7.3/7.8) over stored vectors
    session_sync.py   Reconcile a complete browser snapshot into items, windows and placements (ADR-0004)
    topics.py         Topics by meaning (M7.8): cluster item vectors, name, explain, measure stability
  storage/            SQLite persistence. Each repository owns its tables
    action_log.py     The action journal's storage (M9.2). Owns: action_log
    active.py         What is *active* — the one definition every view, count and background job uses
    backups.py        Backups of the database (M9.1): consistent snapshots, rotation, restore
    content.py        Captured page content (M7): writes exactly what the retention level allows (ADR-0011)
    database.py       SQLite connection with re-entrant transactions and ordered migrations
    devices.py        Paired devices: other machines' browsers / dashboards allowed to use this hub (ADR-0007)
    discovery.py      Facts for discovery (M7.7) and the user's decisions on suggestions
    events.py         Activity log (M6): what happened to which item, when — the basis for history,
    item_query.py     Read-only filtered item queries
    items.py          Items: one row per page identity, with titles, metadata and curation. Owns: items
    jobs.py           Persistent resolution job queue (survives server restarts)
    map_positions.py  Where each page sits on the Meaning map, kept so the map stays put (M8.2)
    meta.py           Small key/value settings owned by the server (instance id, UI defaults, …)
    migrations.py     Ordered schema migrations. Append only — never edit a released entry
    outbox.py         Commands waiting for an offline browser; delivered when it reconnects, or expire
    search_index.py   Owns the FTS5 table. Nobody else reads or writes ``items_fts`` (ADR-0002)
    sessions.py       Agents, windows and placements — *where* items are open
    stashes.py        Stashes: named collections of closed tabs (M5). Items stay in the library
    store.py          Store: one Database, all repositories. The unit the rest of the app depends on
    tags.py           Hierarchical tags and which items carry them. Owns: tags, item_tags
    topics.py         Topic runs (M7.8): clusters found by meaning, persisted so pages load instantly
    vectors.py        Embedding vectors (M7.6), with an in-memory matrix per profile for fast similarity
    views.py          Saved views ("points of view"): named queries in the search language
```

Dependency direction: `api/bridge → services/resolution/interchange → storage → domain`
(`content/` and `embedding/` are leaf libraries at the bottom). `domain` imports nothing from
the project and does no I/O; nothing imports `api`; only `container.py` builds the
Container. All three are enforced by `tests/test_conformance.py`.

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

### 4.10 End-to-end tooling (`server/devtools/`)

Every tool is a `uv run infocab-…` entry point (`server/pyproject.toml`; the check runner is
`infocab-check`); the server never imports `devtools` (a conformance test). `harness.py` runs the real app in-process (uvicorn on its own
event loop, throwaway data dir, no outbound lookups) and speaks the wire protocol as a simulated browser (which
can also answer commands); `chrome.py` drives headless Chrome over the DevTools protocol (real
key input, screenshots); `firefox.py` drives a real headless Firefox over Marionette
(installs the extension, privileged tab control, refuses to start while a Firefox update is
staged); `checks.py` / `firefox_checks.py` hold the named checks behind `make e2e`,
`make e2e-real`, `make e2e-pages`, `make e2e-firefox` — each check declares what it needs, and
the runner fails a name it can't run. Also: `scale.py` (load test with budgets, `make scale`),
`coldstart.py` (a fresh clone installs and runs, `make coldstart`), `fixtures.py` (saved copies of the real pages `make e2e-real` reads, so it runs
offline; `uv run infocab-fixtures` re-saves them), `walkthrough.py` +
`walkthrough_data.py` (an invented library through the real paths, every screen photographed
for `docs/tour.md`, `make walkthrough`), `topic_split.py` (what
Split would offer, on a copy of a library), `module_map.py` (§3), `vendor_eva.py` /
`vendor_fonts.py` (refresh the vendored UI kit and fonts), `shot.py` (screenshot any page).

### 4.11 What is active (ADR-0013)

`storage/active.py` is the one definition of _active_ (open in an open window): `active_sql()`
for SQL, `Store.active` for Python. The query model's `scope` defaults to `ACTIVE`; every view,
count and background job starts from the active set. Housekeeping forgets untouched history
after `history_days` via `Store.forget_history` (each repository removes what it owns).

### 4.12 Meaning (M8.2, ADR-0014)

`services/meaning.py` is the meaning model over open pages: vectors → neighbours → topics →
your structure. It computes the 2-D map layout, neighbours with matching sections, query
placement, outliers, bridges, cross-tables and comparisons; `api/routes_meaning.py` renders the
Map/Structure/Compare/Model pages and HTML fragments; `static/meaning.js` only draws the map
and swaps fragments. Map positions are kept (`storage/map_positions.py`): new pages are placed
by nearest neighbours, _Re-arrange_ re-lays and Procrustes-aligns onto the old map; topics carry
a `stable_id` across runs (member overlap) with stability hysteresis.

Colour on the map: 3 hues validated all-pairs (no fourth passes on a scatter) × one shape
per slot (● ■ ▲ ◆ ▼ ✚ ★ ▶) — 8 groups coloured at once, each unique; a new group takes the
free slot whose hue is least used nearby. Filled = read, ring = title only.

### 4.13 Interface (ADR-0015)

The dashboard is built on eva-ui, vendored in `api/static/vendor/eva-ui/` (with self-hosted
fonts in `vendor/fonts/`). `static/app.css` is our layout system on eva tokens: app shell,
page anatomy (`_ui.html` → `page_head`), 12-column grid of panels, toolbars, tables. Every
template uses eva components; the theme is a cookie rendered server-side.

### 4.14 Running by itself (M9, ADR-0016)

- **Backups** (`storage/backups.py`): SQLite online backup → gzip → atomic rename in
  `<data dir>/backups/`; nightly (housekeeping), before history expiry, before a migration
  (`Database(before_migrate=…)`), before a restore; rotation 7 daily / 4 weekly / 5 "before".
- **Undo** (`bridge/journal.py` over `storage/action_log.py`): every action that closes,
  stashes, tags or decides records what it did; undo replays the inverse — the `reopen`
  primitive (docs/protocol.md) for closed tabs, per window, only for closes the browser
  confirmed. 24 h window. Lives in `bridge/` because undo drives browsers.
- **Health** (`services/health.py`): one list of checks for `infocab doctor`, `/api/doctor`
  and the System page — each with a status and the fix.
- **Service** (`service.py`): a launchd LaunchAgent or a systemd user unit running this
  checkout's server, restarted on crash, logging to a rotated file.
- **Fresh derived data:** topics re-found when the open set changed (`TopicService.
  refresh_if_needed`, hourly at most); unloaded tabs read a few at a time while the browser
  reports idle (`bridge/trickle.py`, the `idle` message); address churn (same page, new
  query) is forgotten in session sync.
- **Live pages** (`api/routes_live.py`): one server-sent-event stream per open dashboard page;
  every 2 s the server reads cheap state and sends only what changed (status, reading
  progress, topic runs). `static/live-events.js` patches the page; `static/notify.js` turns
  results into toasts with Undo; `static/palette.js` is ⌘K over `services/palette.py`.

### 4.15 Topic splits (Discover → Split…, ADR-0017)

`split_candidates` (services/topics.py) offers ways to divide one topic: average linkage on
cosine distance and spectral clustering on the neighbour graph, k = 2–4; a page that fits
another group better (negative silhouette) is left out (≤ 1/3); ranked by silhouette × share
kept. You choose; the choice is stored as a `SplitRecord` (the topic's pages and the groups)
in meta, and `apply_splits` re-applies it after every clustering to the cluster that is the
same topic (Jaccard), placing new pages in the nearest group. `Params.detail`
(broad/auto/fine) scales the automatic minimum topic size.

## 5. Security

Server binds to 127.0.0.1 by default. Every request needs a token as
`Authorization: Bearer`, `?token=` on the WebSocket, or an HttpOnly SameSite
cookie set by `/ui/login`:

- the **owner token** (data dir, mode 0600) — accepted only from loopback;
- **device tokens** (M4) — issued by pairing, stored as SHA-256, revocable,
  usable from the network when the hub binds beyond loopback (ideally with TLS).
  Device management is owner-only. Outbound requests: YouTube oEmbed and (configurable)
  page-title fetches only. No cookies are sent to third-party sites.

Every request must also be addressed to a name the server answers to (`api/hosts.py`, M9.14):
IP literals, `localhost`, this machine's name, `INFOCAB_ALLOWED_HOSTS` — a defence against DNS
rebinding, where another site reaches the local server through a domain it controls.

## 6. Data directory

`platformdirs.user_data_dir("infocabulator")` (macOS: `~/Library/Application Support/infocabulator`),
Linux: `~/.local/share/infocabulator`; override with `INFOCAB_DATA_DIR`. Contains
`infocab.sqlite3` (the library), `token`, `backups/`, `logs/` (when run as a service) and
`models/` (embedding model files). The checkout holds only code.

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
