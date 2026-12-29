# Runbook

## 0. Prerequisites

The README's **Install on a new machine** has the table with per-OS commands. In short:

- macOS or Linux with git, make and [`uv`](https://docs.astral.sh/uv/) (uv downloads the
  right Python by itself)
- Firefox ≥ 139 (tab groups)
- [`llama.cpp`](https://github.com/ggml-org/llama.cpp) for meaning search and topics:
  `llama-server` on `PATH` (macOS `brew install llama.cpp`; Linux a release build or your
  distro's package). Without it everything else still works.
- Development only: Node (`make check`, `make ext-run`), Chrome/Chromium (`make e2e-real`;
  `INFOCAB_CHROME=/path` if it isn't found), and for `make e2e-firefox` a Firefox it can
  drive with a throwaway profile — found in `/Applications` (macOS) or `/usr/lib/firefox`,
  `/opt/firefox`, `PATH` (Linux); `INFOCAB_FIREFOX=/path` to choose. On Linux use Mozilla's
  build, not a snap/flatpak.

`make coldstart` proves these are all a new machine needs: it clones the repository into an
empty temp folder, installs, starts the server with an empty data directory, opens the
dashboard with the token, runs `doctor` and every test there.

## 1. Start the server

```sh
git clone <this repository's URL> infocabulator && cd infocabulator   # first time
make setup        # first time only (and after dependency changes)
make serve        # foreground; Ctrl-C to stop
```

Check it from another terminal:

```sh
curl -s http://127.0.0.1:8737/api/health     # {"ok":true,...}
make token                                    # prints token + dashboard login link
```

### 1b. Embedding model (first time)

```sh
make models                                               # = install + check, below
uv run --project server infocab models install            # the default model (~330 MB, once)
uv run --project server infocab models install --from ~/somewhere/models   # or link files you have
uv run --project server infocab models check              # each installed model runs
```

Files come from the models' official Hugging Face repositories and live in
`<data dir>/models/<profile>/`. `--dry-run` only checks the source exists. The server starts
`llama-server` on demand; with no model, search by words still works and Discover shows
only the fact-based groups.

The server must be running for search and sync. If it's down, the extension
keeps retrying (1 s → 30 s backoff) and sends a full snapshot when it reconnects,
so nothing is lost; you just can't search until it's back.

### 1b′. Is everything working? (M9.4)

`make doctor` (= `uv run --project server infocab doctor`) — ✓/!/✗ per check (server, database, disk, backups,
meaning model, catch-up, page captures, browsers and extension versions, topics, history,
service) with what to do. The dashboard's **System** page shows the same.

### 1c. Run it as a service (M9.3)

```sh
uv run --project server infocab service install --dry-run   # show the file, change nothing
uv run --project server infocab service install             # start at login, restart on crash
uv run --project server infocab service status
uv run --project server infocab service uninstall
```

macOS: a LaunchAgent (`~/Library/LaunchAgents/com.infocabulator.server.plist`); Linux: a
systemd user unit. Only that one per-user file is written. The service runs this checkout's
server with your current `INFOCAB_*` settings, logs to `<data dir>/logs/server.log` (rotated,
5 MB × 5). Stop `make serve` first — both can't use the port. After `git pull` + `make setup`,
`infocab service install` again restarts it on the new code.

## 2. Install the extension

Pick one:

### A. Temporary add-on in your real profile (fastest; use this to start)

1. Open `about:debugging#/runtime/this-firefox`
2. **Load Temporary Add-on…** → select `extension/manifest.json`
3. ⚠️ Temporary add-ons are **removed when Firefox quits**. Before your first
   restart, set these in `about:config` so a reload keeps the same identity and token:

   - `extensions.webextensions.keepStorageOnUninstall` → `true`
   - `extensions.webextensions.keepUuidOnUninstall` → `true`

   After each Firefox restart, repeat step 2. Your tab UIDs survive in the session
   either way, and titles are stored by content on the server, so nothing is lost.

### B. Throwaway test profile

`make ext-run` launches a separate, empty Firefox profile with the extension loaded
and live-reloading. Good for development, **not** for your real tabs.

### C. Permanent install (later)

Release Firefox only installs signed extensions. Options:

- Sign it as _unlisted_ (private, self-distributed) via addons.mozilla.org with
  `web-ext sign --channel unlisted` (needs free AMO API credentials), then install the `.xpi`.
- Or use Firefox Developer Edition/Nightly with `xpinstall.signatures.required = false`
  and install the output of `npx web-ext build --source-dir extension`.

## 3. Connect the extension to the server

1. `about:addons` → Infocabulator → **Options** tab (labelled _Preferences_ in some versions)
2. Server URL: `http://127.0.0.1:8737` (default)
3. Token: paste the output of `make token`
4. **Save & connect** — expect "Connected to server … N items, M open tabs" and `Bridge: connecting`/`connected`

Within a second or two, the server log shows `snapshot from <agent>: …`, and
resolution starts in the background.

## 4. Use it

- **Sidebar:** `Alt+Shift+K` (or View → Sidebar → Infocabulator).
  Type to search; ↑/↓ to move; Enter or click to jump; Esc to clear.
  Change the shortcut in `about:addons` → ⚙ → _Manage Extension Shortcuts_.
- **Dashboard:** sidebar footer → _Open dashboard_, or the login link from `make token`.
  _Library_ = search everything; _Sessions_ = browser → windows → tabs.
- **Only open tabs, by default, everywhere** (ADR-0013): every page, count and search covers
  items open now. Add `is:any` to include closed ones, `is:closed` for only those. Closed items
  you never touched (no tag, note, priority, status, stash) are forgotten after 30 days
  (`INFOCAB_HISTORY_DAYS`, `0` = keep).
- **Search language** (sidebar and dashboard): `rust async #learn/rust is:queued is:open
kind:video site:youtube.com p:2 sort:-added`. `sort:` takes any column (`added`, `accessed`,
  `title`, `length`, …), `-`/`+` for direction. Save any search as a _view_ (it keeps its
  columns and sort).
- **Live search:** Library and Explore update as you type or change a dropdown; `/` jumps to
  the search box.
- **Dates:** _Tracked_ = when Infocabulator first saw it; _Opened_ = when the tab was opened
  (stamped by the extension — tabs that existed before are "unknown"); _Last viewed_ = Firefox's
  own last-viewed time; _Published_ = the page's date. Filter any of them: `opened:7d`,
  `viewed:>90d`, `added:<30d`, `published:>1y`.
- **Library columns:** _Columns_ picker above the table; click any header to sort, again to
  reverse. "Make these the default" stores your preferred set.
- **Declutter:** search (e.g. `idle:30d is:open`), open _Declutter the open tabs matching
  this search_ → **Stash & close**, **Unload**, or **Gather into one window**. Single tabs:
  ✎ → Stash. Whole windows: Sessions → Stash window. Everything stashed lives on the
  _Stash_ page — restore as a window in any browser, or one item at a time.
- **Plan:** "I have N minutes" picks the best set that fits (priority, half-watched, queued,
  waiting longest), plus a week plan from your own slots (edit under _Playback speed and weekly
  time slots_). Only items with a known length can be planned — open a video once to learn it.
- **Review:** forgotten items a few at a time (Keep hides one for 30 days), this week's digest,
  weekly history, and "saving vs getting through" by tag or channel. _Attention_ is approximate.
- **Clicking a title** brings up the tab if it's already open (no copies); Ctrl/Cmd-click
  for a new tab. **Clean-up** can close duplicate copies, keeping the one you viewed last.
- **Page content (M7):** every page you open is read; _Content_ sets what is kept afterwards
  (`full` text / `digest` description+headings+key phrases (default) / `vectors` / `skip`), per site
  if you like, and can forget a site's content. Each item's ✎ page shows what was captured.
  Search finds words inside pages (`full`) and anything by **meaning** at every level
  except `skip`; each hit says why it matched. `mode:exact` / `mode:meaning` narrow it.
  Bulk actions (stash/unload/gather) only ever use exact matches.
- **Theme:** picking one on the dashboard also sets the extension's sidebar and options.
- **⌘K / Ctrl-K** anywhere: jump to a section, tag or saved view, bring up an open page, or run
  an action (find topics, back up now, re-arrange the map, close duplicates).
- **Live:** open dashboard pages update by themselves (header counts, reading progress, “new
  topics found”); results of actions appear as toasts — with **Undo** where it applies.
- **Undo:** stashing, closing duplicates, keep-one-copy, closing a tab, tagging in bulk and
  deciding suggestions can be undone — the Undo button beside the result (or `u`), or
  _Activity_ (last 24 h). Closed tabs come back where they were, unloaded.
- **Themes:** the dashboard uses the eva-ui kit; pick one of six themes in the strip under the
  navigation (remembered per browser).
- **Meaning:** your open tabs laid out by meaning. Pages keep their place (closing a tab moves
  nothing else; new pages land among their neighbours; _Re-arrange_ re-lays the map aligned to
  the old one); colour choices are remembered; topics keep their identity across re-runs. _Map_: colour by topic, tag, site or age
  (click a legend entry to colour it — three at a time); click a dot for its topics and nearest
  pages; Shift-drag around dots to tag, group or stash them; _Search by meaning_ drops a ◆
  among the pages it matches. With a page or search in focus, the _related above_ slider draws
  lines to every page above it, live. _Structure_: topics against your tags,
  sites or when opened; bridges between topics; outliers. _Compare_: two pages side by side.
  _Model_: coverage, re-run topics with other settings, how sure each topic is.
- **Discover:** structure found for you (open tabs by default; switch to include closed tabs), applied only when you accept it — _Topics by meaning_
- **A topic mixes unrelated pages?** Discover → **Split…** shows the ways its pages separate
  by meaning, cleanest first, each group named and listed — choose one, or tick pages to make
  them their own topic. Kept when topics refresh (new pages join the closest group); **Merge
  N split topics back** forgets them. **Topic detail** (Broader / Automatic / Finer) changes
  how big topics are everywhere. To see what Split would offer for every topic, without
  changing anything: `cd server && uv run infocab-topic-split [--topic WORDS]`.
  (press **Find topics**), _Opened together_, _Same content at different URLs_ (**Keep one copy**),
  _Linked to each other_. Accept as a tag, a browser tab group or a stash, or dismiss for good.
- **Read unloaded tabs:** Content → _Read now_ loads a few unloaded tabs at a time, reads them,
  unloads them again. Needed once after a restart for meaning search to cover everything.
- **Transcripts & PDFs:** a video's transcript is kept when YouTube's own page fetches it —
  open **Show transcript** under the video once (reliable); captions on may also work; hits
  jump to the moment (▶ 12:34). PDFs opened in
  Firefox are re-downloaded once by your browser and their text read.
- **Models:** `uv run --project server infocab models check` (each embedding model runs) and
  `… models verify` (stored vectors are sound). Optional topic names from a local chat model:
  `INFOCAB_LLM_URL=http://127.0.0.1:8080/v1` (any OpenAI-compatible local server).
- **Explore:** the same items as trees — by tag, domain, channel, date added, status, window.
- **Organize:** ✎ next to any item; _Triage_ for one-at-a-time inbox decisions (keys
  `q` queue, `w` watching, `d` done, `x` drop, `3` important, `s` skip, `t` type tags);
  _Tags_ to rename/move/delete whole branches; _Sessions_ to name windows (the name
  shows in Firefox's title bar).
- **Right-click a tab** → Infocabulator → status / priority / tag / organize.
- **Native tab groups:** "Group tabs" buttons appear only if your Firefox exposes the
  tab-groups extension API (the extension reports it on connect).
- **Backup:** `uv run --project server infocab export ~/infocab-backup.json`

## 4b. Several machines on your network (M4)

One machine is the **hub** (runs the server); every browser on every machine connects to it.

On the hub:

```sh
# Recommended: TLS with a locally trusted certificate (https://github.com/FiloSottile/mkcert)
mkcert -install && mkcert -cert-file hub.pem -key-file hub-key.pem hub.local 192.168.1.10
INFOCAB_HOST=0.0.0.0 INFOCAB_TLS_CERT=hub.pem INFOCAB_TLS_KEY=hub-key.pem make serve
uv run --project server infocab pair "Studio Mac"     # prints that machine's token once
```

(The other machine must trust the mkcert CA too: copy `mkcert -CAROOT`'s rootCA.pem there and
import it into Firefox → Settings → Certificates. Or skip TLS on a private network such as
Tailscale.)

On each other machine: install the extension, then Options → Server URL
`https://hub.local:8737`, Token = the paired token, Machine name = "Studio Mac" →
Save & connect → allow the permission prompt. Its dashboard: `…/ui/login?token=<device token>`.

Then:

- `on:studio` in any search; the sidebar shows "on Studio Mac › Window 2".
- Sidebar: **Enter** brings a tab from another machine here (videos resume where you were),
  **Shift+Enter** moves it (closes it there).
- Item page: open on any machine, close/unload it anywhere. Sessions page: send a whole window.
- Offline machines get open/close/unload actions when they reconnect (within 24 h).
- `infocab devices` / `infocab revoke NAME` (or the Devices page on the hub) to manage access.

⚠️ If you put a reverse proxy on the hub machine (nginx, `tailscale serve`, …) it must pass
`X-Forwarded-For`; otherwise remote callers look local and the owner token would work remotely.

## 4c. Backups (M9.1)

The server backs up its database by itself: **nightly**, **before every schema migration**
(an upgrade) and **before history expiry deletes anything**. Snapshots are consistent while
the server runs, gzipped, in `<data dir>/backups/`. Kept: the newest of each of the last 7
days and 4 weeks before that, plus the 5 newest "before-…" snapshots.

```sh
uv run --project server infocab backup           # now
uv run --project server infocab backups          # list
uv run --project server infocab restore <file>   # stop the server first; the current
                                                 # database is kept as a before-restore snapshot
```

With the service installed, "stop the server" means removing the service (it restarts a
stopped server): `infocab service uninstall` → `infocab restore <file>` → `make service`.
`make backup` is the short form of `infocab backup`; the System page has **Back up now**.

## 4d. Maintenance (upgrade, move, uninstall)

**Where things are.** The data dir holds everything that is yours: `infocab.sqlite3` (the
library), `backups/`, `logs/server.log`, `models/`, `token`. macOS:
`~/Library/Application Support/infocabulator`; Linux: `~/.local/share/infocabulator`
(`$XDG_DATA_HOME` respected); `INFOCAB_DATA_DIR` overrides. The checkout holds only code.

**Upgrade.**

```sh
git pull
make setup          # new dependencies, if any
make service        # reinstall = restart on the new code (or restart `make serve`)
make doctor         # versions, schema, model — the browser line flags an old extension
```

Then `about:debugging` → Infocabulator → **Reload** (accept any new permission). A schema
change migrates the database on start, after taking a `before-migrate` backup.

**Move to another machine (or a fresh install).** Either:

- the whole library with everything: on the old machine `make backup` (or pick a file from
  `infocab backups`), copy it over, install on the new machine (README), then
  `infocab service uninstall` (if installed) → `infocab restore <file>` → `make service`; or
- just the curation (tags, notes, stashes, plans) as portable JSON: `infocab export
library.json` there, `infocab import library.json --mode merge` here
  ([interchange format](interchange-format.md)).

Open tabs come from the browser itself, so a new machine's library fills from its own
Firefox as soon as the extension connects.

**Uninstall.** `uv run --project server infocab service uninstall`; remove the add-on in
`about:addons`; delete the checkout; delete the data dir (back up first if you may want
it again). Nothing else is written anywhere.

## 5. Defaults worth knowing

| Setting                                     | Default                                                     | Change with                                                                     |
| ------------------------------------------- | ----------------------------------------------------------- | ------------------------------------------------------------------------------- |
| Bind address / port                         | `127.0.0.1:8737`                                            | `INFOCAB_HOST`, `INFOCAB_PORT` (then update the extension options URL)          |
| Data directory                              | `~/Library/Application Support/infocabulator` (macOS)       | `INFOCAB_DATA_DIR`                                                              |
| Database / token                            | `infocab.sqlite3`, `token` (mode 0600) in the data dir      | delete `token` + restart to rotate, then re-paste                               |
| YouTube oEmbed pacing                       | 1 request/s (+ jitter); 429/503 pauses all YouTube lookups  | `INFOCAB_OEMBED_INTERVAL` (seconds, min 0.25)                                   |
| No outbound lookups at all (fully offline)  | lookups on (YouTube oEmbed titles)                          | `INFOCAB_LOOKUPS=0` — titles then come only from your browser                   |
| Generic (non-YouTube) page-title fetching   | **off** — titles come from the live tab                     | `INFOCAB_RESOLVE_PAGES=1`                                                       |
| Requests per host                           | ≤ 4/s (0.25 s spacing), 4 concurrent                        | code: `container.py`                                                            |
| Retry schedule                              | 1 min × 4ⁿ, max 6 h, 6 attempts then `failed`               | code: `resolution/worker.py`                                                    |
| Snapshot debounce                           | 750 ms, at most 5 s delay                                   | code: `extension/background/main.js`                                            |
| Private windows                             | extension not allowed (Firefox default)                     | `about:addons` → Run in Private Windows                                         |
| Embedding model (meaning search, topics)    | `embeddinggemma-300m` (in `<data dir>/models/`)             | `INFOCAB_EMBED_PROFILE` (`bge-m3`, `qwen3-embedding-0.6b`, or empty to disable) |
| Page content kept                           | `digest`                                                    | Content page (global + per site)                                                |
| Local chat model for topic names            | off                                                         | `INFOCAB_LLM_URL`, `INFOCAB_LLM_MODEL`                                          |
| Hub bind address                            | `127.0.0.1` (this machine only)                             | `INFOCAB_HOST=0.0.0.0` (+ TLS)                                                  |
| TLS                                         | off                                                         | `INFOCAB_TLS_CERT`, `INFOCAB_TLS_KEY`                                           |
| Silent browser → its windows marked closed  | 72 h                                                        | `INFOCAB_STALE_AGENT_HOURS`                                                     |
| Untouched closed items forgotten after      | 30 days (`0` = keep forever)                                | `INFOCAB_HISTORY_DAYS`                                                          |
| Queued commands for offline browsers expire | 24 h                                                        | `INFOCAB_COMMAND_TTL_HOURS`                                                     |
| Host names the server answers to (M9.14)    | IP addresses, `localhost`, this machine's name and `.local` | `INFOCAB_ALLOWED_HOSTS=hub.lan,other.name`                                      |

## 5b. Performance budgets (M9.13)

`make scale` builds a synthetic library (800 open tabs in 40 windows, 1 200 history items,
meaning vectors with sections, 300 tagged) and times everything below; a page must also show
its real content, so an empty fast page fails. Measured 2026-12-21 on the M-series dev machine:

| What                                                            | Budget      | Measured        |
| --------------------------------------------------------------- | ----------- | --------------- |
| Snapshot sync, 800 tabs                                         | 3 s         | 0.25 s          |
| Topic run                                                       | 60 s        | 4.3 s           |
| Meaning map, first / cached                                     | 20 s / 1 s  | 0.73 s / 0.04 s |
| Library, Explore, Discover, Clean-up, Content, System, Activity | 1–1.5 s     | ≤ 0.04 s        |
| Search (Library by meaning, API)                                | 1.5 s / 1 s | 0.02 s          |
| Command palette                                                 | 0.5 s       | 0.02 s          |
| Doctor                                                          | 1.5 s       | 0.02 s          |
| Live events tick                                                | 0.25 s      | < 0.01 s        |

Run it before a release; a SLOW line fails the run.

## 6. What to expect on the first big sync

- ~800 tabs → one snapshot (~150 KB), processed in well under a second.
- Every YouTube tab gets exactly **one** oEmbed request (~1 KB), once:
  **~800 videos take ~14 minutes** at the default pace. Progress shows in the
  dashboard header ("N resolving") or `/api/status`.
- **Lengths, progress and publish dates only appear for videos you open** (ADR-0008):
  the page reports them on load, and position once you play. Unopened tabs show no length.
- Restored tabs whose Firefox title is meaningful are usable immediately (source
  `session`); URL-titled ones become searchable as oEmbed fills them in.
- Non-YouTube tabs are not fetched: their title comes from Firefox (the saved
  title, or the live title once loaded).
- Pages you have open are read **by your browser** as they load and processed locally
  (text, key phrases, meaning vectors); with the default `digest` level the page text itself
  is not kept. Tabs that were never loaded since a restart are read with Content → _Read now_.
- Privacy: the only outbound requests are oEmbed lookups to youtube.com (plus
  page-title fetches if you opt in) and the one-time model download. Page content never
  leaves the machine; private windows are never read.

## 7. Troubleshooting

| Symptom                                          | Check                                                                                                                                                    |
| ------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Server log busy right after start                | Normal once: it gives every item a meaning vector (~600 items ≈ 10 s), then logs "embedding: caught up". Silent while idle (`make e2e-real` checks this) |
| `unknown host` (HTTP 400)                        | You reached the server by a name it doesn't know (DNS-rebinding defence): use the IP or `localhost`, or add the name to `INFOCAB_ALLOWED_HOSTS`          |
| Sidebar: "Server not reachable"                  | Is `make serve` running? `curl …/api/health`                                                                                                             |
| Sidebar: "Token rejected"                        | Re-paste `make token` output in options                                                                                                                  |
| Bridge stays `connecting`                        | Server log; port matches options URL                                                                                                                     |
| Bridge `error: expected hello with protocol …`   | Extension and server versions differ; reload the extension                                                                                               |
| Durations missing                                | Expected for videos you haven't opened since installing. Open the tab; if still missing, reload the extension and the tab                                |
| Titles stop filling in                           | Server log for `oembed: HTTP 429; pausing YouTube for …` — it resumes on its own                                                                         |
| Progress not updating                            | Reload the extension after upgrading (content scripts only attach to tabs loaded after that); then reload the YouTube tab                                |
| Titles not appearing                             | `/api/status` → `pending_jobs`; server log for oEmbed errors (e.g. offline)                                                                              |
| Extension errors                                 | `about:debugging` → Infocabulator → **Inspect** → Console                                                                                                |
| Meaning search finds nothing / "meaning" missing | `infocab models check`; is `llama-server` installed? Content page shows how many items have vectors                                                      |
| Discover → no topics                             | Needs ≥ 6 items with vectors; press _Read now_ on Content after a restart, then _Find topics_                                                            |
| Transcripts missing                              | Kept only when YouTube's own page loads them: open "Show transcript" under the video once                                                                |
| Start completely fresh                           | stop the server, delete the data directory (export first!)                                                                                               |

## 8. Release checklist

Automated (run before tagging a release):

```sh
make check       # ruff, server tests, extension tests, Mozilla's web-ext lint
make e2e         # a real server + simulated browser: every page and endpoint answers
make e2e-real    # + real pages (saved copies, offline; `uv run infocab-fixtures` refreshes
                 #   them) and the real model: meaning search
                 #   finds the right pages, topics never mix subjects; screenshots
                 #   land in server/e2e-artifacts/ for a visual pass
make e2e-pages   # every page, full length, in all six themes (script errors fail)
make e2e-firefox # the real extension in a real headless Firefox (throwaway profile,
                 #   updates off): connect via options, page + PDF capture, meaning search,
                 #   focus without duplicates, scroll resume, tab groups, reading unloaded
                 #   tabs, YouTube transcript, undo, background reading, sidebar theme
make scale       # 800 tabs / 2 000 items: every page timed against its budget (§5b)
make coldstart   # a fresh clone installs, starts, passes doctor and its tests
make walkthrough # synthetic library → every screen re-photographed (docs/images, docs/tour.md);
                 #   fails if search by meaning misses a question or answers nonsense
```

The tooling lives in `server/devtools/` (`uv run infocab-check --help`): a live
in-process server, a simulated browser speaking the wire protocol, and headless Chrome.
The Firefox check refuses to start while a Firefox update is staged (restart your Firefox
first). It runs its own Firefox with a throwaway profile and
`app.update.disabledForTesting` (as Mozilla's harnesses do). If Firefox has an update
waiting, restart your Firefox first — a pending update can still ask for your password.

Manual, in your real Firefox (what automation can't reach):

1. Reload the extension; accept the new permissions (all websites, network requests, tab
   groups).
2. Your real session syncs: dashboard header shows your windows and tabs.
3. Content → _Read now_ on your real backlog: steady progress, tabs unloaded afterwards.
4. Captions without the panel: with CC on, does a transcript arrive? (Under automation
   YouTube returned empty caption files even to its own player; "Show transcript" works.)
5. Several machines (M4) on your real network.
