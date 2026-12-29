# Infocabulator

Get control of sprawling browser sessions — dozens of windows, hundreds of
"watch later" YouTube tabs. Every tab gets a persistent identity and a real title;
pages you open are read locally so you can search them by words or by meaning; tags,
stashes, a time-fitting planner, and suggested structure (topics, tabs opened together,
duplicate pages) help you decide what to keep. Everything runs on your own machine.

```
┌──────────── Firefox ────────────┐          ┌──────────── infocab server (Python) ─────────────┐
│ extension/  (thin bridge, no    │  WS+HTTP │ bridge → session sync → items / placements       │
│ build step, plain ES modules)   │ ───────► │ page capture → extract → embed (local llama.cpp) │
│  • stable tab/window UIDs       │ ◄─────── │ search: titles, page text, meaning (SQLite)      │
│  • session snapshots, captures  │ commands │ planner, review, discover (topics, duplicates)   │
│  • executes browser commands    │          │ dashboard (server-rendered HTML), JSON archive   │
└─────────────────────────────────┘          └──────────────────────────────────────────────────┘
```

Each install is its own island: one server per machine, for that machine's Firefox.

## Tour

Search by words or by meaning — a question finds the pages that answer it:

![Search by meaning](docs/images/search-meaning.webp)

Structure found for you, applied only when you accept it — topics by meaning, tabs opened
together, identical pages:

![Discover](docs/images/discover.webp)

Every open page placed by what it is about:

![Meaning map](docs/images/meaning-map.webp)

**[The full tour](docs/tour.md)** shows every screen: Library, Sessions, Plan, Triage,
Clean-up, Stash, Tags, Content, System, Activity, the ⌘K palette, splitting a topic, themes.
The screenshots use a made-up library and are regenerated from the real app with
`make walkthrough`.

## Install on a new machine

### 1. Prerequisites

