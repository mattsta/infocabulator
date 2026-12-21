"""Real headless Firefox with the extension installed, driven over Marionette.

Marionette is Firefox's built-in automation protocol (length-prefixed JSON over TCP), so
nothing extra is installed. Firefox runs in its own process group with a throwaway
profile and updates disabled (``app.update.disabledForTesting``, as Mozilla's own test
harnesses do), and only that process group is ever stopped.
"""

from __future__ import annotations

import base64
import contextlib
import gzip
import json
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .harness import free_port, wait_until

FIREFOX_CANDIDATES = (
    "/Applications/Firefox.app/Contents/MacOS/firefox",  # macOS
    "/usr/lib/firefox/firefox",  # Linux packages
    "/usr/lib64/firefox/firefox",
    "/opt/firefox/firefox",  # Mozilla's tarball
    "firefox",
)


def find_firefox() -> Path | None:
    """``INFOCAB_FIREFOX`` if set, else the usual macOS and Linux locations. (On Linux a
    snap/flatpak Firefox can't be driven with a throwaway profile: use Mozilla's tarball.)"""
    for candidate in filter(None, (os.environ.get("INFOCAB_FIREFOX"), *FIREFOX_CANDIDATES)):
        path = Path(candidate) if "/" in candidate else Path(shutil.which(candidate) or "")
        if str(path) not in ("", ".") and path.exists():
            return path
    return None


EXTENSION_DIR = Path(__file__).resolve().parents[2] / "extension"
EXTENSION_ID = "infocabulator@local"

PREFS = {
    "app.update.disabledForTesting": True,  # never touch the updater (password prompt)
    "app.update.auto": False,
    "browser.shell.checkDefaultBrowser": False,
    "browser.startup.homepage_override.mstone": "ignore",
    "browser.aboutwelcome.enabled": False,
    "datareporting.policy.dataSubmissionEnabled": False,
    "toolkit.telemetry.reportingpolicy.firstRun": False,
    "browser.tabs.groups.enabled": True,
    "extensions.webextensions.restrictedDomains": "",
    # gzip only, so recorded bodies decode with the standard library (no brotli/zstd)
    "network.http.accept-encoding.secure": "gzip, deflate",
}


RECORD_RESPONSES = """
const pattern = new RegExp(arguments[0]);
const store = (window.__infocabRecorded = window.__infocabRecorded || []);
const Ci = Components.interfaces, Cc = Components.classes;
Services.obs.addObserver({
  observe(subject) {
    const channel = subject.QueryInterface(Ci.nsIHttpChannel);
    if (!pattern.test(channel.URI.spec)) return;
    const chunks = [];
    const tee = {
      original: null,
      onStartRequest(r) { this.original.onStartRequest(r); },
      onDataAvailable(r, stream, offset, count) {
        const input = Cc["@mozilla.org/binaryinputstream;1"]
          .createInstance(Ci.nsIBinaryInputStream);
        input.setInputStream(stream);
        const data = input.readBytes(count);
        chunks.push(data);
        const copy = Cc["@mozilla.org/storagestream;1"].createInstance(Ci.nsIStorageStream);
        copy.init(8192, count);
        const out = Cc["@mozilla.org/binaryoutputstream;1"]
          .createInstance(Ci.nsIBinaryOutputStream);
        out.setOutputStream(copy.getOutputStream(0));
        out.writeBytes(data, count);
        out.close();
        this.original.onDataAvailable(r, copy.newInputStream(0), offset, count);
      },
      onStopRequest(r, status) {
        this.original.onStopRequest(r, status);
        let encoding = "";
        try { encoding = channel.getResponseHeader("Content-Encoding"); } catch {}
        store.push({url: channel.URI.spec, encoding, body: chunks.join("")});
      },
      QueryInterface: ChromeUtils.generateQI(["nsIStreamListener", "nsIRequestObserver"]),
    };
    tee.original = subject.QueryInterface(Ci.nsITraceableChannel).setNewListener(tee);
  },
}, "http-on-examine-response");
"""


def _decode(encoding: str, body: str) -> str:
    raw = body.encode("latin-1")  # chrome JS hands bytes over as a binary string
    if encoding.strip().lower() in ("gzip", "x-gzip") and raw:
        raw = gzip.decompress(raw)
    elif encoding.strip().lower() == "deflate" and raw:
        raw = zlib.decompress(raw)
    return raw.decode("utf-8", "replace")


