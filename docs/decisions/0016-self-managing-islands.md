# 0016 — Self-managing islands: each install backs itself up, undoes, and reports its health

**Status:** Accepted (2026-12-21)

## Context

Before daily use on several machines (M9), the question was what each install needs so it
can run unattended. ADR-0007 describes one hub serving many machines; it is built, but not
yet proven on a real network. The user chose to start with every install as **its own
island** — one server per machine, for that machine's Firefox — and to defer the network
(and extension signing) until after real use.

## Decision

1. **Islands first.** Each machine runs its own server bound to `127.0.0.1`. ADR-0007 stays
   valid but is not part of the first deployments (M9 backlog).
2. **Never lose data.** The server backs up its own database (SQLite online backup, gzip,
   atomic rename, rotation) nightly and before anything destructive: history expiry, a
   schema migration, a restore. Restore refuses while the server runs.
3. **Undo by inverse primitives.** Every action that closes, stashes, tags or decides
   records what it did (`action_log`); undo applies the inverse through the existing
   primitives (ADR-0009) — a new `reopen` command for closed tabs — and only for effects the
   browser confirmed. No snapshot-and-rollback of the database.
4. **One list of health checks** serves `infocab doctor`, `/api/doctor` and the System page;
   each check carries its fix.
5. **Run as a per-user service** (launchd / systemd user unit) writing only its own unit file.
6. **Answer only to local names** (Host check) — localhost is reachable from any web page
   through DNS rebinding otherwise.
7. **Prove it from a fresh clone.** `make coldstart` installs a clean clone into an empty
   folder and runs it; nothing may depend on the development machine.

## Consequences

- A bad upgrade, a wrong bulk action or a corrupted file costs minutes, not the library.
- Undo is exact for what it covers and says so when it can't (browser gone, past 24 h).
- Backups live next to the data: they protect against mistakes and bad upgrades, not disk
  loss — copying `<data dir>/backups/` elsewhere is the user's choice.
- Multi-machine use waits for a deliberate step (the M9 backlog), with these guarantees
  already in place on every island.
