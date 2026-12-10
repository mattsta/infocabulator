"""``infocab`` command line: serve, token, export, import, schema."""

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

    sub.add_parser("token", help="print the auth token and a dashboard login link")

    export = sub.add_parser("export", help="write an archive (JSON) of everything")
    export.add_argument("path", type=Path, help="output file, or - for stdout")

    imp = sub.add_parser("import", help="load an archive")
    imp.add_argument("path", type=Path)
    imp.add_argument("--mode", choices=["merge", "replace"], default="merge")

    schema = sub.add_parser("schema", help="print the archive JSON Schema")
    schema.add_argument("--out", type=Path, help="write to a file instead of stdout")

    args = parser.parse_args(argv)
    settings = Settings.from_env()
    handler = {
        "serve": _serve,
        "token": _token,
        "export": _export,
        "import": _import,
        "schema": _schema,
    }[args.command]
    return handler(settings, args)


def _serve(settings: Settings, args: argparse.Namespace) -> int:
    import uvicorn

    from .api.app import create_app

    logging.basicConfig(level=args.log_level.upper(), format="%(levelname)s %(name)s: %(message)s")
    print(f"data: {settings.data_dir}\ndashboard login: run `infocab token`", file=sys.stderr)
    uvicorn.run(
        create_app(settings=settings),
        host=settings.host,
        port=settings.port,
        log_level=args.log_level,
        ws_max_size=64 * 1024 * 1024,  # large sessions produce large snapshots
    )
    return 0


def _token(settings: Settings, args: argparse.Namespace) -> int:
    from .auth import TokenAuth

    token = TokenAuth.load_or_create(settings.token_path).token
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
