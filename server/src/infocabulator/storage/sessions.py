"""Agents, windows and placements — *where* items are open."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime

from ..domain.models import Agent, Placement, PlacementView, Sighting, WindowRecord
from .database import Database, dt_from_db, dt_to_db, placeholders


class SessionRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    # -- agents ---------------------------------------------------------------
    def upsert_agent(self, agent: Agent) -> None:
        """Record a browser; empty strings never overwrite known values."""

        def keep(col: str) -> str:
            return (
                f"{col} = CASE WHEN excluded.{col} != '' THEN excluded.{col} ELSE agents.{col} END"
            )

        self._db.execute(
            f"""
            INSERT INTO agents (agent_id, label, browser, machine, platform, remote_addr,
                                first_seen_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(agent_id) DO UPDATE SET
                {keep("label")}, {keep("browser")}, {keep("machine")}, {keep("platform")},
                {keep("remote_addr")},
                first_seen_at = coalesce(agents.first_seen_at, excluded.first_seen_at),
                last_seen_at = max(agents.last_seen_at, excluded.last_seen_at)
            """,
            (
                agent.agent_id,
                agent.label,
                agent.browser,
                agent.machine,
                agent.platform,
                agent.remote_addr,
                dt_to_db(agent.first_seen_at or agent.last_seen_at),
                dt_to_db(agent.last_seen_at),
            ),
        )

    def agents(self) -> list[Agent]:
        rows = self._db.query("SELECT * FROM agents ORDER BY last_seen_at DESC")
        return [_agent_from_row(r) for r in rows]

    def agent(self, agent_id: str) -> Agent | None:
        row = self._db.query_one("SELECT * FROM agents WHERE agent_id = ?", (agent_id,))
        return _agent_from_row(row) if row else None

    def close_stale_agents(self, cutoff: datetime) -> int:
        """Mark windows closed for browsers not heard from since ``cutoff`` (layout kept)."""
        cursor = self._db.execute(
            "UPDATE windows SET is_open = 0, focused = 0 WHERE is_open = 1 AND agent_id IN "
            "(SELECT agent_id FROM agents WHERE last_seen_at < ?)",
            (dt_to_db(cutoff),),
        )
        return cursor.rowcount

    # -- sightings ------------------------------------------------------------------
    def record_sightings(self, agent_id: str, keys: Iterable[str], now: datetime) -> None:
        stamp = dt_to_db(now)
        self._db.executemany(
            """
            INSERT INTO item_sightings (item_key, agent_id, first_seen_at, last_seen_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(item_key, agent_id) DO UPDATE SET last_seen_at = excluded.last_seen_at
            """,
            [(key, agent_id, stamp, stamp) for key in dict.fromkeys(keys)],
        )

    def sightings(self, item_key: str) -> list[Sighting]:
        rows = self._db.query(
            """
            SELECT s.first_seen_at AS s_first, s.last_seen_at AS s_last, a.*
            FROM item_sightings s JOIN agents a USING (agent_id)
            WHERE s.item_key = ? ORDER BY s.last_seen_at DESC
            """,
            (item_key,),
        )
        return [
            Sighting(
                item_key, _agent_from_row(r), dt_from_db(r["s_first"]), dt_from_db(r["s_last"])
            )
            for r in rows
        ]

    # -- windows ----------------------------------------------------------------
    def upsert_window(self, window: WindowRecord, *, keep_names: bool = True) -> None:
        name_sql = (
            "name = CASE WHEN windows.name != '' THEN windows.name ELSE excluded.name END, "
            "purpose = CASE WHEN windows.purpose != '' THEN windows.purpose "
            "ELSE excluded.purpose END"
            if keep_names
            else "name = excluded.name, purpose = excluded.purpose"
        )
        self._db.execute(
            f"""
            INSERT INTO windows (agent_id, window_uid, name, purpose, is_open, focused,
                                 incognito, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(agent_id, window_uid) DO UPDATE SET
                {name_sql}, is_open = excluded.is_open, focused = excluded.focused,
                incognito = excluded.incognito, last_seen_at = excluded.last_seen_at
            """,
            (
                window.agent_id,
                window.window_uid,
                window.name,
                window.purpose,
                int(window.is_open),
                int(window.focused),
                int(window.incognito),
                dt_to_db(window.last_seen_at),
            ),
        )

    def rename_window(self, agent_id: str, window_uid: str, name: str, purpose: str) -> bool:
        cursor = self._db.execute(
            "UPDATE windows SET name = ?, purpose = ? WHERE agent_id = ? AND window_uid = ?",
            (name.strip(), purpose.strip(), agent_id, window_uid),
        )
        return cursor.rowcount > 0

    def window(self, agent_id: str, window_uid: str) -> WindowRecord | None:
        row = self._db.query_one(
            "SELECT * FROM windows WHERE agent_id = ? AND window_uid = ?", (agent_id, window_uid)
        )
        return _window_from_row(row) if row else None

    def open_tabs_of_items(self, agent_id: str, keys: Iterable[str]) -> list[Placement]:
        """This agent's open tabs showing any of ``keys``, in window/tab order."""
        keys = list(keys)
        found: list[Placement] = []
        for start in range(0, len(keys), 500):
            chunk = keys[start : start + 500]
            rows = self._db.query(
                f"""
                SELECT p.* FROM placements p JOIN windows w USING (agent_id, window_uid)
                WHERE p.agent_id = ? AND w.is_open = 1
                  AND p.item_key IN ({placeholders(len(chunk))})
                ORDER BY w.last_seen_at, p.idx
                """,
                [agent_id, *chunk],
            )
            found.extend(_placement_from_row(r) for r in rows)
        return found

    def windows(self, agent_id: str | None = None) -> list[WindowRecord]:
        sql = "SELECT * FROM windows"
        params: list[str] = []
        if agent_id is not None:
            sql += " WHERE agent_id = ?"
            params.append(agent_id)
        sql += " ORDER BY is_open DESC, last_seen_at DESC"
        return [_window_from_row(r) for r in self._db.query(sql, params)]

    # -- snapshot reconciliation --------------------------------------------------
    def replace_live_state(
        self,
        agent_id: str,
        windows: Sequence[WindowRecord],
        placements: Sequence[Placement],
    ) -> None:
        """Make the stored state of ``agent_id`` match a complete snapshot.

        Windows absent from the snapshot are marked closed but keep their last layout.
        """
        with self._db.transaction():
            self._db.execute(
                "UPDATE windows SET is_open = 0, focused = 0 WHERE agent_id = ?", (agent_id,)
            )
            for window in windows:
                self.upsert_window(window)
            live_windows = [w.window_uid for w in windows]
            live_tabs = [p.tab_uid for p in placements]
            for column, values in (("window_uid", live_windows), ("tab_uid", live_tabs)):
                for start in range(0, len(values), 500):
                    chunk = values[start : start + 500]
                    self._db.execute(
                        f"DELETE FROM placements WHERE agent_id = ? "
                        f"AND {column} IN ({placeholders(len(chunk))})",
                        [agent_id, *chunk],
                    )
            self.insert_placements(placements)

    def insert_placements(self, placements: Iterable[Placement]) -> None:
        self._db.executemany(
            """
            INSERT OR REPLACE INTO placements (agent_id, tab_uid, window_uid, item_key, idx, url,
                raw_title, pinned, discarded, active, last_accessed, seen_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    p.agent_id,
                    p.tab_uid,
                    p.window_uid,
                    p.item_key,
                    p.index,
                    p.url,
                    p.raw_title,
                    int(p.pinned),
                    int(p.discarded),
                    int(p.active),
                    dt_to_db(p.last_accessed),
                    dt_to_db(p.seen_at),
                    dt_to_db(p.created_at),
                )
                for p in placements
            ],
        )

    # -- reads ------------------------------------------------------------------------
    def placements_for_items(self, keys: Iterable[str]) -> dict[str, list[PlacementView]]:
        keys = list(keys)
        result: dict[str, list[PlacementView]] = defaultdict(list)
        for start in range(0, len(keys), 500):
            chunk = keys[start : start + 500]
            rows = self._db.query(
                f"""
                SELECT p.*, w.name AS window_name, w.is_open AS window_open,
                       a.machine AS machine, a.label AS agent_label, a.browser AS agent_browser
                FROM placements p JOIN windows w USING (agent_id, window_uid)
                JOIN agents a USING (agent_id)
                WHERE p.item_key IN ({placeholders(len(chunk))})
                ORDER BY w.is_open DESC, p.last_accessed DESC
                """,
                chunk,
            )
            for r in rows:
                result[r["item_key"]].append(_view_from_row(r))
        return result

    def duplicated_item_keys(self, limit: int = 500) -> list[str]:
        """Items open in more than one tab (across all agents), most duplicated first."""
        rows = self._db.query(
            """
            SELECT p.item_key, count(*) AS n
            FROM placements p JOIN windows w USING (agent_id, window_uid)
            JOIN items i ON i.key = p.item_key
            WHERE w.is_open = 1 AND i.kind != 'internal'
            GROUP BY p.item_key HAVING n > 1
            ORDER BY n DESC LIMIT ?
            """,
            (limit,),
        )
        return [r["item_key"] for r in rows]

    def open_tab_items(self, agent_id: str) -> dict[str, str]:
        """tab_uid → item_key for this browser's tabs in open windows."""
        rows = self._db.query(
            "SELECT p.tab_uid, p.item_key FROM placements p JOIN windows w "
            "USING (agent_id, window_uid) WHERE p.agent_id = ? AND w.is_open = 1",
            (agent_id,),
        )
        return {r["tab_uid"]: r["item_key"] for r in rows}

    def unloaded_tabs(self, agent_id: str) -> list[Placement]:
        """This browser's unloaded (discarded) tabs in open windows, in window/tab order."""
        rows = self._db.query(
            "SELECT p.* FROM placements p JOIN windows w USING (agent_id, window_uid) "
            "WHERE p.agent_id = ? AND w.is_open = 1 AND p.discarded = 1 "
            "AND p.url LIKE 'http%' ORDER BY w.last_seen_at, p.idx",
            (agent_id,),
        )
        return [_placement_from_row(r) for r in rows]

    def placements_by_uids(self, agent_id: str, tab_uids: Iterable[str]) -> list[Placement]:
        uids = list(tab_uids)
        if not uids:
            return []
        rows = self._db.query(
            "SELECT * FROM placements WHERE agent_id = ? "
            f"AND tab_uid IN ({placeholders(len(uids))}) ORDER BY window_uid, idx",
            [agent_id, *uids],
        )
        return [_placement_from_row(r) for r in rows]

    def delete_window(self, agent_id: str, window_uid: str) -> bool:
        """Forget a window and its last known layout (items stay in the library)."""
        cursor = self._db.execute(
            "DELETE FROM windows WHERE agent_id = ? AND window_uid = ?", (agent_id, window_uid)
        )
        return cursor.rowcount > 0

    def forget_closed_windows(self, cutoff: datetime) -> int:
        return self._db.execute(
            "DELETE FROM windows WHERE is_open = 0 AND last_seen_at < ?", (dt_to_db(cutoff),)
        ).rowcount

    def placements_in_window(self, agent_id: str, window_uid: str) -> list[Placement]:
        rows = self._db.query(
            "SELECT * FROM placements WHERE agent_id = ? AND window_uid = ? ORDER BY idx",
            (agent_id, window_uid),
        )
        return [_placement_from_row(r) for r in rows]

    def open_tab_count(self) -> int:
        return self._db.scalar(
            "SELECT count(*) FROM placements p JOIN windows w USING (agent_id, window_uid) "
            "WHERE w.is_open = 1"
        )

    def delete_all(self) -> None:
        with self._db.transaction():
            self._db.execute("DELETE FROM placements")
            self._db.execute("DELETE FROM windows")
            self._db.execute("DELETE FROM agents")


def _window_from_row(r: sqlite3.Row) -> WindowRecord:
    return WindowRecord(
        agent_id=r["agent_id"],
        window_uid=r["window_uid"],
        last_seen_at=dt_from_db(r["last_seen_at"]),
        name=r["name"],
        purpose=r["purpose"],
        is_open=bool(r["is_open"]),
        focused=bool(r["focused"]),
        incognito=bool(r["incognito"]),
    )


def _placement_from_row(r: sqlite3.Row) -> Placement:
    return Placement(
        agent_id=r["agent_id"],
        tab_uid=r["tab_uid"],
        window_uid=r["window_uid"],
        item_key=r["item_key"],
        index=r["idx"],
        url=r["url"],
        seen_at=dt_from_db(r["seen_at"]),
        raw_title=r["raw_title"],
        pinned=bool(r["pinned"]),
        discarded=bool(r["discarded"]),
        active=bool(r["active"]),
        last_accessed=dt_from_db(r["last_accessed"]),
        created_at=dt_from_db(r["created_at"]),
    )


def _view_from_row(r: sqlite3.Row) -> PlacementView:
    label = r["window_name"] or f"Window {r['window_uid'][:4]}"
    machine = r["machine"] or r["agent_label"] or r["agent_browser"] or r["agent_id"][:8]
    return PlacementView(_placement_from_row(r), label, bool(r["window_open"]), machine)


def _agent_from_row(r: sqlite3.Row) -> Agent:
    return Agent(
        agent_id=r["agent_id"],
        last_seen_at=dt_from_db(r["last_seen_at"]),
        label=r["label"],
        browser=r["browser"],
        machine=r["machine"],
        platform=r["platform"],
        remote_addr=r["remote_addr"],
        first_seen_at=dt_from_db(r["first_seen_at"]),
    )
