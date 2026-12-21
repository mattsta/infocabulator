"""Host check (M9.14): refuse requests addressed to a name this server doesn't answer to.

A web page on another site can make the browser send requests to 127.0.0.1 through a DNS name
it controls (DNS rebinding) — the Host header then carries that name. So only these hosts are
accepted: IP literals, ``localhost``, this machine's own name (and ``.local``), and any names
in ``INFOCAB_ALLOWED_HOSTS``. Everything else gets 400 (HTTP) or a policy close (WebSocket).
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Iterable

from starlette.types import ASGIApp, Receive, Scope, Send


def host_name(header: str) -> str:
    """The host part of a Host header: no port, no IPv6 brackets, lower case."""
    header = header.strip().lower()
    if header.startswith("["):
        return header[1 : header.find("]")] if "]" in header else ""
    return header.rsplit(":", 1)[0] if header.count(":") == 1 else header


def machine_names() -> set[str]:
    name = socket.gethostname().lower()
    short = name.split(".")[0]
    return {name, short, f"{short}.local"}


def allowed(header: str, extra: Iterable[str] = ()) -> bool:
    host = host_name(header)
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    return host == "localhost" or host in {e.lower() for e in extra} or host in machine_names()


class HostCheck:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        container = getattr(scope["app"].state, "container", None)
        extra = container.settings.allowed_hosts if container is not None else ()
        header = next((v.decode("latin-1") for k, v in scope["headers"] if k == b"host"), "")
        if allowed(header, extra):
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            body = b"unknown host: add it to INFOCAB_ALLOWED_HOSTS if this is intended\n"
            await send(
                {
                    "type": "http.response.start",
                    "status": 400,
                    "headers": [
                        (b"content-type", b"text/plain; charset=utf-8"),
                        (b"content-length", str(len(body)).encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