class MarionetteError(RuntimeError):
    pass


class Marionette:
    """Minimal client: send ``[0, id, command, params]``, read ``[1, id, error, result]``."""

    def __init__(self, port: int) -> None:
        self._sock = socket.create_connection(("127.0.0.1", port), timeout=120)
        self._buffer = b""
        self._id = 0
        self._read()  # handshake: {"applicationType": "gecko", "marionetteProtocol": 3}

    def _read(self) -> Any:
        while b":" not in self._buffer:
            self._buffer += self._recv()
        length, _, rest = self._buffer.partition(b":")
        size = int(length)
        while len(rest) < size:
            rest += self._recv()
        self._buffer = rest[size:]
        return json.loads(rest[:size])

    def _recv(self) -> bytes:
        chunk = self._sock.recv(65536)
        if not chunk:
            raise MarionetteError("Firefox closed the connection")
        return chunk

    def call(self, command: str, **params: Any) -> Any:
        self._id += 1
        body = json.dumps([0, self._id, command, params]).encode()
        self._sock.sendall(str(len(body)).encode() + b":" + body)
        while True:
            _, msg_id, error, result = self._read()
            if msg_id == self._id:
                if error:
                    raise MarionetteError(f"{command}: {error.get('message', error)}")
                return result.get("value", result) if isinstance(result, dict) else result

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self._sock.close()


class Firefox:
    """What the checks need: chrome-privileged JS for tabs, content JS for pages."""

    def __init__(self, marionette: Marionette) -> None:
        self.m = marionette
        self._context = "content"

    def context(self, value: str) -> None:
        if value != self._context:
            self.m.call("Marionette:SetContext", value=value)
            self._context = value

    def chrome(self, script: str, *args: Any) -> Any:
        """Run privileged JS in the browser window (``gBrowser`` is available)."""
        self.context("chrome")
        return self.m.call("WebDriver:ExecuteScript", script=script, args=list(args))

    def content(self, script: str, *args: Any) -> Any:
        self.context("content")
        return self.m.call("WebDriver:ExecuteScript", script=script, args=list(args))

    def install_extension(self, path: Path = EXTENSION_DIR) -> str:
        return self.m.call("Addon:Install", path=str(path), temporary=True)

    def extension_url(self, page: str) -> str:
        host = self.chrome(
            "return WebExtensionPolicy.getByID(arguments[0]).mozExtensionHostname;", EXTENSION_ID
        )
        return f"moz-extension://{host}/{page}"

    def screenshot(self, path: Path) -> Path:
        self.context("content")
        data = self.m.call("WebDriver:TakeScreenshot", full=False)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(data))
        return path

    def navigate(self, url: str) -> None:
        self.context("content")
        self.m.call("WebDriver:Navigate", url=url)

    def element(self, css: str) -> str:
        self.context("content")
        found = self.m.call("WebDriver:FindElement", using="css selector", value=css)
        return next(iter(found.values())) if isinstance(found, dict) else found

    def fill(self, css: str, text: str) -> None:
        element = self.element(css)
        self.m.call("WebDriver:ElementClear", id=element)
        self.m.call("WebDriver:ElementSendKeys", id=element, text=text)

    def click(self, css: str) -> None:
        self.m.call("WebDriver:ElementClick", id=self.element(css))

    # --- network: copy response bodies (how Firefox's own network monitor reads them) ----

    def record_responses(self, url_pattern: str) -> None:
        """Start keeping bodies of responses whose URL matches ``url_pattern`` (a JS regex)."""
        self.chrome(RECORD_RESPONSES, url_pattern)

    def recorded(self) -> list[dict[str, str]]:
        rows = self.chrome("return window.__infocabRecorded || [];")
        return [{"url": r["url"], "body": _decode(r["encoding"], r["body"])} for r in rows]

    # --- tabs, via the browser window -----------------------------------------------------

    def open_tab(self, url: str, select: bool = False) -> None:
        self.chrome(
            """
            const tab = gBrowser.addTab(arguments[0], {
              triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal()});
            if (arguments[1]) gBrowser.selectedTab = tab;
            """,
            url,
            select,
        )

    def tabs(self) -> list[dict[str, Any]]:
        return self.chrome(
            """return gBrowser.tabs.map(t => ({url: t.linkedBrowser.currentURI.spec,
                 selected: t.selected, discarded: !t.linkedPanel,
                 group: t.group ? t.group.label : null}));"""
        )

    def select_tab(self, url_prefix: str) -> None:
        self.chrome(
            """const t = gBrowser.tabs.find(t =>
                 t.linkedBrowser.currentURI.spec.startsWith(arguments[0]));
               gBrowser.selectedTab = t;""",
            url_prefix,
        )

    def discard_tab(self, url_prefix: str) -> None:
        self.chrome(
            """const t = gBrowser.tabs.find(t =>
                 t.linkedBrowser.currentURI.spec.startsWith(arguments[0]));
               gBrowser.discardBrowser(t, true);""",
            url_prefix,
        )

    def switch_to(self, url_prefix: str) -> None:
        """Select the tab whose URL starts with ``url_prefix`` and point content scripts,
        navigation and screenshots at it."""
        self.select_tab(url_prefix)
        for handle in self.m.call("WebDriver:GetWindowHandles"):
            self.m.call("WebDriver:SwitchToWindow", handle=handle)
            self.context("content")
            if self.m.call("WebDriver:GetCurrentURL").startswith(url_prefix):
                return
        raise MarionetteError(f"no tab at {url_prefix}")

    def in_tab(self, url_prefix: str, script: str) -> Any:
        """Run content JS in the tab whose URL starts with ``url_prefix``."""
        self.switch_to(url_prefix)
        return self.content(script)


