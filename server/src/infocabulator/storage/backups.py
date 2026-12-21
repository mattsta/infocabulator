"""Backups of the database (M9.1): consistent snapshots, rotation, restore.

Owns: ``<data dir>/backups/``. A snapshot uses SQLite's online backup API (consistent even
while the server writes), is gzipped to a temporary file and renamed into place, so a
half-written backup never has a real name. File names carry the time and the reason:
``infocab-20261221-031500-nightly.sqlite3.gz``.

Rotation keeps the newest snapshot of each of the last ``DAILY`` days and of each of the
``WEEKLY`` weeks before that (nightly and manual snapshots), and the ``BEFORE`` newest
"before-…" snapshots (taken before a migration, an expiry pass or a restore).
"""

from __future__ import annotations

import gzip
import re
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

DAILY = 7
WEEKLY = 4
BEFORE = 5
_NAME = re.compile(r"^infocab-(\d{8}-\d{6})-([a-z0-9-]+)\.sqlite3\.gz$")


class _Copyable(Protocol):
    def backup(self, target: sqlite3.Connection) -> None: ...


@dataclass(frozen=True, slots=True)
class Backup:
    path: Path
    taken_at: datetime
    reason: str
    size: int

    @property
    def is_before(self) -> bool:
        return self.reason.startswith("before-")


class BackupStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    # -- taking ---------------------------------------------------------------------------
    def snapshot(self, source: _Copyable, reason: str, now: datetime) -> Backup:
        """Back up a live database: the server's ``Database`` or any sqlite3 connection."""
        reason = re.sub(r"[^a-z0-9-]+", "-", reason.lower()).strip("-") or "manual"
        self.directory.mkdir(parents=True, exist_ok=True)
        stamp = now.astimezone(UTC).strftime("%Y%m%d-%H%M%S")
        final = self.directory / f"infocab-{stamp}-{reason}.sqlite3.gz"
        with tempfile.TemporaryDirectory(dir=self.directory) as scratch:
            raw = Path(scratch) / "snapshot.sqlite3"
            target = sqlite3.connect(raw)
            try:
                source.backup(target)
            finally:
                target.close()
            packed = Path(scratch) / "snapshot.sqlite3.gz"
            with raw.open("rb") as src, gzip.open(packed, "wb", compresslevel=6) as dst:
                shutil.copyfileobj(src, dst)
            packed.replace(final)  # atomic: only complete backups get a real name
        return self._info(final)

    def snapshot_file(self, db_path: Path, reason: str, now: datetime) -> Backup:
        source = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            return self.snapshot(source, reason, now)
        finally:
            source.close()

    # -- reading ---------------------------------------------------------------------------
    def all(self) -> list[Backup]:
        if not self.directory.exists():
            return []
        found = [self._info(p) for p in self.directory.iterdir() if _NAME.match(p.name)]
        return sorted(found, key=lambda b: b.taken_at, reverse=True)

    def latest(self, *, scheduled_only: bool = False) -> Backup | None:
        return next((b for b in self.all() if not (scheduled_only and b.is_before)), None)

    # -- rotation ----------------------------------------------------------------------------
    def rotate(self, now: datetime) -> list[Path]:
        """Delete snapshots outside the documented set; returns what was removed."""
        backups = self.all()
        keep: set[Path] = set()
        befores = [b for b in backups if b.is_before]
        keep.update(b.path for b in befores[:BEFORE])
        regular = [b for b in backups if not b.is_before]
        days_seen: set[str] = set()
        weeks_seen: set[tuple[int, int]] = set()
        day_floor = (now - timedelta(days=DAILY)).date()
        for b in regular:  # newest first
            day = b.taken_at.date()
            if day > day_floor:
                if day.isoformat() not in days_seen:
                    days_seen.add(day.isoformat())
                    keep.add(b.path)
                continue
            iso = b.taken_at.isocalendar()
            week = (iso.year, iso.week)
            if week not in weeks_seen and len(weeks_seen) < WEEKLY:
                weeks_seen.add(week)
                keep.add(b.path)
        removed = [b.path for b in backups if b.path not in keep]
        for path in removed:
            path.unlink(missing_ok=True)
        return removed

    # -- restoring ---------------------------------------------------------------------------
    def restore(self, backup: Path, db_path: Path, now: datetime) -> Backup | None:
        """Replace the database with ``backup``. The current database is snapshotted first
        (reason ``before-restore``). The server must not be running."""
        safety = self.snapshot_file(db_path, "before-restore", now) if db_path.exists() else None
        with tempfile.TemporaryDirectory(dir=db_path.parent) as scratch:
            staged = Path(scratch) / "restored.sqlite3"
            with gzip.open(backup, "rb") as src, staged.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            check = sqlite3.connect(staged)
            try:
                result = check.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                check.close()
            if result != "ok":
                raise ValueError(f"{backup.name} failed the integrity check: {result}")
            for suffix in ("-wal", "-shm"):
                Path(f"{db_path}{suffix}").unlink(missing_ok=True)
            staged.replace(db_path)
        return safety

    def _info(self, path: Path) -> Backup:
        match = _NAME.match(path.name)
        assert match is not None
        taken = datetime.strptime(match[1], "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
        return Backup(path, taken, match[2], path.stat().st_size)
