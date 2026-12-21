# Extension ⇄ Server Protocol (v1)

Transport: one WebSocket per browser profile at
`ws://127.0.0.1:8737/ws?token=<token>`. JSON text frames, each an object with a
`type` discriminator. Models: `server/src/infocabulator/bridge/protocol.py`
(source of truth).

## Handshake

1. Client connects, sends `hello` first.
2. Server replies `welcome` (or `error` + close if protocol mismatch).
3. Client sends a full `snapshot` immediately, then whenever the session changes.

## Client → server

```jsonc
{ "type": "hello", "protocol": 1, "agent_id": "uuid", "browser": "Firefox 146.0", "label": "",
  "capabilities": ["tab_groups"],     // M3: optional browser features the server may use
  "machine": "Studio Mac", "platform": "mac/aarch64", "version": "0.11.1" }   // M4: provenance; M9.4: extension version (optional)

{ "type": "snapshot", "windows": [
  { "window_uid": "uuid", "focused": true, "incognito": false, "tabs": [
    { "tab_uid": "uuid", "index": 0, "url": "https://www.youtube.com/watch?v=…",
      "title": "…", "pinned": false, "discarded": true, "active": false,
      "last_accessed": 1765380000000,
      "created_at": 1765300000000 } ] } ] }   // M3.2: tab-open stamp (null = unknown)

{ "type": "command_result", "command_id": "…", "ok": true, "error": null,
  "data": { "window_uid": "uuid" } }   // M4: optional result data (open_window)

// M2 — from the YouTube content script (via the background page): on page load and
// in-page navigation (from YouTube's own player data), while playing (every 15 s), and on
// play/pause/seek/rate change/hide. position_sec/playback_rate/paused are null until the
// video has actually been played.
{ "type": "page_meta", "tab_uid": "uuid", "url": "https://www.youtube.com/watch?v=…",
  "title": "…", "channel": "…", "published_at": "2009-10-24T23:57:33-07:00",
  "duration_sec": 213.4, "position_sec": 61.9, "playback_rate": 1.5, "paused": true }
```

Snapshots are **complete state**, not deltas (ADR-0004). The server diffs.

```jsonc
// M7 — the rendered page, from the all-sites capture script (ADR-0010).
// html_gz = base64(gzip(UTF-8 HTML)); the server caps the decompressed size at 16 MB.
{
  "type": "page_capture",
  "tab_uid": "uuid",
  "url": "https://…",
  "title": "…",
  "language": "en",
  "html_gz": "H4sIA…",
  "reason": "load",
} // load | navigate | idle | hidden


// page_meta (YouTube) also carries "description": the current video's own description.
```

## Server → client

```jsonc
{ "type": "welcome", "protocol": 1, "server_version": "0.1.0", "instance_id": "uuid" }
{ "type": "command", "command_id": "…", "op": "activate", "tab_uid": "uuid" }
{ "type": "command", "command_id": "…", "op": "open", "url": "https://…" }
// M3
{ "type": "command", "command_id": "…", "op": "set_window_title", "window_uid": "uuid", "title": "Rust" }
{ "type": "command", "command_id": "…", "op": "group_tabs", "tab_uids": ["uuid", "…"], "title": "rust", "color": "blue" }
{ "type": "command", "command_id": "…", "op": "ungroup_tabs", "tab_uids": ["uuid", "…"] }
// M4
{ "type": "command", "command_id": "…", "op": "close", "tab_uids": ["uuid", "…"] }
{ "type": "command", "command_id": "…", "op": "discard", "tab_uids": ["uuid", "…"] }
{ "type": "command", "command_id": "…", "op": "open_window", "urls": ["https://…", "…"], "title": "Music" }
{ "type": "command", "command_id": "…", "op": "reopen", "urls": ["https://…"], "indexes": [3], "window_uid": "uuid" }   // M9.2: undo of a close — tabs back at their positions, unloaded; a new window if that one is gone
{ "type": "idle", "state": "idle" }   // M9.6, browser → server: Firefox idle state (active | idle | locked, 60 s); sent after each snapshot and on change
// M5 — move tabs into an existing window, or a new one when window_uid is absent
{ "type": "command", "command_id": "…", "op": "move_tabs", "tab_uids": ["uuid", "…"], "title": "rust" }
{ "type": "error", "message": "…" }
```

## Commands are request/response (ADR-0009)

Every `command` must be answered with a `command_result` carrying the same
`command_id` (`ok: false` + `error` on failure). The server waits up to 5 s and
reports the outcome to whoever asked (dashboard, API). Ops are primitives; the
server decides what to do, the extension only does it.

## Offline browsers (M4)

`open`, `open_window`, `close` and `discard` sent to a browser that isn't connected
are held in the server's outbox and delivered after its next first snapshot
(expire after 24 h by default). `activate`, titles and grouping are never held.

## Versioning

`protocol` is a single integer. Additive message types (e.g. M2 `page_meta`)
do not bump it; servers ignore unknown client fields. Breaking changes bump it
and the server rejects mismatched clients with a readable error.