| What                                                               | Why                                                                               | macOS                                  | Linux                                                                                                                        |
| ------------------------------------------------------------------ | --------------------------------------------------------------------------------- | -------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| git, make                                                          | get and run it                                                                    | `xcode-select --install`               | `sudo apt install git make` (or your distro's)                                                                               |
| [uv](https://docs.astral.sh/uv/)                                   | Python and dependencies (it downloads the right Python by itself)                 | `brew install uv`                      | `curl -LsSf https://astral.sh/uv/install.sh \| sh`                                                                           |
| Firefox ≥ 139                                                      | the browser it manages                                                            | [firefox.com](https://www.firefox.com) | Mozilla's build or your distro's                                                                                             |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) _(recommended)_ | `llama-server` for search by meaning and topics; everything else works without it | `brew install llama.cpp`               | a [release build](https://github.com/ggml-org/llama.cpp/releases) or your distro's package; `llama-server` must be on `PATH` |
| Node.js _(development only)_                                       | extension tests and Mozilla's linter (`make check`)                               | `brew install node`                    | your distro's `nodejs`                                                                                                       |
| Chrome or Chromium _(development only)_                            | automated real-page checks (`make e2e-real`)                                      | from google.com                        | `chromium`                                                                                                                   |

### 2. Server

```sh
git clone <this repository's URL> infocabulator
cd infocabulator
make setup        # dependencies (and Python) via uv
make models       # the embedding model (~330 MB, once; skip if you skipped llama.cpp)
make serve        # try it in the foreground: http://127.0.0.1:8737 — Ctrl-C to stop
```

When it works, let it run by itself (starts at login, restarts on a crash, logs to a file):

```sh
make service      # macOS: a LaunchAgent; Linux: a systemd user unit
```

### 3. Extension

1. Firefox → `about:debugging#/runtime/this-firefox` → **Load Temporary Add-on…** →
   choose `extension/manifest.json` from this folder.
2. `about:config`: set `extensions.webextensions.keepStorageOnUninstall` and
   `extensions.webextensions.keepUuidOnUninstall` to `true` (keeps its settings and identity
   across reloads).
3. `make token` prints the token and a dashboard login link. In the extension's options
   (`about:addons` → Infocabulator → Options) paste the token → **Save & connect**.

A temporary add-on is removed when Firefox quits: after each Firefox restart, repeat step 1
(nothing is lost — your library lives in the server). For a permanent install see
[runbook §2C](docs/runbook.md#c-permanent-install-later).

### 4. Check

```sh
make doctor       # ✓ / ! / ✗ for server, browsers, database, disk, backups, model,
                  # reading, topics, history and the service — each with what to do
```

Open the dashboard with the link from `make token`. **System** shows the same checks;
**⌘K / Ctrl-K** jumps anywhere.

## Run and maintain

| Task                        | Command                                                                                                                                                                         |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Is everything working?      | `make doctor` (or the dashboard's System page)                                                                                                                                  |
| Back up now                 | `make backup` — automatic anyway: nightly, before expiring history, before upgrades                                                                                             |
| List / restore backups      | `uv run --project server infocab backups` · to restore: `… infocab service uninstall`, `… infocab restore FILE`, `make service` ([runbook §4c](docs/runbook.md#4c-backups-m91)) |
| Upgrade                     | `git pull && make setup && make service`, then reload the extension in `about:debugging`                                                                                        |
| Service status / remove     | `uv run --project server infocab service status` · `… infocab service uninstall`                                                                                                |
| Logs                        | `<data dir>/logs/server.log` (rotated)                                                                                                                                          |
| Export / import the library | `uv run --project server infocab export library.json` · `… infocab import library.json --mode merge`                                                                            |
| Move to another machine     | export → copy the file → install there → import (or copy the latest backup and `infocab restore` it)                                                                            |
| Uninstall                   | `infocab service uninstall`, remove the extension in `about:addons`, delete this folder and the data dir                                                                        |

**Data dir:** macOS `~/Library/Application Support/infocabulator`, Linux
`~/.local/share/infocabulator` — the database, backups, logs, models and the token.
Override with `INFOCAB_DATA_DIR`. Every setting is an `INFOCAB_*` environment variable:
[runbook §5](docs/runbook.md#5-defaults-worth-knowing).

**Privacy:** the only outbound requests are YouTube oEmbed lookups for video titles and the
one-time model download from Hugging Face. Page content never leaves the machine; private
windows are never read. The server listens on `127.0.0.1` only and answers to local names
only.

Everything else — using it, settings, troubleshooting — is in
**[docs/runbook.md](docs/runbook.md)**.

## Security and privacy

- **Local only by default.** The server listens on `127.0.0.1`: nothing else on the network
  can reach it. Each install is its own island.
- **Every request is authenticated:** the owner token (in the data dir, readable only by
  you, accepted only from this machine) or a paired device's token. The dashboard keeps it
  in an HttpOnly, SameSite cookie.
- **The login link from `make token` contains the owner token** — treat it like a
  password. After you use it, it is in your browser's history.
- **Host check:** requests must be addressed to this machine (an IP, `localhost` or its own
  name), which blocks DNS rebinding — a web page reaching the local server through a
  domain it controls. More names: `INFOCAB_ALLOWED_HOSTS`.
- **What leaves the machine:** YouTube oEmbed lookups for video titles and thumbnails, and
  the one-time model download from Hugging Face. Fetching other pages' titles is off by
  default. `INFOCAB_LOOKUPS=0` turns off every outbound lookup.
- **Page content stays local:** pages are read by your browser and processed on this
  machine; what is kept on disk follows the retention level (runbook §5). Private windows
  are never read.
- **Several machines (LAN hub)** — `INFOCAB_HOST=0.0.0.0` with TLS and device tokens — exists
  but has not been reviewed for untrusted networks; it is off by default and not
  recommended yet.
- Found a security problem? Please open a private security advisory on the repository
  rather than a public issue.

## Development

```sh
make help         # every target
make test         # server tests only           make lint / make fmt   # ruff check / format
make ext-test     # extension unit tests (Node)  make ext-lint         # Mozilla's web-ext lint
make schema       # regenerate the archive JSON schema after changing the export format
make check        # ruff, server tests, extension tests, Mozilla's web-ext lint
make e2e          # real server + simulated browser: every page and endpoint answers
make e2e-real     # + real pages in headless Chrome, the real model, live updates, ⌘K
make e2e-pages    # every page, full length, in all six themes (script errors fail)
make e2e-firefox  # the real extension in a throwaway headless Firefox (refuses while a
                  # Firefox update is staged; INFOCAB_FIREFOX=/path to choose a Firefox)
make scale        # 800 tabs / 2 000 items: every page timed against its budget
make coldstart    # a fresh clone in a temp folder installs, starts and passes its tests
make walkthrough  # synthetic library → screenshots of every screen (docs/tour.md)
uv run infocab-fixtures  # re-save the real pages make e2e-real reads (offline otherwise)
```

Tooling lives in `server/devtools/` (`cd server && uv run infocab-check --help`).

## Repository map

| Path                         | What lives there                                                                                |
| ---------------------------- | ----------------------------------------------------------------------------------------------- |
| `docs/runbook.md`            | **How to run it**: install, use, configuration, maintenance, troubleshooting, release checklist |
| `docs/roadmap.md`            | **Project management source of truth** — milestones, status                                     |
| `docs/plans/`                | Detailed iterative plan per milestone                                                           |
| `docs/architecture.md`       | System design, module responsibilities, data model, flows                                       |
| `docs/protocol.md`           | Extension ⇄ server wire protocol                                                                |
| `docs/interchange-format.md` | Export / import archive format                                                                  |
| `docs/decisions/`            | Architecture Decision Records                                                                   |
| `CHANGELOG.md`               | What each release contains                                                                      |
| `server/`                    | Python package `infocabulator` (uv project); `server/devtools/` end-to-end tooling              |
| `extension/`                 | Firefox WebExtension (MV2, plain JS, no bundler)                                                |
