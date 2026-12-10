# Runbook

## 0. Prerequisites
- macOS/Linux with [`uv`](https://docs.astral.sh/uv/) (manages Python for you)
- Firefox ≥ 128
- Node/npx only if you want `make ext-run`, `make ext-lint`, or to build/sign the extension

## 1. Start the server

```sh
cd infocabulator
make setup        # first time only (and after dependency changes)
make serve        # foreground; Ctrl-C to stop
```

Check it from another terminal:

```sh
curl -s http://127.0.0.1:8737/api/health     # {"ok":true,...}
make token                                    # prints token + dashboard login link
```

The server must be running for search and sync. If it's down, the extension
keeps retrying (1 s → 30 s backoff) and sends a full snapshot when it reconnects,
so nothing is lost; you just can't search until it's back.

There is no auto-start yet (see roadmap backlog). Keep it in a dedicated terminal tab for now.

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
- Sign it as *unlisted* (private, self-distributed) via addons.mozilla.org with
  `web-ext sign --channel unlisted` (needs free AMO API credentials), then install the `.xpi`.
- Or use Firefox Developer Edition/Nightly with `xpinstall.signatures.required = false`
  and install the output of `npx web-ext build --source-dir extension`.

## 3. Connect the extension to the server
1. `about:addons` → Infocabulator → **Options** tab (labelled *Preferences* in some versions)
2. Server URL: `http://127.0.0.1:8737` (default)
3. Token: paste the output of `make token`
4. **Save & connect** — expect "Connected to server … N items, M open tabs" and `Bridge: connecting`/`connected`

Within a second or two, the server log shows `snapshot from <agent>: …`, and
resolution starts in the background.

## 4. Use it
- **Sidebar:** `Alt+Shift+K` (or View → Sidebar → Infocabulator).
  Type to search; ↑/↓ to move; Enter or click to jump; Esc to clear.
  Change the shortcut in `about:addons` → ⚙ → *Manage Extension Shortcuts*.
- **Dashboard:** sidebar footer → *Open dashboard*, or the login link from `make token`.
  *Library* = search everything; *Sessions* = browser → windows → tabs.
- **Backup:** `uv run --project server infocab export ~/infocab-backup.json`

## 5. Defaults worth knowing

| Setting | Default | Change with |
|---|---|---|
| Bind address / port | `127.0.0.1:8737` | `INFOCAB_HOST`, `INFOCAB_PORT` (then update the extension options URL) |
| Data directory | `~/Library/Application Support/infocabulator` (macOS) | `INFOCAB_DATA_DIR` |
| Database / token | `infocab.sqlite3`, `token` (mode 0600) in the data dir | delete `token` + restart to rotate, then re-paste |
| Generic page-title fetching | on | `INFOCAB_RESOLVE_PAGES=0` |
| YouTube watch-page reading (durations without a key) | on | `INFOCAB_SCRAPE_YOUTUBE=0` |
| YouTube Data API key (optional; faster, lighter) | unset | `INFOCAB_YOUTUBE_API_KEY=…` |
| Requests per host | ≤ 4/s (0.25 s spacing), 4 concurrent | code: `container.py` |
| Retry schedule | 1 min × 4ⁿ, max 6 h, 6 attempts then `failed` | code: `resolution/worker.py` |
| Snapshot debounce | 750 ms, at most 5 s delay | code: `extension/background/main.js` |
| Private windows | extension not allowed (Firefox default) | `about:addons` → Run in Private Windows |

## 6. What to expect on the first big sync
- ~800 tabs → one snapshot (~150 KB), processed in well under a second.
- Every YouTube tab is looked up once. Without an API key that is oEmbed plus the
  watch page (for duration): **~800 videos take ~7 minutes and download ~1 GB**,
  once. With `INFOCAB_YOUTUBE_API_KEY` it's one small request per video.
  Watch progress on the dashboard header ("N resolving") or `/api/status`.
- Loaded YouTube tabs report their real length and position from the player
  (every 15 s while playing, and on pause/seek). Ads are ignored.
- Restored tabs whose Firefox title is meaningful are usable immediately (source
  `session`); URL-titled ones become searchable as oEmbed fills them in.
- Non-YouTube pages are fetched **without your cookies**, so login-walled sites
  may give a generic title. Once you visit the tab, its live title outranks that.
- Privacy: page-title fetches reveal the URL to that site (one you already have
  open). oEmbed requests go to youtube.com. Nothing else leaves the machine.

## 7. Troubleshooting

| Symptom | Check |
|---|---|
| Sidebar: "Server not reachable" | Is `make serve` running? `curl …/api/health` |
| Sidebar: "Token rejected" | Re-paste `make token` output in options |
| Bridge stays `connecting` | Server log; port matches options URL |
| Bridge `error: expected hello with protocol …` | Extension and server versions differ; reload the extension |
| Durations missing | Without a key: is `INFOCAB_SCRAPE_YOUTUBE` on? Server log for `watch-page:` messages (a consent page in some regions blocks it — use an API key) |
| Progress not updating | Reload the extension after upgrading (content scripts only attach to tabs loaded after that); then reload the YouTube tab |
| Titles not appearing | `/api/status` → `pending_jobs`; server log for oEmbed errors (e.g. offline) |
| Extension errors | `about:debugging` → Infocabulator → **Inspect** → Console |
| Start completely fresh | stop the server, delete the data directory (export first!) |
