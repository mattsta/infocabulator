"""Registry of live extension connections; routes commands and awaits their results."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from pydantic import BaseModel

from .protocol import Command, CommandResult

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 5.0


class Sender(Protocol):
    async def send_text(self, data: str) -> None: ...


@dataclass(frozen=True, slots=True)
class Outcome:
    """What happened to a command. ``delivered`` False means the agent is offline."""

    delivered: bool
    ok: bool
    error: str | None = None
    queued: bool = False  # held in the outbox until the browser reconnects
    data: dict[str, str] | None = None

    @classmethod
    def offline(cls) -> Outcome:
        return cls(delivered=False, ok=False, error="browser not connected")

    @classmethod
    def held(cls) -> Outcome:
        return cls(delivered=False, ok=False, queued=True, error="queued until it reconnects")


@dataclass
class AgentConnection:
    agent_id: str
    sender: Sender
    capabilities: frozenset[str] = frozenset()
    version: str = ""  # extension version from its hello (M9.4)
    idle: str = "active"  # active | idle | locked (M9.6)
    idle_reported: bool = False  # the extension has sent its idle state at least once
    focused_at: datetime | None = None  # last snapshot that had a focused window
    _pending: dict[str, asyncio.Future[CommandResult]] = field(default_factory=dict)

    async def send(self, message: BaseModel) -> None:
        await self.sender.send_text(message.model_dump_json())

    async def request(self, command: Command, timeout: float) -> Outcome:
        future: asyncio.Future[CommandResult] = asyncio.get_running_loop().create_future()
        self._pending[command.command_id] = future
        try:
            await self.send(command)
            result = await asyncio.wait_for(future, timeout)
        except TimeoutError:
            return Outcome(delivered=True, ok=False, error="browser did not answer in time")
        finally:
            self._pending.pop(command.command_id, None)
        return Outcome(delivered=True, ok=result.ok, error=result.error, data=result.data)

    def resolve(self, result: CommandResult) -> None:
        future = self._pending.get(result.command_id)
        if future is not None and not future.done():
            future.set_result(result)

    def fail_pending(self) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(TimeoutError())


class AgentHub:
    def __init__(self) -> None:
        self._connections: dict[str, AgentConnection] = {}

    def register(self, connection: AgentConnection) -> None:
        if connection.agent_id in self._connections:
            log.info("agent %s reconnected; replacing old connection", connection.agent_id)
        self._connections[connection.agent_id] = connection

    def unregister(self, connection: AgentConnection) -> None:
        # Only remove if it's still the current one (a reconnect may have replaced it).
        if self._connections.get(connection.agent_id) is connection:
            del self._connections[connection.agent_id]
        connection.fail_pending()

    def is_connected(self, agent_id: str) -> bool:
        return agent_id in self._connections

    def connected_agents(self) -> list[str]:
        return list(self._connections)

    def note_focus(self, agent_id: str, when: datetime) -> None:
        connection = self._connections.get(agent_id)
        if connection is not None:
            connection.focused_at = when

    def current_agent(self) -> str | None:
        """The browser you're most likely using: connected, most recently focused."""
        connections = list(self._connections.values())
        if not connections:
            return None
        focused = [c for c in connections if c.focused_at is not None]
        if focused:
            return max(focused, key=lambda c: c.focused_at).agent_id
        return connections[0].agent_id if len(connections) == 1 else None

    def set_idle(self, agent_id: str, state: str) -> None:
        if (connection := self._connections.get(agent_id)) is not None:
            connection.idle = state
            connection.idle_reported = True

    def is_idle(self, agent_id: str) -> bool:
        connection = self._connections.get(agent_id)
        return connection is not None and connection.idle != "active"

    def version(self, agent_id: str) -> str:
        connection = self._connections.get(agent_id)
        return connection.version if connection else ""

    def capabilities(self, agent_id: str) -> frozenset[str]:
        connection = self._connections.get(agent_id)
        return connection.capabilities if connection else frozenset()

    async def request(
        self, agent_id: str, command: Command, timeout: float = DEFAULT_TIMEOUT
    ) -> Outcome:
        connection = self._connections.get(agent_id)
        if connection is None:
            return Outcome.offline()
        return await connection.request(command, timeout)
