# 0005 — Firefox MV2 with persistent background page

**Status:** Accepted (2026-12-10)

## Context

The bridge keeps a WebSocket open so the server can push commands. Firefox MV3
background scripts are non-persistent event pages that may be suspended,
which would drop the socket. Firefox continues to support MV2.

## Decision

Target Manifest V2 with `"persistent": true` background page loading ES modules.

## Consequences

- Long-lived socket, simple reconnect, no keep-alive tricks.
  − If Mozilla ever deprecates MV2, migrate to MV3 with alarm-driven reconnect
  or polling for commands. The extension is small enough to port quickly.
