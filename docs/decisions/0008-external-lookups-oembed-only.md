# 0008 — External lookups: oEmbed only; everything else from live pages

**Status:** Accepted (2026-12-10) — supersedes the keyless watch-page resolver and
the YouTube Data API resolver briefly added in M2

## Context

M2 first fetched each video's YouTube watch page (~1.5 MB) from the server to get
durations for unloaded tabs, even when the tab was loaded and the page already
had the data. The user's rule: fetching from outside is a last resort.

## Decision

- **oEmbed always**, for videos and playlists: it is ~1 KB and is the only way
  unloaded tabs get searchable titles + channels without loading them.
  Paced at ≤ 1 request/s with jitter (`INFOCAB_OEMBED_INTERVAL`); a 429/503
  pauses _all_ YouTube lookups (honours `Retry-After`, otherwise 60 s doubling
  up to 30 min).
- **Duration, progress, publish date** come only from pages that are actually
  loaded: the content script reads YouTube's in-page player data on load and on
  in-page navigation, and the live position only after real playback.
- **Generic (non-YouTube) page-title fetching is opt-in** (`INFOCAB_RESOLVE_PAGES=1`);
  by default those titles come from the live tab.
- A video counts as resolved with title + channel.

## Consequences

- One tiny request per video, once; no scraping, no API keys, no surprise bandwidth.
- Metadata is exactly what YouTube shows on the page you opened.
  − Unloaded tabs have no duration until opened once, so the M6 time planner can only
  plan items that have been opened at least once (or must show "unknown length").
  − Videos with embedding disabled have no title until opened.
