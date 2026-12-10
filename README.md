# Infocabulator

Get control of sprawling browser sessions — dozens of windows, hundreds of
"watch later" YouTube tabs — by giving every tab a real, persistent identity,
a resolved title, searchable metadata, and (soon) tags, priorities, and a
time-aware viewing planner.

```
┌──────────── Firefox ────────────┐          ┌──────────── infocab server (Python) ────────────┐
│ extension/  (thin bridge, no    │  WS+HTTP │ bridge → session sync → items / placements       │
│ build step, plain ES modules)   │ ───────► │ resolution worker (oEmbed, page titles, …)       │
│  • stable tab/window UIDs       │ ◄─────── │ search (SQLite FTS5 trigram)                     │
│  • debounced session snapshots  │ commands │ interchange (versioned JSON archive)             │
│  • sidebar search, jump-to-tab  │          │ dashboard (server-rendered HTML, zero JS)        │
└─────────────────────────────────┘          └──────────────────────────────────────────────────┘
```

## Quick start

```sh
make setup          # uv sync for the server
make serve          # starts http://127.0.0.1:8737
make token          # prints the auth token + a dashboard login link
make ext-run        # launches a throwaway Firefox profile with the extension loaded
```

Then open the extension's options (about:addons → Infocabulator → Options),
paste the token, and open the sidebar with **Alt+Shift+K**.

To load into your real profile instead: `about:debugging` → *This Firefox* →
*Load Temporary Add-on…* → pick `extension/manifest.json`.

## Repository map

| Path | What lives there |
|---|---|
| `docs/runbook.md` | **How to run it**: server, extension install, configuration, defaults, troubleshooting |
| `docs/roadmap.md` | **Project management source of truth** — milestones, goals, task checklists, status |
| `docs/architecture.md` | System design, module responsibilities, data model, flows |
| `docs/protocol.md` | Extension ⇄ server wire protocol |
| `docs/interchange-format.md` | Export / import archive format |
| `docs/decisions/` | Architecture Decision Records (why things are the way they are) |
| `server/` | Python package `infocabulator` (uv project) |
| `extension/` | Firefox WebExtension (MV2, plain JS, no bundler) |

## Common commands

```sh
make test       # server test suite
make lint       # ruff lint + format check
make check      # lint + test + web-ext lint
uv run --project server infocab export backup.json
uv run --project server infocab import backup.json --mode merge
```
