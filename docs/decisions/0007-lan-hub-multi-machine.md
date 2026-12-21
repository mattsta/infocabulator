# 0007 — Multi-machine via one LAN hub server (hub-and-spoke)

**Status:** Accepted (2026-12-10, implemented in M4). First deployments run each install as
its own island; the network is deferred, not dropped — see [ADR-0016](0016-self-managing-islands.md).

## Context

The user wants browsers on several machines in the home network to report to one
place: unified search/audit, machine provenance, pulling tabs from one machine to
another, and managing remote browsers. The data model is already multi-agent
(ADR-0006): any number of extensions can connect to one server today.

Options:

1. **Hub-and-spoke** — one server on the LAN; every extension connects to it.
2. **Peer federation** — a server per machine, syncing with each other.

## Decision

Start with **hub-and-spoke**. One machine runs the server; extensions elsewhere set
its LAN URL in their options. Peer federation stays unscheduled.

Required safeguards before binding beyond localhost:

- Per-device tokens issued by `infocab pair`, individually revocable; the local
  owner token is never accepted from non-loopback addresses.
- TLS available (local CA such as mkcert, or a Tailscale tailnet) so tokens and
  browsing data aren't sent in clear text; plain HTTP on the LAN requires an
  explicit opt-in.
- The extension requests host permission for the hub at runtime rather than
  shipping with broad host permissions.

Provenance: `hello` carries `machine_label` and `platform`; the server records
remote address and first/last seen per agent, and item sightings per agent.

## Implementation notes (M4)

- Owner vs device decided per request from the peer address (`auth.Authenticator`);
  uvicorn honours `X-Forwarded-For` only from loopback, so remote peers can't pose as local.
- Device tokens: 32 random bytes, stored as SHA-256, `last_used_at` touched at most once a minute.
- Offline delivery: an outbox table of serialized commands per browser, flushed after the
  browser's first snapshot on reconnect; expired by the housekeeper.

## Consequences

- Almost no domain/storage change: remote machines are just more agents.
- Summon / send / remote control reuse the existing command channel.
  − The hub machine must be on for other machines to sync and search; each
  extension retries and resends a full snapshot when the hub returns.
  − If the hub is lost, so is the data → regular `infocab export` backups (M4 could
  add scheduled exports).
