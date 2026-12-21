"""``infocab`` command line: serve, token, doctor, service, backup/restore, models, pair,
export/import, schema (``infocab --help``)."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from .config import Settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="infocab", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the local server")
    serve.add_argument("--log-level", default="info")
    serve.add_argument("--log-file", type=Path, help="also log to this file (rotated at 5 MB × 5)")

    service = sub.add_parser(
        "service", help="run at login, restart on crash: install | uninstall | status"
    )
    service.add_argument("action", choices=["install", "uninstall", "status"])
    service.add_argument(
        "--dry-run", action="store_true", help="install: show the file, change nothing"
    )

    sub.add_parser("token", help="print the auth token and a dashboard login link")

    export = sub.add_parser("export", help="write an archive (JSON) of everything")
    export.add_argument("path", type=Path, help="output file, or - for stdout")

    imp = sub.add_parser("import", help="load an archive")
    imp.add_argument("path", type=Path)
    imp.add_argument("--mode", choices=["merge", "replace"], default="merge")

    pair = sub.add_parser("pair", help="pair another machine's browser; prints its token once")
    pair.add_argument("name", help="device name")

    sub.add_parser("devices", help="list paired devices")

    revoke = sub.add_parser("revoke", help="revoke a paired device's token")
    revoke.add_argument("name")

    models = sub.add_parser("models", help="local embedding models: install | check | verify")
    models.add_argument("action", choices=["install", "check", "verify"])
    models.add_argument(
        "names", nargs="*", help="install: profile names (default: the configured profile)"
    )
    models.add_argument(
        "--from", dest="source", type=Path, help="install: link from this folder, no download"
    )
    models.add_argument(
        "--dry-run", action="store_true", help="install: only check the source exists"
    )

    sub.add_parser(
        "doctor", help="check this install: server, database, backups, model, captures …"
    )
    sub.add_parser("backup", help="back up the database now (also nightly, automatically)")
    sub.add_parser("backups", help="list backups")
    restore = sub.add_parser("restore", help="replace the database with a backup (server stopped)")
    restore.add_argument("path", type=Path, help="a file from `infocab backups`")
    restore.add_argument("--yes", action="store_true", help="don't ask for confirmation")

    schema = sub.add_parser("schema", help="print the archive JSON Schema")
    schema.add_argument("--out", type=Path, help="write to a file instead of stdout")

    args = parser.parse_args(argv)
    settings = Settings.from_env()
    handler = {
        "serve": _serve,
        "token": _token,
        "export": _export,
        "import": _import,
        "pair": _pair,
        "devices": _devices,
        "revoke": _revoke,
        "schema": _schema,
        "models": _models,
        "backup": _backup,
        "doctor": _doctor,
        "service": _service,
        "backups": _backups,
        "restore": _restore,
    }[args.command]
    return handler(settings, args)


def configure_logging(level: str, log_file: Path | None = None) -> None:
    """Our own INFO lines; HTTP clients' per-request lines only at debug level (the model
    client makes one request per embedding batch — thousands during a catch-up).
    ``log_file`` adds a rotating file (5 MB × 5) — what the service uses (M9.3)."""
    from logging.handlers import RotatingFileHandler

    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(log_file, maxBytes=5_000_000, backupCount=5))
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )
    quiet = logging.DEBUG if level.lower() == "debug" else logging.WARNING
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(quiet)


def _serve(settings: Settings, args: argparse.Namespace) -> int:
    import uvicorn

    from .api.app import create_app

    configure_logging(args.log_level, args.log_file)
    print(f"data: {settings.data_dir}\ndashboard login: run `infocab token`", file=sys.stderr)
    if settings.is_lan_exposed:
        print(
            f"NOTE: listening on {settings.host} — reachable from other machines. Only paired "
            "devices (`infocab pair NAME`) can connect from the network.",
            file=sys.stderr,
        )
        if not settings.tls:
            print(
                "WARNING: no TLS — tokens and browsing data travel unencrypted on the network. "
                "Set INFOCAB_TLS_CERT/INFOCAB_TLS_KEY or use a private network (e.g. Tailscale).",
                file=sys.stderr,
            )
    uvicorn.run(
        create_app(settings=settings),
        log_config=None,  # uvicorn logs through ours (and so into --log-file)
        host=settings.host,
        port=settings.port,
        log_level=args.log_level,
        ws_max_size=64 * 1024 * 1024,  # large sessions produce large snapshots
        ssl_certfile=str(settings.tls_cert) if settings.tls else None,
        ssl_keyfile=str(settings.tls_key) if settings.tls else None,
    )
    return 0


def _token(settings: Settings, args: argparse.Namespace) -> int:
    from .auth import OwnerToken

    token = OwnerToken.load_or_create(settings.token_path).token
    print(f"token:  {token}")
    print(f"login:  {settings.base_url}/ui/login?token={token}")
    return 0


def _export(settings: Settings, args: argparse.Namespace) -> int:
    from .interchange.exporter import build_archive
    from .storage import Store

    store = Store.open(settings.db_path)
    try:
        payload = build_archive(store).model_dump_json(indent=2, exclude_none=False)
    finally:
        store.close()
    if str(args.path) == "-":
        sys.stdout.write(payload + "\n")
    else:
        args.path.write_text(payload + "\n")
        print(f"wrote {args.path}", file=sys.stderr)
    return 0


def _import(settings: Settings, args: argparse.Namespace) -> int:
    from .interchange.archive import Archive
    from .interchange.importer import ImportMode, import_archive
    from .storage import Store

    archive = Archive.model_validate_json(args.path.read_text())
    store = Store.open(settings.db_path)
    try:
        report = import_archive(store, archive, ImportMode(args.mode))
    finally:
        store.close()
    print(
        f"items: {report.items_created} new, {report.items_merged} merged · tags: {report.tags} · "
        f"windows: {report.windows} · tabs: {report.tabs}"
    )
    return 0


def _authenticator(settings: Settings):
    from .auth import Authenticator, OwnerToken
    from .storage import Store

    store = Store.open(settings.db_path)
    return store, Authenticator(OwnerToken.load_or_create(settings.token_path), store.devices)


def _pair(settings: Settings, args: argparse.Namespace) -> int:
    import sqlite3

    store, auth = _authenticator(settings)
    try:
        token = auth.pair(args.name)
    except (ValueError, sqlite3.IntegrityError) as exc:
        print(f"cannot pair {args.name!r}: {exc}", file=sys.stderr)
        return 1
    finally:
        store.close()
    print(f"paired {args.name!r}. Token (shown once):\n\n  {token}\n")
    print("On that machine: extension options → Server URL = this hub's address as seen from")
    print(f"there (port {settings.port}), Token = the value above, Machine name = {args.name!r}.")
    return 0


def _devices(settings: Settings, args: argparse.Namespace) -> int:
    store, _ = _authenticator(settings)
    try:
        devices = store.devices.all()
    finally:
        store.close()
    if not devices:
        print("no paired devices")
    for d in devices:
        state = f"revoked {d.revoked_at:%Y-%m-%d}" if d.revoked_at else "active"
        used = f"{d.last_used_at:%Y-%m-%d %H:%M}" if d.last_used_at else "never"
        print(f"{d.name:<24} {state:<20} paired {d.created_at:%Y-%m-%d}  last used {used}")
    return 0


def _revoke(settings: Settings, args: argparse.Namespace) -> int:
    store, auth = _authenticator(settings)
    try:
        revoked = auth.revoke(args.name)
    finally:
        store.close()
    print(f"revoked {args.name!r}" if revoked else f"{args.name!r} is not an active device")
    return 0 if revoked else 1


def _models(settings: Settings, args: argparse.Namespace) -> int:
    from .embedding.profiles import PROFILES
    from .embedding.runtime import EmbeddingUnavailable, LlamaServer
    from .services.embedding import LlamaEmbedder, verify
    from .storage import Store

    if args.action == "install":
        from .embedding.install import InstallError, install

        names = args.names or [settings.embed_profile or "embeddinggemma-300m"]
        unknown = [n for n in names if n not in PROFILES]
        if unknown:
            print(f"unknown profile(s): {', '.join(unknown)}; known: {', '.join(PROFILES)}")
            return 2
        try:
            for name in names:
                install(PROFILES[name], settings.models_dir, args.source, dry_run=args.dry_run)
        except InstallError as exc:
            print(f"✗ {exc}")
            return 1
        return 0
    if args.action == "check":
        ok = True
        for profile in PROFILES.values():
            server = LlamaServer(profile, settings.models_dir, settings.data_dir / "logs")
            mark = "default" if profile.name == settings.embed_profile else ""
            if not server.available:
                print(
                    f"✗ {profile.name:<22} model or llama-server missing "
                    f"({profile.gguf(settings.models_dir)}) — "
                    f"`infocab models install {profile.name}`"
                )
                ok = ok and profile.name != settings.embed_profile
                continue
            try:
                embedder = LlamaEmbedder(server)
                near, far = embedder.query("packing items into bins"), embedder.query("pasta")
                (doc,) = embedder.document("check", "Bin packing", "First fit decreasing", "")
                gap = float(near @ doc.vector) - float(far @ doc.vector)
                print(
                    f"✓ {profile.name:<22} {mark:<8} dims {len(doc.vector)}, meaning gap {gap:+.2f}"
                )
            except EmbeddingUnavailable as exc:
                print(f"✗ {profile.name:<22} {exc}")
                ok = False
            finally:
                server.stop()
        return 0 if ok else 1
    profile = PROFILES[settings.embed_profile]
    server = LlamaServer(profile, settings.models_dir, settings.data_dir / "logs")
    store = Store.open(settings.db_path)
    try:
        report = verify(store, LlamaEmbedder(server))
    finally:
        server.stop()
        store.close()
    for key, value in report.items():
        print(f"{key:>20}: {value}")
    clean = not (
        report["invalid_vectors"] or report["pooled_mismatches"] or report["replay_mismatches"]
    )
    return 0 if clean else 1


def _service(settings: Settings, args: argparse.Namespace) -> int:
    from . import service

    home = Path.home()
    if args.action == "install" and args.dry_run:
        described = service.describe(settings, home)
        print(f"would write {described.path}:\n")
        print(described.content.decode())
        print("then run: " + "; ".join(" ".join(c) for c in described.start))
        return 0
    if args.action == "install":
        if _server_running(settings):
            print(
                "note: a server is already running here (e.g. `make serve`) — stop it, "
                "or the service will fail to bind the port and keep retrying"
            )
        for line in service.install(settings, home):
            print(line)
        return 0
    if args.action == "uninstall":
        for line in service.uninstall(settings, home):
            print(line)
        return 0
    installed, line = service.status(settings, home)
    print(line)
    return 0 if installed else 1


def _doctor(settings: Settings, args: argparse.Namespace) -> int:
    """Ask the running server (it knows connected browsers); else check offline."""
    import httpx

    from .auth import OwnerToken
    from .services.health import MARK

    checks: list[dict]
    if _server_running(settings):
        token = OwnerToken.load_or_create(settings.token_path).token
        reply = httpx.get(
            f"{settings.base_url}/api/doctor",
            timeout=30,
            verify=False,
            headers={"Authorization": f"Bearer {token}"},
        )
        reply.raise_for_status()
        checks = [
            {
                "name": "Server",
                "status": "ok",
                "detail": f"running at {settings.base_url}",
                "fix": "",
            },
            *reply.json()["checks"],
        ]
    else:
        from .container import Container
        from .services.health import Health

        container = Container.build(settings)
        health = Health(
            container.store,
            settings.data_dir,
            container.backups,
            embedder=container.embedder,
            history_days=settings.history_days,
        )
        checks = [
            {
                "name": "Server",
                "status": "fail",
                "detail": "not running",
                "fix": "infocab service install (or make serve)",
            }
        ]
        checks += [
            {"name": c.name, "status": c.status, "detail": c.detail, "fix": c.fix}
            for c in health.checks()
        ]
    from . import service

    installed, line = service.status(settings, Path.home())
    checks.append(
        {
            "name": "Service",
            "status": "ok" if installed else "warn",
            "detail": line if installed else "not installed (runs only while `make serve` is open)",
            "fix": "" if installed else "infocab service install",
        }
    )
    width = max(len(c["name"]) for c in checks)
    for c in checks:
        print(f"{MARK[c['status']]} {c['name']:<{width}}  {c['detail']}")
        if c["fix"] and c["status"] != "ok":
            print(f"  {'':<{width}}  → {c['fix']}")
    return 1 if any(c["status"] == "fail" for c in checks) else 0


def _backup(settings: Settings, args: argparse.Namespace) -> int:
    from .domain.time import utcnow
    from .storage.backups import BackupStore

    if not settings.db_path.exists():
        print("no database yet")
        return 1
    store = BackupStore(settings.backup_dir)
    backup = store.snapshot_file(settings.db_path, "manual", utcnow())
    store.rotate(utcnow())
    print(f"{backup.path}  ({backup.size / 1e6:.1f} MB)")
    return 0


def _backups(settings: Settings, args: argparse.Namespace) -> int:
    from .storage.backups import BackupStore

    found = BackupStore(settings.backup_dir).all()
    for b in found:
        print(f"{b.taken_at:%Y-%m-%d %H:%M} UTC  {b.reason:<28} {b.size / 1e6:6.1f} MB  {b.path}")
    if not found:
        print(f"no backups in {settings.backup_dir}")
    return 0


def _server_running(settings: Settings) -> bool:
    import httpx

    try:
        return httpx.get(f"{settings.base_url}/api/health", timeout=1, verify=False).is_success
    except httpx.HTTPError:
        return False


def _restore(settings: Settings, args: argparse.Namespace) -> int:
    from .domain.time import utcnow
    from .storage.backups import BackupStore

    if _server_running(settings):
        print("the server is running — stop it first (infocab service stop, or Ctrl-C)")
        return 1
    if not args.path.exists():
        print(f"no such backup: {args.path}")
        return 1
    if not args.yes:
        answer = input(f"Replace {settings.db_path} with {args.path.name}? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            return 1
    safety = BackupStore(settings.backup_dir).restore(args.path, settings.db_path, utcnow())
    print(f"restored {args.path.name}")
    if safety:
        print(f"the previous database is kept as {safety.path}")
    return 0


def _schema(settings: Settings, args: argparse.Namespace) -> int:
    from .interchange.archive import Archive

    text = json.dumps(Archive.model_json_schema(), indent=2) + "\n"
    if args.out:
        args.out.write_text(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
