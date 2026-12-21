"""Facts for discovery (M7.7) and the user's decisions on suggestions.

Owns ``decisions``. Reads (never writes) fingerprints, links, placements and windows.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from .active import active_sql
from .database import Database, dt_from_db, dt_to_db


def members_hash(keys) -> str:
    return hashlib.sha256("\n".join(sorted(set(keys))).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Decision:
    kind: str
    members_hash: str
    status: str  # accepted | dismissed
    label: str
    decided_at: datetime


class DiscoveryRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    # -- decisions ---------------------------------------------------------------------------
    def decide(self, kind: str, keys, status: str, label: str, now: datetime) -> None:
        self._db.execute(
            "INSERT INTO decisions (kind, members_hash, status, label, decided_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(kind, members_hash) DO UPDATE SET "
            "status = excluded.status, label = excluded.label, decided_at = excluded.decided_at",
            (kind, members_hash(keys), status, label, dt_to_db(now)),
        )

    def undecide(self, kind: str, keys) -> None:
        """Forget a decision, so the suggestion is offered again (undo, M9.2)."""
        self._db.execute(
            "DELETE FROM decisions WHERE kind = ? AND members_hash = ?", (kind, members_hash(keys))
        )

    def decisions(self, kind: str) -> dict[str, Decision]:
        rows = self._db.query("SELECT * FROM decisions WHERE kind = ?", (kind,))
        return {
            r["members_hash"]: Decision(
                r["kind"], r["members_hash"], r["status"], r["label"], dt_from_db(r["decided_at"])
            )
            for r in rows
        }

    # -- facts -------------------------------------------------------------------------------
    def same_hash_groups(self) -> list[list[str]]:
        """Items whose extracted text is identical (normalized), across different URLs."""
        rows = self._db.query(
            "SELECT content_hash, group_concat(DISTINCT item_key) AS keys FROM fingerprints "
            "WHERE content_hash != '' GROUP BY content_hash HAVING count(DISTINCT item_key) > 1"
        )
        return [sorted(r["keys"].split(",")) for r in rows]

    def minhashes(self) -> list[tuple[str, bytes]]:
        rows = self._db.query(
            "SELECT item_key, minhash FROM fingerprints WHERE length(minhash) > 0"
        )
        return [(r["item_key"], r["minhash"]) for r in rows]

    def library_links(self) -> list[tuple[str, str]]:
        """(from, to) links where both ends are items in the library."""
        rows = self._db.query(
            "SELECT DISTINCT l.from_key, l.to_key FROM links l "
            "JOIN items i ON i.key = l.to_key WHERE l.from_key != l.to_key"
        )
        return [(r["from_key"], r["to_key"]) for r in rows]

    def scope(self, open_only: bool) -> set[str]:
        """Library items to suggest from: open tabs only, or everything incl. closed ones."""
        rows = self._db.query(
            f"SELECT i.key FROM items i WHERE i.kind != 'internal' AND (? = 0 OR {active_sql()})",
            (1 if open_only else 0,),
        )
        return {r[0] for r in rows}

    def opening_times_known(self) -> tuple[int, int]:
        """(open tabs with an opening time, all open tabs) — tabs from before the extension
        was installed have none (Firefox doesn't report when a tab was opened)."""
        row = self._db.query(
            "SELECT count(*) AS n, coalesce(sum(p.created_at IS NOT NULL), 0) AS stamped "
            "FROM placements p JOIN windows w USING (agent_id, window_uid) WHERE w.is_open = 1"
        )[0]
        return row["stamped"], row["n"]

    def opened_in_windows(self) -> dict[tuple[str, str], list[tuple[datetime, str]]]:
        """(agent, window) → [(tab opened at, item key)] for open windows, stamped tabs only."""
        rows = self._db.query(
            "SELECT p.agent_id, p.window_uid, p.created_at, p.item_key FROM placements p "
            "JOIN windows w USING (agent_id, window_uid) JOIN items i ON i.key = p.item_key "
            "WHERE w.is_open = 1 AND p.created_at IS NOT NULL AND i.kind != 'internal' "
            "ORDER BY p.created_at"
        )
        out: dict[tuple[str, str], list[tuple[datetime, str]]] = defaultdict(list)
        for r in rows:
            out[(r["agent_id"], r["window_uid"])].append(
                (dt_from_db(r["created_at"]), r["item_key"])
            )
        return out
