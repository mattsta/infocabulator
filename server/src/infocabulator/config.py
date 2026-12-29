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
    # lookups=False: no outbound lookups at all (fully offline; also every devtools server).
    lookups: bool = True
    oembed_interval: float = 1.0
    resolve_pages: bool = False
    # Multi-machine hub (M4, ADR-0007)
    tls_cert: Path | None = None
    tls_key: Path | None = None
    # Embeddings (M7.6): profile name, or "" to disable
    embed_profile: str = "embeddinggemma-300m"
    # Optional local language model (OpenAI-compatible), M7.9 — off when empty
    llm_url: str = ""
    llm_model: str = "local"
    stale_agent_hours: float = 72.0
    # Closed items you never curated are forgotten this many days after they were last
    # open (0 = keep forever). Only open tabs matter; history must not grow without bound.
    history_days: float = 30.0
    command_ttl_hours: float = 24.0
    # Host names (besides IPs, localhost and this machine's name) the server answers to (M9.14)
    allowed_hosts: tuple[str, ...] = ()

    @property
    def tls(self) -> bool:
        return self.tls_cert is not None and self.tls_key is not None

    @property
    def is_lan_exposed(self) -> bool:
        return self.host not in ("127.0.0.1", "localhost", "::1")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "infocab.sqlite3"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def token_path(self) -> Path:
        return self.data_dir / "token"

    @property
    def base_url(self) -> str:
        scheme = "https" if self.tls else "http"
        host = "127.0.0.1" if self.host in ("0.0.0.0", "::") else self.host
        return f"{scheme}://{host}:{self.port}"

    @classmethod
    def from_env(cls) -> Settings:
        env = os.environ
        return cls(
            data_dir=Path(env.get("INFOCAB_DATA_DIR") or user_data_dir("infocabulator")),
            host=env.get("INFOCAB_HOST", "127.0.0.1"),
            port=int(env.get("INFOCAB_PORT", DEFAULT_PORT)),
            lookups=_flag(env.get("INFOCAB_LOOKUPS", "1")),
            oembed_interval=max(0.25, float(env.get("INFOCAB_OEMBED_INTERVAL", 1.0))),
            resolve_pages=_flag(env.get("INFOCAB_RESOLVE_PAGES", "0")),
            tls_cert=Path(env["INFOCAB_TLS_CERT"]) if env.get("INFOCAB_TLS_CERT") else None,
            tls_key=Path(env["INFOCAB_TLS_KEY"]) if env.get("INFOCAB_TLS_KEY") else None,
            embed_profile=env.get("INFOCAB_EMBED_PROFILE", "embeddinggemma-300m"),
            llm_url=env.get("INFOCAB_LLM_URL", ""),
            llm_model=env.get("INFOCAB_LLM_MODEL", "local"),
            stale_agent_hours=float(env.get("INFOCAB_STALE_AGENT_HOURS", 72)),
            history_days=max(0.0, float(env.get("INFOCAB_HISTORY_DAYS", 30))),
            command_ttl_hours=float(env.get("INFOCAB_COMMAND_TTL_HOURS", 24)),
            allowed_hosts=tuple(
                h.strip() for h in env.get("INFOCAB_ALLOWED_HOSTS", "").split(",") if h.strip()
            ),
        )


def _flag(value: str) -> bool:
    return value.strip().lower() not in ("0", "false", "no", "off")
