"""The action journal (M9.2): record what a user action did, so it can be undone.

Every action that closes tabs, stashes them, tags pages in bulk or decides a suggestion is
recorded with exactly what it touched. Undo reverses it:

- closed tabs are reopened at their old positions in their window (a new window if that
  one is gone), unloaded so nothing starts playing;
- items a stash received are taken out of it again (the stash goes if it ends up empty);
- tags added in bulk are removed;
- a dismissed/accepted suggestion is forgotten, so it is offered again.

Unloading tabs is not journaled: it loses nothing (the tab stays where it is).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from itertools import groupby
from typing import TYPE_CHECKING

from ..domain.models import Placement
from ..domain.time import Clock, utcnow
from ..storage import Store
from ..storage.action_log import LoggedAction

if TYPE_CHECKING:
    from ..bridge.actions import BrowserActions

UNDO_WINDOW = timedelta(hours=24)


@dataclass(frozen=True, slots=True)
class UndoResult:
    ok: bool
    message: str


def tabs_payload(placements: list[Placement]) -> list[dict]:
    """What is needed to put closed tabs back."""
    return [
        {
            "agent_id": p.agent_id,
            "window_uid": p.window_uid,
            "index": p.index,
            "url": p.url,
            "item_key": p.item_key,
        }
        for p in placements
    ]


class ActionJournal:
    def __init__(self, store: Store, actions: BrowserActions, clock: Clock = utcnow) -> None:
        self._store = store
        self._actions = actions
        self._clock = clock

    def record(
        self,
        kind: str,
        summary: str,
        *,
        closed: Sequence[Placement | dict] = (),
        stash_id: int | None = None,
        stashed_keys: Sequence[str] = (),
        tags: Sequence[tuple[str, str]] = (),
        decision: tuple[str, tuple[str, ...]] | None = None,
    ) -> int | None:
        """Journal an action; returns its id, or None when there is nothing to undo."""
        closed_tabs = [c if isinstance(c, dict) else tabs_payload([c])[0] for c in closed]
        payload = {
            "closed": closed_tabs,
            "stash_id": stash_id,
            "stashed_keys": list(stashed_keys),
            "tags": [list(t) for t in tags],
            "decision": [decision[0], list(decision[1])] if decision else None,
        }
        if not (closed_tabs or stashed_keys or tags or decision):
            return None
        return self._store.action_log.record(kind, summary, payload, self._clock())

    def add_decision(
        self, action_id: int | None, summary: str, decision: tuple[str, tuple[str, ...]]
    ) -> int | None:
        """Attach a suggestion decision to an action already journaled (one Undo for both),
        or journal the decision on its own."""
        if action_id is None:
            return self.record("decide", summary, decision=decision)
        action = self._store.action_log.get(action_id)
        if action is not None:
            payload = {**action.payload, "decision": [decision[0], list(decision[1])]}
            self._store.action_log.update_payload(action_id, payload)
        return action_id

    def recent(self) -> list[LoggedAction]:
        return self._store.action_log.recent(self._clock() - UNDO_WINDOW)

    def can_undo(self, action: LoggedAction) -> bool:
        return not action.undone and self._clock() - action.at <= UNDO_WINDOW

    async def undo(self, action_id: int) -> UndoResult:
        action = self._store.action_log.get(action_id)
        if action is None:
            return UndoResult(False, "Nothing to undo")
        if action.undone:
            return UndoResult(False, "Already undone")
        if not self.can_undo(action):
            return UndoResult(False, "Too old to undo (24 h)")
        p = action.payload
        done: list[str] = []
        problems: list[str] = []
        closed = sorted(p["closed"], key=lambda t: (t["agent_id"], t["window_uid"], t["index"]))
        reopened = 0
        for (agent_id, window_uid), tabs in groupby(
            closed, lambda t: (t["agent_id"], t["window_uid"])
        ):
            tabs = list(tabs)
            outcome = await self._actions.reopen(
                agent_id, window_uid, [t["url"] for t in tabs], [t["index"] for t in tabs]
            )
            if outcome.ok or outcome.queued:
                reopened += len(tabs)
            else:
                problems.append(outcome.error or "browser unavailable")
        if reopened:
            done.append(f"reopened {reopened} tab{'' if reopened == 1 else 's'}")
        if p["stash_id"] is not None and p["stashed_keys"]:
            self._store.stashes.remove(p["stash_id"], p["stashed_keys"])
            self._store.stashes.delete_if_empty(p["stash_id"])
            done.append("took them out of the stash")
        for key, tag in p["tags"]:
            self._store.tags.remove_from_item(key, tag)
        if p["tags"]:
            done.append(f"removed {len(p['tags'])} tag{'' if len(p['tags']) == 1 else 's'}")
        if p["decision"]:
            kind, keys = p["decision"]
            self._store.discovery.undecide(kind, keys)
            done.append("the suggestion is back")
        if problems and not done:
            return UndoResult(False, f"Couldn't undo: {problems[0]}")
        self._store.action_log.mark_undone(action_id, self._clock())
        message = f"Undid “{action.summary}”: " + ", ".join(done) if done else "Undone"
        if problems:
            message += f" (some tabs: {problems[0]})"
        return UndoResult(True, message)
