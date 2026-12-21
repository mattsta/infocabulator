# 0004 — Full debounced snapshots instead of event deltas

**Status:** Accepted (2026-12-10)

## Context

Tab events (create/move/attach/detach/update/remove) are numerous and easy to
miss across disconnects, leading to drift.

## Decision

On any relevant event the extension schedules a **complete** session snapshot
(debounce 750 ms, max wait 5 s) and sends it on (re)connect. The server
reconciles in one transaction.

## Consequences

- Self-healing: any missed event is corrected by the next snapshot.
- Trivial reconnect logic.
  − ~150 KB per snapshot at 800 tabs on localhost — negligible.
  − If ever needed, deltas can be added as an optimization without changing the model.
