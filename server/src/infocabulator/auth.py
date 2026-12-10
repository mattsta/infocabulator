"""Who is calling: the local owner, or a paired device (architecture §5, ADR-0007).

- The **owner token** (data dir, mode 0600) is accepted only from loopback
  addresses, so a leaked owner token is useless from the network.
- **Device tokens** are issued by pairing (``infocab pair <name>``), stored only
  as hashes, usable from anywhere the hub is reachable, and individually revocable.
"""

from __future__ import annotations

import ipaddress
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .domain.time import Clock, utcnow
from .storage.devices import DeviceRepository

COOKIE_NAME = "infocab_token"
_TOUCH_EVERY = timedelta(minutes=1)
# Starlette's TestClient reports this pseudo-host; real sockets always give an IP.
_LOCAL_PSEUDO_HOSTS = frozenset({"testclient"})


@dataclass(frozen=True, slots=True)
class Principal:
    kind: str  # "owner" | "device"
    name: str

    @property
    def is_owner(self) -> bool:
        return self.kind == "owner"


OWNER = Principal("owner", "owner")


def is_loopback(host: str | None) -> bool:
    if not host:
        return False
    if host in _LOCAL_PSEUDO_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class OwnerToken:
    def __init__(self, token: str) -> None:
        self._token = token

    @property
    def token(self) -> str:
        return self._token

    def matches(self, candidate: str | None) -> bool:
        return bool(candidate) and secrets.compare_digest(candidate, self._token)

    @classmethod
    def load_or_create(cls, path: Path) -> OwnerToken:
        if path.exists():
            return cls(path.read_text().strip())
        path.parent.mkdir(parents=True, exist_ok=True)
        token = secrets.token_urlsafe(32)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(token + "\n")
        return cls(token)


class Authenticator:
    def __init__(self, owner: OwnerToken, devices: DeviceRepository, clock: Clock = utcnow):
        self._owner = owner
        self._devices = devices
        self._clock = clock
        self._last_touch: dict[str, datetime] = {}

    @property
    def token(self) -> str:
        """The owner token (for local tooling: CLI, tests)."""
        return self._owner.token

    def authenticate(self, token: str | None, client_host: str | None) -> Principal | None:
        if not token:
            return None
        if self._owner.matches(token):
            return OWNER if is_loopback(client_host) else None
        device = self._devices.find_active(token)
        if device is None:
            return None
        self._touch(device.name)
        return Principal("device", device.name)

    def authenticate_header(
        self, authorization: str | None, client_host: str | None
    ) -> Principal | None:
        if not authorization:
            return None
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() != "bearer":
            return None
        return self.authenticate(value.strip(), client_host)

    def pair(self, name: str) -> str:
        """Create a device and return its token (shown once, never stored in clear)."""
        name = " ".join(name.split())
        if not name:
            raise ValueError("a device needs a name")
        token = secrets.token_urlsafe(32)
        self._devices.create(name, token, self._clock())
        return token

    def revoke(self, name: str) -> bool:
        self._last_touch.pop(name, None)
        return self._devices.revoke(name, self._clock())

    def _touch(self, name: str) -> None:
        now = self._clock()
        last = self._last_touch.get(name)
        if last is None or now - last >= _TOUCH_EVERY:
            self._last_touch[name] = now
            self._devices.touch(name, now)
