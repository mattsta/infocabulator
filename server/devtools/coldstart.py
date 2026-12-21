"""Fresh-install check: clone this repository into an empty folder and follow the README.

    uv run python -m devtools.coldstart [--tests] [--models]     # or: make coldstart

Proves a new machine needs nothing from this one: a clean clone (committed files only),
``uv sync``, the server started with an empty data directory on a free port, the dashboard
reachable with the printed token, ``infocab doctor`` and the health API answering, the
extension's unit tests. ``--tests`` also runs the server tests inside the clone;
``--models`` also downloads the embedding model (~330 MB) and checks it runs.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

from .harness import free_port

REPO = Path(__file__).resolve().parents[2]


def run(step: str, cmd: list[str], cwd: Path, env: dict[str, str], ok=(0,)) -> str:
    print(f"== {step}: {' '.join(cmd)}", flush=True)
    started = time.monotonic()
    done = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=1800)
    output = (done.stdout + done.stderr).strip()
    if done.returncode not in ok:
        print(output[-3000:])
        raise SystemExit(f"FAILED: {step} (exit {done.returncode})")
    print(f"   ok ({time.monotonic() - started:.0f}s)")
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--tests", action="store_true", help="also run the server tests")
    parser.add_argument("--models", action="store_true", help="also download the model")
    args = parser.parse_args(argv)
    dirty = subprocess.run(
        ["git", "status", "--porcelain"], cwd=REPO, capture_output=True, text=True
    ).stdout.strip()
    if dirty:
        print("note: uncommitted changes are NOT in the clone (it has committed files only)")
    for tool in ("git", "uv"):
        if shutil.which(tool) is None:
            raise SystemExit(f"{tool} is required (see README → Install)")
    with tempfile.TemporaryDirectory(prefix="infocab-coldstart-") as tmp:
        root = Path(tmp) / "infocabulator"
        data = Path(tmp) / "data"
        port = free_port()
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("INFOCAB_", "VIRTUAL_ENV", "UV_PROJECT"))
        }
        env |= {"INFOCAB_DATA_DIR": str(data), "INFOCAB_PORT": str(port)}
        run("clone", ["git", "clone", "--quiet", str(REPO), str(root)], Path(tmp), env)
        server = root / "server"
        run("make setup", ["uv", "sync", "--quiet"], server, env)
        infocab = ["uv", "run", "--quiet", "infocab"]
        if args.models:
            run("models install", [*infocab, "models", "install"], server, env)
            run("models check", [*infocab, "models", "check"], server, env)
        print(run("doctor (server stopped)", [*infocab, "doctor"], server, env, ok=(0, 1)))
        print(f"== serve on port {port} with an empty data directory", flush=True)
        log = (Path(tmp) / "serve.log").open("w")
        proc = subprocess.Popen(
            [*infocab, "serve"], cwd=server, env=env, stdout=log, stderr=subprocess.STDOUT
        )
        try:
            base = f"http://127.0.0.1:{port}"
            deadline = time.monotonic() + 120
            while True:
                try:
                    if httpx.get(f"{base}/api/health", timeout=2).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if proc.poll() is not None or time.monotonic() > deadline:
                    log.flush()
                    print((Path(tmp) / "serve.log").read_text()[-3000:])
                    raise SystemExit("FAILED: the server didn't start")
                time.sleep(0.5)
            print("   ok: /api/health")
            token = (data / "token").read_text().strip()
            with httpx.Client(base_url=base, follow_redirects=True, timeout=30) as client:
                client.get("/ui/login", params={"token": token}).raise_for_status()
                for page in ("/ui", "/ui/discover", "/ui/content", "/ui/system"):
                    r = client.get(page)
                    if r.status_code != 200 or "Infocabulator" not in r.text:
                        raise SystemExit(f"FAILED: {page} → {r.status_code}")
                print("   ok: dashboard pages with the token")
            print(run("doctor (server running)", [*infocab, "doctor"], server, env, ok=(0, 1)))
        finally:
            proc.terminate()
            proc.wait(timeout=30)
            log.close()
        if shutil.which("node"):
            run("extension tests", ["make", "ext-test"], root, env)  # the Makefile's definition
        else:
            print("== extension tests: skipped (no node)")
        if args.tests:
            run("server tests", ["uv", "run", "--quiet", "pytest", "-q"], server, env)
    print("cold start OK: a fresh clone installs and runs with nothing from this machine")
    return 0


if __name__ == "__main__":
    sys.exit(main())