def update_dirs() -> list[Path]:
    """Where Firefox stages updates: macOS's cache, or ``updates/`` beside a Linux tarball
    install (distribution packages update through the package manager instead)."""
    dirs = [Path.home() / "Library/Caches/Mozilla/updates"]
    if (firefox := find_firefox()) is not None:
        dirs.append(firefox.resolve().parent / "updates")
    return [d for d in dirs if d.exists()]


def staged_update() -> str | None:
    """A Firefox update waiting to be applied, if any. Launching Firefox then starts its
    updater, which asks for the user's password — so we refuse to launch instead."""
    for status in (s for d in update_dirs() for s in d.glob("**/update.status")):
        state = status.read_text().strip()
        if state and not state.startswith("failed"):
            return f"{state} ({status.parent})"
    return None


@contextlib.contextmanager
def headless_firefox(start_timeout: float = 45) -> Iterator[Firefox]:
    firefox = find_firefox()
    if firefox is None:
        raise SystemExit("Firefox not found (set INFOCAB_FIREFOX=/path/to/firefox)")
    if (pending := staged_update()) is not None:
        raise SystemExit(
            f"A Firefox update is staged: {pending}. Restart your Firefox to apply it first — "
            "launching Firefox now would start its updater and ask for your password."
        )
    port = free_port()
    with tempfile.TemporaryDirectory(prefix="infocab-firefox-") as profile:
        prefs = {**PREFS, "marionette.port": port}
        (Path(profile) / "user.js").write_text(
            "".join(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n" for k, v in prefs.items())
        )
        process = subprocess.Popen(
            [
                str(firefox),
                "--headless",
                "--marionette",
                "--no-remote",
                "--new-instance",
                "--profile",
                profile,
                "about:blank",
            ],
            env={
                **os.environ,
                "MOZ_HEADLESS": "1",
                "MOZ_NO_REMOTE": "1",
                "MOZ_REMOTE_ALLOW_SYSTEM_ACCESS": "1",
            },
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,  # its own process group: we stop exactly what we started
        )
        marionette = None
        try:

            def listening() -> bool:
                if process.poll() is not None:
                    raise MarionetteError(f"Firefox exited early (code {process.returncode})")
                with (
                    contextlib.suppress(OSError),
                    socket.create_connection(("127.0.0.1", port), timeout=1),
                ):
                    return True
                return False

            wait_until(
                listening, start_timeout, "Firefox Marionette (stopping, not waiting on prompts)"
            )
            marionette = Marionette(port)
            marionette.call("WebDriver:NewSession", capabilities={})
            yield Firefox(marionette)
        finally:
            if marionette is not None:
                with contextlib.suppress(Exception):
                    marionette.call("Marionette:Quit")
                marionette.close()
            with contextlib.suppress(ProcessLookupError):
                time.sleep(1)
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
            process.wait(15)
