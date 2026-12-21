"""WebSocket endpoint for the browser extension (docs/protocol.md)."""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from .. import __version__
from ..bridge.hub import AgentConnection
from ..bridge.protocol import (
    PROTOCOL_VERSION,
    CommandResult,
    ErrorMessage,
    Hello,
    IdleState,
    PageCapture,
    PageMeta,
    ReadProgress,
    Snapshot,
    Transcript,
    Welcome,
    client_message,
)
from ..domain.models import Agent
from ..services.ingest import (
    MAX_PDF_BYTES,
    Capture,
    IngestError,
    Source,
    decode_bytes,
    decode_html,
    pdf_text,
)
from ..services.playback import PageObservation

log = logging.getLogger(__name__)
router = APIRouter()

POLICY_VIOLATION = 1008
_background: set[asyncio.Task] = set()


@router.websocket("/ws")
async def agent_socket(websocket: WebSocket, token: str = "") -> None:
    container = websocket.app.state.container
    client_host = websocket.client.host if websocket.client else None
    if container.auth.authenticate(token, client_host) is None:
        await websocket.close(code=POLICY_VIOLATION, reason="invalid token")
        return
    await websocket.accept()

    try:
        hello = client_message.validate_json(await websocket.receive_text())
    except (ValidationError, WebSocketDisconnect) as exc:
        log.warning("bad handshake: %s", exc)
        await _close_with_error(websocket, "first message must be a valid hello")
        return
    if not isinstance(hello, Hello) or hello.protocol != PROTOCOL_VERSION:
        await _close_with_error(
            websocket, f"expected hello with protocol {PROTOCOL_VERSION}; update the extension"
        )
        return

    connection = AgentConnection(
        hello.agent_id, websocket, frozenset(hello.capabilities), version=hello.version
    )
    container.hub.register(connection)
    await connection.send(Welcome(server_version=__version__, instance_id=container.instance_id))
    log.info("agent %s connected (%s) %s", hello.agent_id, hello.browser, hello.capabilities)
    first_snapshot = True

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                message = client_message.validate_json(raw)
            except ValidationError as exc:
                await connection.send(ErrorMessage(message=f"invalid message: {exc.errors()[:3]}"))
                continue
            match message:
                case Snapshot():
                    agent = Agent(
                        agent_id=hello.agent_id,
                        last_seen_at=container.clock(),
                        label=hello.label,
                        browser=hello.browser,
                        machine=hello.machine.strip(),
                        platform=hello.platform,
                        remote_addr=client_host or "",
                    )
                    observed = message.to_observed()
                    report = container.sync.apply_snapshot(agent, observed)
                    container.attention.observe(hello.agent_id, observed)
                    if any(w.focused for w in observed):
                        container.hub.note_focus(hello.agent_id, container.clock())
                    log.info("snapshot from %s: %s", hello.agent_id, report)
                    if first_snapshot:
                        first_snapshot = False
                        # Must not be awaited here: replies arrive through this very loop.
                        _spawn(container.actions.on_agent_ready(hello.agent_id))
                case PageMeta():
                    container.playback.observe(
                        PageObservation(
                            url=message.url,
                            title=message.title,
                            channel=message.channel,
                            published_at=message.published_at,
                            duration_sec=message.duration_sec,
                            position_sec=message.position_sec,
                            playback_rate=message.playback_rate,
                            paused=message.paused,
                            agent_id=hello.agent_id,
                            scroll_fraction=message.scroll_fraction,
                        )
                    )
                    if message.description:
                        container.ingest.submit(
                            Capture(
                                url=message.url,
                                source=Source.YOUTUBE,
                                text=message.description,
                                title=message.title,
                            )
                        )
                case PageCapture():
                    try:
                        if message.pdf_gz:
                            text, pdf_title = await asyncio.to_thread(
                                pdf_text, decode_bytes(message.pdf_gz, MAX_PDF_BYTES)
                            )
                            capture = Capture(
                                url=message.url,
                                source=Source.PDF,
                                text=text,
                                title=pdf_title or message.title,
                            )
                        elif message.html_gz:
                            capture = Capture(
                                url=message.url,
                                source=Source.PAGE,
                                html=decode_html(message.html_gz),
                                title=message.title,
                                language=message.language,
                            )
                        else:
                            continue
                    except IngestError as exc:
                        log.warning("bad capture for %s: %s", message.url, exc)
                        continue
                    container.ingest.submit(capture)
                case Transcript():
                    container.ingest.submit(
                        Capture(
                            url=message.url,
                            source=Source.TRANSCRIPT,
                            text=message.text,
                            language=message.language,
                        )
                    )
                case ReadProgress():
                    container.actions.note_read_progress(
                        hello.agent_id,
                        message.done,
                        message.total,
                        message.failed,
                        message.finished,
                    )
                case IdleState():
                    container.hub.set_idle(hello.agent_id, message.state)
                case CommandResult():
                    connection.resolve(message)
                    if not message.ok:
                        log.warning("command %s failed: %s", message.command_id, message.error)
                case _:
                    pass
    except WebSocketDisconnect:
        pass
    finally:
        container.hub.unregister(connection)
        container.attention.disconnect(hello.agent_id)
        log.info("agent %s disconnected", hello.agent_id)


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)


async def _close_with_error(websocket: WebSocket, message: str) -> None:
    try:
        await websocket.send_text(ErrorMessage(message=message).model_dump_json())
        await websocket.close(code=POLICY_VIOLATION)
    except (WebSocketDisconnect, RuntimeError):
        pass
