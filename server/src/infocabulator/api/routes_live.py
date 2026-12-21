"""Live dashboard (M9.9): server-sent events for what changes while a page is open.

One stream per open dashboard tab. Every ``TICK`` seconds the server reads cheap state and
sends only what changed: ``status`` (header counts), ``reading`` (unloaded-tab reading
progress), ``topics`` (a new topic run). EventSource reconnects by itself.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse

from .deps import container_of, is_authorized

router = APIRouter(prefix="/ui")
TICK = 2.0
KEEPALIVE = 15.0


def snapshot(c) -> dict[str, object]:
    stats = c.overview.stats()
    run = c.store.topics.latest()
    return {
        "status": {
            "open": stats.items,
            "tabs": stats.open_tabs,
            "history": stats.history,
            "jobs": stats.pending_jobs,
            "browsers": len(c.hub.connected_agents()),
        },
        "reading": {
            agent: {"done": j.done, "total": j.total, "failed": j.failed, "finished": j.finished}
            for agent, j in c.actions.reading.items()
        },
        "topics": {"run": run.id if run else None},
    }


async def stream(request: Request, c) -> AsyncIterator[str]:
    sent: dict[str, object] = {}
    quiet = 0.0
    while not await request.is_disconnected():
        current = snapshot(c)
        for name, value in current.items():
            if sent.get(name) != value:
                sent[name] = value
                yield f"event: {name}\ndata: {json.dumps(value)}\n\n"
                quiet = 0.0
        if quiet >= KEEPALIVE:
            yield ": keep-alive\n\n"
            quiet = 0.0
        await asyncio.sleep(TICK)
        quiet += TICK


@router.get("/events")
async def events(request: Request) -> Response:
    if not is_authorized(request):
        return Response(status_code=401)
    return StreamingResponse(
        stream(request, container_of(request)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
