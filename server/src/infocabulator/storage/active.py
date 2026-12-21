"""What is *active* — the one definition every view, count and background job uses.

An item is active when it is open as a tab in a window that is open now (on any browser
that has reported in). Everything else — tabs closed since install, URLs a tab passed
through, stashed items — is history. Infocabulator cares about active items; history is
only shown when explicitly asked for (``is:closed`` / ``is:any``, or a visible switch).

Nothing else re-derives this: SQL that needs it uses :func:`active_sql`, Python uses
:class:`ActiveItems`.
"""

from __future__ import annotations

from .database import Database


def active_sql(alias: str = "i", column: str = "key", *, on_agents: str = "") -> str:
    """SQL condition: ``{alias}.{column}`` is an item open in an open window.

    ``on_agents``: an extra condition on the agent row ``aa`` (e.g. machine names), to ask
    "open on *these* browsers".
    """
    agents = "JOIN agents aa USING (agent_id) " if on_agents else ""
    extra = f" AND ({on_agents})" if on_agents else ""
    return (
        f"EXISTS (SELECT 1 FROM placements ap JOIN windows aw USING (agent_id, window_uid) "
        f"{agents}WHERE ap.item_key = {alias}.{column} AND aw.is_open = 1{extra})"
    )


class ActiveItems:
    """Read-only view of the active set."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def keys(self) -> set[str]:
        rows = self._db.query(
            f"SELECT i.key FROM items i WHERE i.kind != 'internal' AND {active_sql()}"
        )
        return {r[0] for r in rows}

    def count(self) -> int:
        return self._db.scalar(
            f"SELECT count(*) FROM items i WHERE i.kind != 'internal' AND {active_sql()}"
        )

    def contains(self, key: str) -> bool:
        return bool(
            self._db.scalar(f"SELECT 1 FROM items i WHERE i.key = ? AND {active_sql()}", (key,))
        )

    def history_count(self) -> int:
        """Items that are not active (shown only as a number, so you know it exists)."""
        return self._db.scalar(
            f"SELECT count(*) FROM items i WHERE i.kind != 'internal' AND NOT {active_sql()}"
        )
