"""Headless Chrome over the DevTools protocol: load real pages, take screenshots.

Chrome, not Firefox: launching the system Firefox for automation triggers its updater's
password prompt. Real-Firefox behaviour stays on the manual checklist (docs/runbook.md).
"""

from __future__ import annotations

import base64
import contextlib
import json
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
from websockets.sync.client import ClientConnection, connect

from .harness import free_port, wait_until

CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "google-chrome",
    "chromium",
    "chromium-browser",
    "google-chrome-stable",
)


def find_chrome() -> str:
    """``INFOCAB_CHROME`` if set, else the usual macOS and Linux locations."""
    import os

    for candidate in filter(None, (os.environ.get("INFOCAB_CHROME"), *CANDIDATES)):
        if Path(candidate).exists() or shutil.which(candidate):
            return candidate
    raise SystemExit(
        "Chrome/Chromium not found; real-page checks need it (or set INFOCAB_CHROME=/path)"
    )


def _image(format: str) -> dict:
    """Screenshot options: png, or webp/jpeg at a quality that keeps text crisp."""
    return {"format": format} if format == "png" else {"format": format, "quality": 88}


class Chrome:
    def __init__(self, ws: ClientConnection) -> None:
        self._ws = ws
        self._id = 0

    def call(self, method: str, **params: Any) -> dict[str, Any]:
        self._id += 1
        self._ws.send(json.dumps({"id": self._id, "method": method, "params": params}))
        while True:
            message = json.loads(self._ws.recv(timeout=60))
            if message.get("id") == self._id:
                if "error" in message:
                    raise RuntimeError(f"{method}: {message['error']}")
                return message.get("result", {})

    def open(self, url: str, settle: float = 2.0) -> None:
        self.call("Page.enable")
        self.call("Page.navigate", url=url)
        wait_until(lambda: self.evaluate("document.readyState") == "complete", 30, url)
        time.sleep(settle)  # late scripts (lazy content, SPA renders)

    def evaluate(self, expression: str) -> Any:
        result = self.call("Runtime.evaluate", expression=expression, returnByValue=True)
        return result.get("result", {}).get("value")

    def html(self, url: str) -> str:
        self.open(url)
        return self.evaluate("document.documentElement.outerHTML")

    def mouse(
        self, kind: str, x: float, y: float, *, shift: bool = False, buttons: int = 1
    ) -> None:
        """A real mouse event (pressed/moved/released) at page coordinates."""
        self.call(
            "Input.dispatchMouseEvent",
            type=kind,
            x=x,
            y=y,
            button="left",
            buttons=buttons if kind != "mouseReleased" else 0,
            clickCount=1,
            modifiers=8 if shift else 0,
            pointerType="mouse",
        )

    def key(
        self, key: str, *, code: str = "", text: str = "", modifiers: int = 0, key_code: int = 0
    ) -> None:
        """A real key press (modifiers: 1 Alt, 2 Ctrl, 4 Meta, 8 Shift)."""
        for kind in ("keyDown", "keyUp"):
            self.call(
                "Input.dispatchKeyEvent",
                type=kind,
                key=key,
                code=code or key,
                text=text if kind == "keyDown" else "",
                modifiers=modifiers,
                windowsVirtualKeyCode=key_code,
            )

    def type_text(self, text: str) -> None:
        self.call("Input.insertText", text=text)

    def click_at(self, x: float, y: float) -> None:
        self.mouse("mouseMoved", x, y, buttons=0)
        self.mouse("mousePressed", x, y)
        self.mouse("mouseReleased", x, y)

    def drag(self, path: list[tuple[float, float]], *, shift: bool = False) -> None:
        (x0, y0), *rest = path
        self.mouse("mouseMoved", x0, y0, buttons=0)
        self.mouse("mousePressed", x0, y0, shift=shift)
        for x, y in rest:
            self.mouse("mouseMoved", x, y, shift=shift)
        self.mouse("mouseReleased", *rest[-1], shift=shift)

    def screenshot_full(self, url: str, path: Path, width: int = 1400, limit: int = 7000) -> Path:
        """The whole page, top to bottom (up to ``limit`` px tall)."""
        self.call(
            "Emulation.setDeviceMetricsOverride",
            width=width,
            height=900,
            deviceScaleFactor=1,
            mobile=False,
        )
        self.open(url, settle=1.0)
        height = min(limit, int(self.evaluate("document.documentElement.scrollHeight") or 900))
        self.call(
            "Emulation.setDeviceMetricsOverride",
            width=width,
            height=height,
            deviceScaleFactor=1,
            mobile=False,
        )
        time.sleep(0.3)
        return self.capture(path)

    def capture(self, path: Path, format: str = "png") -> Path:
        """Screenshot of the current page as it is now (no navigation)."""
        data = self.call("Page.captureScreenshot", **_image(format))["data"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(data))
        return path

    def screenshot(
        self,
        url: str,
        path: Path,
        width: int = 1300,
        height: int = 1400,
        format: str = "png",
        scale: float = 1,
    ) -> Path:
        """``width`` × ``height`` CSS pixels; ``scale`` 2 = a Retina-sharp image."""
        self.call(
            "Emulation.setDeviceMetricsOverride",
            width=width,
            height=height,
            deviceScaleFactor=scale,
            mobile=False,
        )
        self.open(url, settle=1.0)
        data = self.call("Page.captureScreenshot", **_image(format))["data"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(data))
        return path


@contextlib.contextmanager
def headless_chrome() -> Iterator[Chrome]:
    port = free_port()
    with tempfile.TemporaryDirectory(prefix="infocab-chrome-") as profile:
        process = subprocess.Popen(
            [
                find_chrome(),
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                f"--remote-debugging-port={port}",
                f"--user-data-dir={profile}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            targets: list[dict[str, Any]] = []

            def ready() -> bool:
                nonlocal targets
                with contextlib.suppress(httpx.HTTPError):
                    targets = httpx.get(f"http://127.0.0.1:{port}/json").json()
                return any(t.get("type") == "page" for t in targets)

            wait_until(ready, 30, "Chrome debugging port")
            page = next(t for t in targets if t["type"] == "page")
            with connect(page["webSocketDebuggerUrl"], max_size=None) as ws:
                yield Chrome(ws)
        finally:
            process.terminate()
            process.wait(10)
