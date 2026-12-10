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
    resolve_pages: bool = True
    scrape_youtube: bool = True
    youtube_api_key: str | None = None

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
            resolve_pages=_flag(env.get("INFOCAB_RESOLVE_PAGES", "1")),
            scrape_youtube=_flag(env.get("INFOCAB_SCRAPE_YOUTUBE", "1")),
            youtube_api_key=env.get("INFOCAB_YOUTUBE_API_KEY") or None,
        )


def _flag(value: str) -> bool:
    return value.strip().lower() not in ("0", "false", "no", "off")
