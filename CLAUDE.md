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

- `make test`, `make lint`, `make fmt`, `make check` (includes `tests/test_conformance.py`:
  layering, pure domain, module map in architecture §3, docstrings, no machine-specific
  paths, every make target documented)
- `make serve`, `make token`, `make doctor`, `make ext-run`
- `make e2e`, `make e2e-real`, `make e2e-pages`, `make e2e-firefox`, `make scale`,
  `make coldstart` (see the runbook's release checklist)
- New module → a docstring and a line in architecture §3 (`uv run infocab-module-map`)
- Never write one machine's paths into tracked files (no home dirs, no private projects)
- Every tool runs as a `uv run <entrypoint>` (`[project.scripts]` in `server/pyproject.toml`):
  never run a module or snippet through the interpreter's `-m` / `-c` flags, anywhere — new
  tool → new entry point
- Server data dir override for experiments: `INFOCAB_DATA_DIR=<some temp dir> make serve`
