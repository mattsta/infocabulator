"""JSON API used by the extension sidebar, the dashboard, and scripts."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from .. import __version__
from ..domain.models import ItemStatus
from ..domain.query import SortSpec, parse_query
from ..interchange.archive import Archive
from ..interchange.exporter import build_archive
from ..interchange.importer import ImportMode, ImportReport, import_archive
from ..services.curation import ItemEdit, NotFound
from .deps import container_of, require_token
from .schemas import (
    AgentOut,
    CommandIn,
    GroupIn,
    HitOut,
    ItemEditByUrlIn,
    ItemEditIn,
    ItemOut,
    OutcomeOut,
    StatusOut,
    TagOut,
    TagRenameIn,
    ViewIn,
    ViewOut,
    WindowNameIn,
)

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
    sort: str | None = None,
) -> list[HitOut]:
    """``q`` uses the query language (terms, #tag, is:, kind:, site:, p:, sort:).

    ``sort`` overrides any sort in ``q``: a field, optionally signed (``-added``).
    """
    hits = container_of(request).search.search(q, limit, sort=SortSpec.parse(sort))
    return [HitOut.of(hit) for hit in hits]


@router.post("/items/by-url")
def edit_item_by_url(request: Request, body: ItemEditByUrlIn) -> ItemOut:
    item = container_of(request).curation.edit_by_url(body.url, _edit(body))
    return ItemOut.of(item)


@router.get("/items/{key:path}")
def get_item(request: Request, key: str) -> HitOut:
    hit = container_of(request).search.get(key)
    if hit is None:
        raise HTTPException(404, f"no item {key!r}")
    return HitOut.of(hit)


@router.patch("/items/{key:path}")
def edit_item(request: Request, key: str, body: ItemEditIn) -> HitOut:
    c = container_of(request)
    try:
        c.curation.edit_item(key, _edit(body))
    except NotFound:
        raise HTTPException(404, f"no item {key!r}") from None
    return HitOut.of(c.search.get(key))


def _edit(body: ItemEditIn) -> ItemEdit:
    return ItemEdit(
        status=ItemStatus(body.status) if body.status else None,
        priority=body.priority,
        notes=body.notes,
        title=body.title,
        add_tags=tuple(body.add_tags),
        remove_tags=tuple(body.remove_tags),
    )


@router.get("/tags")
def tags(request: Request, top: Annotated[int | None, Query(ge=1, le=200)] = None) -> list[TagOut]:
    """All tags (path order) with usage counts, or the ``top`` most used."""
    store = container_of(request).store
    nodes = store.tags.tree()
    if top:
        wanted = store.tags.most_used(top)
        by_path = {n.path: n for n in nodes}
        nodes = [by_path[p] for p in wanted if p in by_path]
    return [
        TagOut(
            path=n.path, direct=n.direct, total=n.total, color=n.color, description=n.description
        )
        for n in nodes
    ]


@router.post("/tags/rename")
def rename_tag(request: Request, body: TagRenameIn) -> dict[str, int]:
    try:
        return {"items": container_of(request).curation.rename_tag(body.old, body.new)}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.delete("/tags/{path:path}")
def delete_tag(request: Request, path: str) -> dict[str, int]:
    return {"items": container_of(request).curation.delete_tag(path)}


@router.get("/views")
def views(request: Request) -> list[ViewOut]:
    return [
        ViewOut(name=v.name, query=v.query, description=v.description)
        for v in container_of(request).store.views.all()
    ]


@router.post("/views")
def save_view(request: Request, body: ViewIn) -> ViewOut:
    try:
        view = container_of(request).curation.save_view(body.name, body.query, body.description)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return ViewOut(name=view.name, query=view.query, description=view.description)


@router.delete("/views/{name}")
def delete_view(request: Request, name: str) -> dict[str, bool]:
    return {"deleted": container_of(request).curation.delete_view(name)}


@router.post("/windows/name")
async def name_window(request: Request, body: WindowNameIn) -> OutcomeOut:
    """Name a window; if it's open in a connected browser, its title bar shows the name."""
    c = container_of(request)
    try:
        c.curation.name_window(body.agent_id, body.window_uid, body.name, body.purpose)
    except NotFound:
        raise HTTPException(404, "no such window") from None
    outcome = await c.actions.show_window_name(body.agent_id, body.window_uid)
    return OutcomeOut(delivered=outcome.delivered, ok=outcome.ok, error=outcome.error)


@router.post("/actions/group")
async def group_tabs(request: Request, body: GroupIn) -> OutcomeOut:
    """Gather the browser's open tabs matching a query into one native tab group."""
    outcome = await container_of(request).actions.group_matching(
        body.agent_id, parse_query(body.query), body.title
    )
    return OutcomeOut(delivered=outcome.delivered, ok=outcome.ok, error=outcome.error)


@router.get("/sessions")
def sessions(request: Request, include_closed: bool = False) -> list[AgentOut]:
    c = container_of(request)
    return [
        AgentOut.of(entry, c.hub.is_connected(entry.agent.agent_id))
        for entry in c.overview.hierarchy(include_closed=include_closed)
    ]


@router.post("/commands")
async def send_command(request: Request, body: CommandIn) -> OutcomeOut:
    actions = container_of(request).actions
    if body.op == "activate":
        if not body.tab_uid:
            raise HTTPException(422, "activate requires tab_uid")
        outcome = await actions.focus_tab(body.agent_id, body.tab_uid)
    else:
        if not body.url:
            raise HTTPException(422, "open requires url")
        outcome = await actions.open_url(body.agent_id, body.url)
    return OutcomeOut(delivered=outcome.delivered, ok=outcome.ok, error=outcome.error)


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
