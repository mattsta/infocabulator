"""Shared-secret auth for a localhost service (architecture §5)."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

COOKIE_NAME = "infocab_token"


class TokenAuth:
    def __init__(self, token: str) -> None:
        self._token = token

    @property
    def token(self) -> str:
        return self._token

    def check(self, candidate: str | None) -> bool:
        return bool(candidate) and secrets.compare_digest(candidate, self._token)

    def check_header(self, authorization: str | None) -> bool:
        if not authorization:
            return False
        scheme, _, value = authorization.partition(" ")
        return scheme.lower() == "bearer" and self.check(value.strip())

    @classmethod
    def load_or_create(cls, path: Path) -> TokenAuth:
        if path.exists():
            return cls(path.read_text().strip())
        path.parent.mkdir(parents=True, exist_ok=True)
        token = secrets.token_urlsafe(32)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(token + "\n")
        return cls(token)
