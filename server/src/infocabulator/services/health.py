"""Health checks (M9.4, M9.8): is this install working, and if not, what to do.

One list of checks used by ``infocab doctor`` and the dashboard's System page. Each check
is ✓ ok, ! warn or ✗ fail, with a plain explanation and the fix. Checks read state only;
they never change anything.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from .. import __version__
from ..domain.time import Clock, utcnow
from ..storage import Store
from ..storage.backups import BackupStore
from ..storage.migrations import MIGRATIONS

OK, WARN, FAIL = "ok", "warn", "fail"
MARK = {OK: "✓", WARN: "!", FAIL: "✗"}
BACKUP_STALE = timedelta(days=2)
TOPICS_STALE = timedelta(days=7)
DISK_WARN, DISK_FAIL = 2_000_000_000, 500_000_000


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    status: str  # ok | warn | fail
    detail: str
    fix: str = ""

    @property
    def mark(self) -> str:
        return MARK[self.status]


class Health:
    def __init__(
        self,
        store: Store,
        data_dir: Path,
        backups: BackupStore,
        *,
        embedder=None,
        backfill=None,
        hub=None,
        history_days: float = 30,
        clock: Clock = utcnow,
    ) -> None:
        self._store = store
        self._data_dir = data_dir
        self._backups = backups
        self._embedder = embedder
        self._backfill = backfill
        self._hub = hub
        self._history_days = history_days
        self._clock = clock

    def checks(self) -> list[Check]:
        found = [
            self.database(),
            self.disk(),
            self.backups(),
            self.meaning(),
            self.catch_up(),
            self.captures(),
            self.topics(),
            self.history(),
        ]
        if self._hub is not None:
            found.insert(0, self.browsers())
        return found

    @staticmethod
    def worst(checks: list[Check]) -> str:
        statuses = {c.status for c in checks}
        return FAIL if FAIL in statuses else WARN if WARN in statuses else OK

    # -- the checks ---------------------------------------------------------------------------
    def database(self) -> Check:
        db = self._store.db
        integrity = db.scalar("PRAGMA quick_check")
        version = db.scalar("PRAGMA user_version")
        size = (
            (self._data_dir / "infocab.sqlite3").stat().st_size
            if (self._data_dir / "infocab.sqlite3").exists()
            else 0
        )
        if integrity != "ok":
            return Check(
                "Database",
                FAIL,
                f"integrity check: {integrity}",
                "stop the server and `infocab restore` the latest backup",
            )
        if version != len(MIGRATIONS):
            return Check(
                "Database",
                FAIL,
                f"schema {version}, this version needs {len(MIGRATIONS)}",
                "restart the server so it migrates (a backup is taken first)",
            )
        return Check("Database", OK, f"intact · schema {version} · {size / 1e6:.0f} MB")

    def disk(self) -> Check:
        free = shutil.disk_usage(self._data_dir).free
        detail = f"{free / 1e9:.1f} GB free where the data lives"
        if free < DISK_FAIL:
            return Check("Disk", FAIL, detail, "free some space: backups and the database grow")
        if free < DISK_WARN:
            return Check("Disk", WARN, detail, "running low")
        return Check("Disk", OK, detail)

    def backups(self) -> Check:
        latest = self._backups.latest(scheduled_only=True)
        count = len(self._backups.all())
        if latest is None:
            return Check(
                "Backups",
                WARN,
                "none yet",
                "the server takes one nightly; or run `infocab backup` now",
            )
        age = self._clock() - latest.taken_at
        detail = (
            f"last {_age(age)} ago ({latest.reason}, {latest.size / 1e6:.1f} MB) · {count} kept"
        )
        if age > BACKUP_STALE:
            return Check("Backups", WARN, detail, "is the server running? `infocab backup` now")
        return Check("Backups", OK, detail)

    def meaning(self) -> Check:
        if self._embedder is None:
            return Check(
                "Meaning model",
                WARN,
                "off — search by meaning and topics unavailable",
                "brew install llama.cpp; infocab models install",
            )
        name = self._embedder.profile_name
        profile = getattr(self._embedder, "profile", None)  # the real (llama.cpp) embedder
        if profile is not None:
            if not profile.gguf(self._data_dir / "models").exists():
                return Check(
                    "Meaning model",
                    FAIL,
                    f"{name}: model file not installed — meaning search and topics are off",
                    "infocab models install",
                )
            if shutil.which("llama-server") is None:
                return Check(
                    "Meaning model",
                    FAIL,
                    f"{name}: llama-server not found on PATH",
                    "install llama.cpp (macOS: brew install llama.cpp) — see README",
                )
        problem = getattr(self._backfill, "unavailable", None)
        if problem:
            return Check(
                "Meaning model",
                FAIL,
                f"{self._embedder.profile_name}: {problem}",
                "`infocab models check`; is llama-server installed?",
            )
        return Check("Meaning model", OK, self._embedder.profile_name)

    def catch_up(self) -> Check:
        if self._embedder is None:
            return Check("Catch-up", OK, "nothing to do (meaning is off)")
        waiting = len(self._store.vectors.missing_items(self._embedder.profile_name, 100_000))
        if waiting == 0:
            return Check("Catch-up", OK, "every open page has a meaning vector")
        return Check(
            "Catch-up",
            WARN if waiting > 50 else OK,
            f"{waiting} open pages waiting for a vector",
            "it catches up in the background",
        )

    def captures(self) -> Check:
        recent = self._store.content.capture_counts(self._clock() - timedelta(days=7))
        ever = self._store.content.capture_counts()
        detail = ", ".join(_count(n, source) for source, n in sorted(recent.items())) or "none"
        detail = f"last 7 days: {detail}"
        if ever.get("transcript") and not recent.get("transcript") and recent.get("page"):
            return Check(
                "Page captures",
                WARN,
                detail + " · transcripts stopped",
                "YouTube may have changed its transcript format — "
                "open “Show transcript” on a video; if none arrives, it needs a fix",
            )
        if not recent and ever:
            return Check(
                "Page captures",
                WARN,
                detail,
                "no pages read this week — is the extension connected?",
            )
        return Check("Page captures", OK, detail)

    def browsers(self) -> Check:
        agents = self._hub.connected_agents()
        if not agents:
            return Check(
                "Browsers",
                WARN,
                "no browser connected",
                "open Firefox with the extension (options → Save & connect)",
            )
        stale = [a for a in agents if (v := self._hub.version(a)) and v != __version__]
        unknown = [a for a in agents if not self._hub.version(a)]
        detail = f"{len(agents)} connected"
        if stale or unknown:
            return Check(
                "Browsers",
                WARN,
                f"{detail} · {len(stale) + len(unknown)} with an older "
                f"extension (server {__version__})",
                "reload the extension (about:debugging → Reload)",
            )
        return Check("Browsers", OK, f"{detail} · extension {__version__}")

    def topics(self) -> Check:
        run = self._store.topics.latest()
        if run is None:
            return Check("Topics", WARN, "not found yet", "Discover → Find topics")
        age = self._clock() - run.created_at
        detail = f"{len(run.topics)} topics, found {_age(age)} ago over {run.items} pages"
        if age > TOPICS_STALE:
            return Check("Topics", WARN, detail, "Discover → Find topics")
        return Check("Topics", OK, detail)

    def history(self) -> Check:
        count = self._store.active.history_count()
        if self._history_days <= 0:
            return Check("History", OK, f"{count} closed items kept (expiry off)")
        return Check(
            "History",
            OK,
            f"{count} closed items; untouched ones are forgotten "
            f"{self._history_days:g} days after they were last open",
        )


def _age(delta: timedelta) -> str:
    seconds = delta.total_seconds()
    if seconds < 3600:
        return f"{max(1, int(seconds // 60))} min"
    if seconds < 86400:
        return f"{int(seconds // 3600)} h"
    return f"{int(seconds // 86400)} d"


def _count(n: int, source: str) -> str:
    """'1 page', '40 pages', '2 PDFs' — for capture sources."""
    one, many = {"pdf": ("PDF", "PDFs")}.get(source, (source, f"{source}s"))
    return f"{n} {one if n == 1 else many}"
