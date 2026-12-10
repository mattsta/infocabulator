"""Registry of live extension connections; routes commands to the right browser."""

from __future__ import annotations

import logging
from typing import Protocol

from pydantic import BaseModel

from .protocol import Command

log = logging.getLogger(__name__)


class Sender(Protocol):
    async def send_text(self, data: str) -> None: ...


class AgentConnection:
    def __init__(self, agent_id: str, sender: Sender) -> None:
        self.agent_id = agent_id
        self._sender = sender

    async def send(self, message: BaseModel) -> None:
        await self._sender.send_text(message.model_dump_json())


class AgentHub:
    def __init__(self) -> None:
        self._connections: dict[str, AgentConnection] = {}

    def register(self, connection: AgentConnection) -> None:
        previous = self._connections.get(connection.agent_id)
        if previous is not None:
            log.info("agent %s reconnected; replacing old connection", connection.agent_id)
        self._connections[connection.agent_id] = connection

    def unregister(self, connection: AgentConnection) -> None:
        # Only remove if it's still the current one (a reconnect may have replaced it).
        if self._connections.get(connection.agent_id) is connection:
            del self._connections[connection.agent_id]

    def is_connected(self, agent_id: str) -> bool:
        return agent_id in self._connections

    def connected_agents(self) -> list[str]:
        return list(self._connections)

    async def send_command(self, agent_id: str, command: Command) -> bool:
        connection = self._connections.get(agent_id)
        if connection is None:
            return False
        await connection.send(command)
        return True
