# Working agreements for Infocabulator

## Read first

- `docs/roadmap.md` — what's done, what's next, acceptance criteria. **Update it in the same change as the work.**
- `docs/plans/` — detailed iterative plan for each active milestone (how plans work: `docs/plans/README.md`).
- `docs/architecture.md` — module responsibilities and dependency direction.
- `docs/decisions/` — ADRs. New significant decision → new ADR; don't silently contradict an old one.

## Principles

- **Logic lives in Python** (`server/`). The extension (`extension/`) only does what requires
  browser APIs: identity, snapshots, executing commands, thin UI. No build step, plain ES modules.
- Dependency direction: `api/bridge → services/resolution/interchange → storage → domain`.
  `domain/` is pure (no I/O, no framework imports). Only `container.py` wires things together.
- Each repository owns its tables; only `SearchIndex` touches `items_fts`.
- Domain objects are frozen dataclasses; transitions return new objects
  (`Item.offer_title`, `apply_metadata`, `merged_with`, `mark`).
- Pydantic models only at boundaries (wire protocol, archive, HTTP schemas).
- Schema changes: append to `storage/migrations.py`, never edit a released migration.
- Archive or protocol changes: update `docs/interchange-format.md` / `docs/protocol.md` and run `make schema`.

## Commands

- `make test`, `make lint`, `make fmt`, `make check`
- `make serve`, `make token`, `make ext-run`
- Server data dir override for experiments: `INFOCAB_DATA_DIR=/tmp/x make serve`
