"""JSON API used by the extension sidebar, the dashboard, and scripts."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from .. import __version__
from ..bridge.protocol import Command
from ..interchange.archive import Archive
from ..interchange.exporter import build_archive
from ..interchange.importer import ImportMode, ImportReport, import_archive
from .deps import container_of, require_token
from .schemas import AgentOut, CommandIn, CommandOut, HitOut, StatusOut

public = APIRouter(prefix="/api")
router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])


@public.get("/health")
def health(request: Request) -> dict[str, str | bool]:
    return {"ok": True, "version": __version__, "instance_id": container_of(request).instance_id}


@router.get("/status")
def status(request: Request) -> StatusOut:
    c = container_of(request)
    stats = c.overview.stats()
    return StatusOut(
        version=__version__,
        instance_id=c.instance_id,
        items=stats.items,
        open_tabs=stats.open_tabs,
        pending_jobs=stats.pending_jobs,
        by_resolution=stats.by_resolution,
        connected_agents=c.hub.connected_agents(),
    )


@router.get("/search")
def search(
    request: Request,
    q: str = "",
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> list[HitOut]:
    return [HitOut.of(hit) for hit in container_of(request).search.search(q, limit)]


@router.get("/items/{key:path}")
def get_item(request: Request, key: str) -> HitOut:
    hit = container_of(request).search.get(key)
    if hit is None:
        raise HTTPException(404, f"no item {key!r}")
    return HitOut.of(hit)


@router.get("/sessions")
def sessions(request: Request, include_closed: bool = False) -> list[AgentOut]:
    c = container_of(request)
    return [
        AgentOut.of(entry, c.hub.is_connected(entry.agent.agent_id))
        for entry in c.overview.hierarchy(include_closed=include_closed)
    ]


@router.post("/commands")
async def send_command(request: Request, body: CommandIn) -> CommandOut:
    if body.op == "activate" and not body.tab_uid:
        raise HTTPException(422, "activate requires tab_uid")
    if body.op == "open" and not body.url:
        raise HTTPException(422, "open requires url")
    command = Command(op=body.op, tab_uid=body.tab_uid, url=body.url)
    delivered = await container_of(request).hub.send_command(body.agent_id, command)
    return CommandOut(delivered=delivered, command_id=command.command_id)


@router.get("/export")
def export(request: Request) -> Archive:
    return build_archive(container_of(request).store)


@router.post("/import")
def import_(request: Request, archive: Archive, mode: ImportMode = ImportMode.MERGE) -> dict:
    report: ImportReport = import_archive(container_of(request).store, archive, mode)
    return {
        "items_created": report.items_created,
        "items_merged": report.items_merged,
        "tags": report.tags,
        "windows": report.windows,
        "tabs": report.tabs,
    }
