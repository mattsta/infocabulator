# Infocabulator

Get control of sprawling browser sessions — dozens of windows, hundreds of
"watch later" YouTube tabs. Every tab gets a persistent identity and a real title;
pages you open are read locally so you can search them by words or by meaning; tags,
stashes, a time-fitting planner, and suggested structure (topics, tabs opened together,
duplicate pages) help you decide what to keep. Several machines can share one library.

```
┌──────────── Firefox ────────────┐          ┌──────────── infocab server (Python) ─────────────┐
│ extension/  (thin bridge, no    │  WS+HTTP │ bridge → session sync → items / placements       │
│ build step, plain ES modules)   │ ───────► │ page capture → extract → embed (local llama.cpp) │
│  • stable tab/window UIDs       │ ◄─────── │ search: titles, page text, meaning (SQLite)      │
│  • session snapshots, captures  │ commands │ planner, review, discover (topics, duplicates)   │
│  • executes browser commands    │          │ dashboard (server-rendered HTML), JSON archive   │
└─────────────────────────────────┘          └──────────────────────────────────────────────────┘
```

## Quick start

```sh
make setup                                     # server dependencies (uv)
brew install llama.cpp                         # optional: meaning search + topics
uv run --project server infocab models install # optional: the embedding model (~330 MB, once)
make serve                                     # http://127.0.0.1:8737
make token                                     # auth token + dashboard login link
```

Load the extension: `about:debugging` → _This Firefox_ → _Load Temporary Add-on…_ →
`extension/manifest.json`. In its options, paste the token. Full details, settings and
troubleshooting: **[docs/runbook.md](docs/runbook.md)**.

## Repository map

| Path                         | What lives there                                                                                |
| ---------------------------- | ----------------------------------------------------------------------------------------------- |
| `docs/runbook.md`            | **How to run it**: server, models, extension, configuration, troubleshooting, release checklist |
| `docs/roadmap.md`            | **Project management source of truth** — milestones, status                                     |
| `docs/plans/`                | Detailed iterative plan per milestone                                                           |
| `docs/architecture.md`       | System design, module responsibilities, data model, flows                                       |
| `docs/protocol.md`           | Extension ⇄ server wire protocol                                                                |
| `docs/interchange-format.md` | Export / import archive format                                                                  |
| `docs/decisions/`            | Architecture Decision Records                                                                   |
| `CHANGELOG.md`               | What each release contains                                                                      |
| `server/`                    | Python package `infocabulator` (uv project); `server/devtools/` end-to-end tooling              |
| `extension/`                 | Firefox WebExtension (MV2, plain JS, no bundler)                                                |

## Common commands

```sh
make check      # lint + server tests + extension tests + Mozilla web-ext lint
make e2e        # real server + simulated browser: every page and endpoint
make e2e-real   # + real pages (headless Chrome) and the real model; screenshots
uv run --project server infocab export backup.json
uv run --project server infocab import backup.json --mode merge
```
