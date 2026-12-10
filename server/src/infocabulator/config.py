"""Runtime settings, from environment variables with sensible local defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_data_dir

DEFAULT_PORT = 8737


@dataclass(frozen=True, slots=True)
class Settings:
    data_dir: Path
    host: str = "127.0.0.1"
    port: int = DEFAULT_PORT
    # External lookups (ADR-0008): oEmbed always, paced; generic page fetching opt-in.
    oembed_interval: float = 1.0
    resolve_pages: bool = False

    @property
    def db_path(self) -> Path:
        return self.data_dir / "infocab.sqlite3"

    @property
    def token_path(self) -> Path:
        return self.data_dir / "token"

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @classmethod
    def from_env(cls) -> Settings:
        env = os.environ
        return cls(
            data_dir=Path(env.get("INFOCAB_DATA_DIR") or user_data_dir("infocabulator")),
            host=env.get("INFOCAB_HOST", "127.0.0.1"),
            port=int(env.get("INFOCAB_PORT", DEFAULT_PORT)),
            oembed_interval=max(0.25, float(env.get("INFOCAB_OEMBED_INTERVAL", 1.0))),
            resolve_pages=_flag(env.get("INFOCAB_RESOLVE_PAGES", "0")),
        )


def _flag(value: str) -> bool:
    return value.strip().lower() not in ("0", "false", "no", "off")
