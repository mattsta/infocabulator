# 0006 — Agent/instance namespacing to enable future federation

**Status:** Accepted (2026-12-10)

## Context

Future (unscheduled) goal: view and manage sessions across several browsers and
machines on our own network.

## Decision

- Each browser profile = **agent** with a persistent `agent_id`.
- Each server = **instance** with a persistent `instance_id` (meta table).
- Windows and placements are keyed by `(agent_id, uid)`; items and tags are global.
- The archive format carries agents/windows so it can serve as a replication payload.

## Consequences

- Multiple browsers can already share one server with no code change.
- Remote sessions can later be shown as additional agents.
  − Bidirectional sync will need per-field timestamps / conflict policy (future ADR).
