"""A real Infocabulator server, a simulated browser, and a logged-in dashboard client.

Everything runs in-process: the server is uvicorn in a background thread with its own
throwaway data directory, so checks can look at the live container directly (queues,
stores) instead of sleeping and hoping.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import gzip
import json
import logging
import shutil
import socket
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from platformdirs import user_data_dir
from websockets.sync.client import ClientConnection, connect

from infocabulator.api.app import create_app
from infocabulator.auth import OwnerToken
from infocabulator.config import Settings
from infocabulator.container import Container

log = logging.getLogger("devtools")

# Where `infocab` keeps models for the real install; test servers borrow them read-only.
REAL_MODELS = Path(user_data_dir("infocabulator")) / "models"


def wait_until(check: Callable[[], bool], timeout: float = 30, what: str = "condition") -> None:
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise TimeoutError(f"timed out after {timeout:.0f}s waiting for {what}")
        time.sleep(0.1)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ErrorLog(logging.Handler):
    """Collects ERROR records from the server so a check can fail on them."""

    def __init__(self) -> None:
        super().__init__(logging.ERROR)
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(f"{record.name}: {record.getMessage()}")


@dataclass
class LiveServer:
    settings: Settings
    token: str
    errors: ErrorLog
    _app: Any = field(repr=False)
    loop: asyncio.AbstractEventLoop | None = field(default=None, repr=False)

    def run(self, coroutine, timeout: float = 60):
        """Run a coroutine on the server's own event loop (where its browser connections
        live) and wait for the result."""
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout)

    @property
    def url(self) -> str:
        return self.settings.base_url

    @property
    def container(self) -> Container:
        return self._app.state.container

    def dashboard(self) -> httpx.Client:
        """An httpx client logged in to the dashboard (cookie) and the API (bearer)."""
        client = httpx.Client(
            base_url=self.url,
            headers={"Authorization": f"Bearer {self.token}"},
            follow_redirects=True,
            timeout=120,
        )
        client.get("/ui/login", params={"token": self.token}).raise_for_status()
        return client

    def login_url(self, path: str) -> str:
        return f"{self.url}/ui/login?{httpx.QueryParams(token=self.token, next=path)}"

    def browser(self, *, answer: bool = False, **hello: Any) -> SimBrowser:
        """A simulated browser; ``answer=True`` makes it reply "done" to every command,
        like a real browser that did what it was asked."""
        browser = SimBrowser.connect(self, **hello)
        if answer:
            browser.answer_commands()
        return browser

    def settle(self, captures: int, timeout: float = 180) -> None:
        """Wait until ``captures`` pages are extracted, embedded and stored."""

        def done() -> bool:
            stored = sum(self.container.store.content.stats().values())
            return stored >= captures and self.container.ingest.pending == 0

        wait_until(done, timeout, f"{captures} captured pages to be stored")


@contextlib.contextmanager
def live_server(
    *,
    models: bool = False,
    data_dir: Path | None = None,
    library: Path | None = None,
    lookups: bool = False,
) -> Iterator[LiveServer]:
    """Start a server on a free port. ``models=True`` uses the installed embedding models;
    ``library`` starts from a *copy* of that database (the original is never opened).
    No outbound lookups unless ``lookups=True`` — checks use invented video IDs, which must
    never reach YouTube."""
    with contextlib.ExitStack() as stack:
        if data_dir is None:
            data_dir = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="infocab-")))
        if library is not None:
            shutil.copy2(library, data_dir / "infocab.sqlite3")
        if models:
            if not REAL_MODELS.is_dir():
                raise SystemExit(
                    f"no models at {REAL_MODELS} — see `infocab models` in the runbook"
                )
            (data_dir / "models").symlink_to(REAL_MODELS)
        defaults = Settings(data_dir=data_dir)
        settings = replace(
            defaults,
            port=free_port(),
            embed_profile=defaults.embed_profile if models else "",
            lookups=lookups,
        )
        token = OwnerToken.load_or_create(settings.token_path).token
        errors = ErrorLog()
        logging.getLogger().addHandler(errors)
        stack.callback(logging.getLogger().removeHandler, errors)

        app = create_app(settings=settings)
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=settings.port,
                log_level="warning",
                ws_max_size=64 * 1024 * 1024,
            )
        )
        loop = asyncio.new_event_loop()  # ours, so checks can run coroutines on it
        thread = threading.Thread(
            target=loop.run_until_complete,
            args=(server.serve(),),
            name="infocab-server",
            daemon=True,
        )
        thread.start()
        stack.callback(thread.join, 30)
        stack.callback(setattr, server, "should_exit", True)
        wait_until(lambda: server.started, 60, "server start")
        log.info("server up at %s (data %s)", settings.base_url, data_dir)
        yield LiveServer(settings, token, errors, app, loop)


@dataclass
class SimBrowser:
    """Speaks the extension's wire protocol (docs/protocol.md) without a browser."""

    server: LiveServer
    ws: ClientConnection

    @classmethod
    def connect(cls, server: LiveServer, **hello: Any) -> SimBrowser:
        ws = connect(
            f"ws://127.0.0.1:{server.settings.port}/ws?token={server.token}", max_size=None
        )
        ws.send(
            json.dumps(
                {
                    "type": "hello",
                    "protocol": 1,
                    "agent_id": "devtools-sim",
                    "browser": "Firefox (simulated)",
                    **hello,
                }
            )
        )
        ws.recv(timeout=10)
        return cls(server, ws)

    def answer_commands(self) -> None:
        """Reply ok to every command, from a background thread (until close)."""

        def loop() -> None:
            while True:
                try:
                    message = json.loads(self.ws.recv())
                except Exception:  # closed
                    return
                if message.get("type") == "command":
                    self.send(
                        {"type": "command_result", "command_id": message["command_id"], "ok": True}
                    )

        threading.Thread(target=loop, name="sim-browser-answers", daemon=True).start()

    def send(self, message: dict[str, Any]) -> None:
        self.ws.send(json.dumps(message))

    def snapshot(self, tabs: list[dict[str, Any]], window_uid: str = "w1") -> None:
        tabs = [{"tab_uid": f"t{i}", "index": i, "title": "", **t} for i, t in enumerate(tabs)]
        self.send(
            {
                "type": "snapshot",
                "windows": [{"window_uid": window_uid, "focused": True, "tabs": tabs}],
            }
        )

    def capture(self, url: str, html: str) -> None:
        """What capture.js sends after a page loads."""
        payload = base64.b64encode(gzip.compress(html.encode())).decode()
        self.send({"type": "page_capture", "url": url, "html_gz": payload, "reason": "load"})

    def close(self) -> None:
        self.ws.close()

    def __enter__(self) -> SimBrowser:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
