"""JSON API used by the extension sidebar, the dashboard, and scripts."""

from __future__ import annotations

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from .. import __version__
from ..domain.models import ItemStatus
from ..domain.query import SortSpec, parse_query
from ..interchange.archive import Archive
from ..interchange.exporter import build_archive
from ..interchange.importer import ImportMode, ImportReport, import_archive
from ..services.curation import ItemEdit, NotFound
from .deps import container_of, require_owner, require_token
from .schemas import (
    AgentInfoOut,
    AgentOut,
    BulkIn,
    BulkOut,
    CommandIn,
    DeviceOut,
    GroupIn,
    HitOut,
    ItemEditByUrlIn,
    ItemEditIn,
    ItemOut,
    MoveOut,
    OutcomeOut,
    PairIn,
    PairOut,
    RestoreIn,
    SendWindowIn,
    StashEntryOut,
    StashIn,
    StashOut,
    StashReportOut,
    StatusOut,
    SummonIn,
    TabsActionIn,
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
        history=stats.history,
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
    return OutcomeOut.of(outcome)


@router.post("/actions/group")
async def group_tabs(request: Request, body: GroupIn) -> OutcomeOut:
    """Gather the browser's open tabs matching a query into one native tab group."""
    outcome = await container_of(request).actions.group_matching(
        body.agent_id, parse_query(body.query), body.title
    )
    return OutcomeOut.of(outcome)


@router.get("/agents")
def agents(request: Request) -> list[AgentInfoOut]:
    """Every browser that has connected, with machine provenance."""
    c = container_of(request)
    return [
        AgentInfoOut(
            agent_id=a.agent_id,
            display_name=a.display_name,
            machine=a.machine,
            platform=a.platform,
            browser=a.browser,
            remote_addr=a.remote_addr,
            connected=c.hub.is_connected(a.agent_id),
            first_seen_at=a.first_seen_at,
            last_seen_at=a.last_seen_at,
            queued_commands=c.store.outbox.count(a.agent_id),
        )
        for a in c.store.sessions.agents()
    ]


@router.post("/actions/summon")
async def summon(request: Request, body: SummonIn) -> MoveOut:
    """Open an item in ``to_agent`` (resuming videos); optionally close it elsewhere."""
    report = await container_of(request).actions.summon(
        body.item_key, body.to_agent, close_elsewhere=body.close_elsewhere
    )
    return MoveOut.of(report)


@router.post("/actions/send-window")
async def send_window(request: Request, body: SendWindowIn) -> MoveOut:
    report = await container_of(request).actions.send_window(
        body.from_agent, body.window_uid, body.to_agent, close_source=body.close_source
    )
    return MoveOut.of(report)


@router.post("/actions/tabs")
async def tabs_action(request: Request, body: TabsActionIn) -> OutcomeOut:
    """Close or unload tabs in any browser (held until it reconnects if offline)."""
    actions = container_of(request).actions
    if body.op == "close":
        outcome = await actions.close_tabs(body.agent_id, body.tab_uids)
    else:
        outcome = await actions.discard_tabs(body.agent_id, body.tab_uids)
    return OutcomeOut.of(outcome)


@router.post("/actions/stash")
async def stash(request: Request, body: StashIn) -> StashReportOut:
    """Record tabs in a named stash, then close them (M5: close without fear)."""
    declutter = container_of(request).declutter
    if sum(x is not None for x in (body.tab_uids, body.window_uid, body.query)) != 1:
        raise HTTPException(422, "give exactly one of tab_uids, window_uid or query")
    if body.tab_uids is not None:
        report = await declutter.stash_tabs(body.agent_id, body.tab_uids, into=body.into)
    elif body.window_uid is not None:
        report = await declutter.stash_window(body.agent_id, body.window_uid)
    else:
        report = await declutter.stash_matching(body.agent_id, parse_query(body.query), body.into)
    return StashReportOut(
        stash_id=report.stash_id,
        name=report.name,
        stashed=report.stashed,
        closed=OutcomeOut.of(report.closed) if report.closed else None,
    )


@router.get("/stashes")
def stashes(request: Request) -> list[StashOut]:
    return [_stash_out(s) for s in container_of(request).store.stashes.all()]


@router.post("/stashes/{stash_id}/restore")
async def restore_stash(request: Request, stash_id: int, body: RestoreIn) -> OutcomeOut:
    declutter = container_of(request).declutter
    if body.item_key:
        outcome = await declutter.restore_item(stash_id, body.item_key, body.to_agent)
    else:
        outcome = await declutter.restore(stash_id, body.to_agent, keep=body.keep)
    return OutcomeOut.of(outcome)


@router.delete("/stashes/{stash_id}")
def delete_stash(request: Request, stash_id: int) -> dict[str, bool]:
    """Forget a stash (its items stay in the library)."""
    return {"deleted": container_of(request).store.stashes.delete(stash_id)}


@router.post("/actions/unload")
async def unload_matching(request: Request, body: BulkIn) -> BulkOut:
    n, outcome = await container_of(request).declutter.unload_matching(
        body.agent_id, parse_query(body.query)
    )
    return BulkOut(tabs=n, outcome=OutcomeOut.of(outcome))


@router.post("/actions/gather")
async def gather_matching(request: Request, body: BulkIn) -> BulkOut:
    n, outcome = await container_of(request).declutter.gather_matching(
        body.agent_id, parse_query(body.query), body.name
    )
    return BulkOut(tabs=n, outcome=OutcomeOut.of(outcome))


@router.delete("/windows/{agent_id}/{window_uid}")
def forget_window(request: Request, agent_id: str, window_uid: str) -> dict[str, bool]:
    """Forget a *closed* window's layout."""
    return {"forgotten": container_of(request).declutter.forget_window(agent_id, window_uid)}


def _stash_out(s) -> StashOut:
    return StashOut(
        id=s.id,
        name=s.name,
        purpose=s.purpose,
        source=s.source,
        created_at=s.created_at,
        updated_at=s.updated_at,
        entries=[
            StashEntryOut(item_key=e.item_key, url=e.url, pinned=e.pinned, stashed_at=e.stashed_at)
            for e in s.entries
        ],
    )


@router.get("/devices", dependencies=[Depends(require_owner)])
def devices(request: Request) -> list[DeviceOut]:
    return [
        DeviceOut(
            name=d.name,
            created_at=d.created_at,
            last_used_at=d.last_used_at,
            revoked_at=d.revoked_at,
        )
        for d in container_of(request).store.devices.all()
    ]


@router.post("/devices", dependencies=[Depends(require_owner)])
def pair_device(request: Request, body: PairIn) -> PairOut:
    """Issue a device token. It is returned once and stored only as a hash."""
    try:
        token = container_of(request).auth.pair(body.name)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except sqlite3.IntegrityError:
        raise HTTPException(409, f"a device named {body.name!r} already exists") from None
    return PairOut(name=" ".join(body.name.split()), token=token)


@router.delete("/devices/{name}", dependencies=[Depends(require_owner)])
def revoke_device(request: Request, name: str) -> dict[str, bool]:
    return {"revoked": container_of(request).auth.revoke(name)}


@router.get("/prefs")
def prefs(request: Request) -> dict:
    """Display preferences shared with the extension's pages (M9.12)."""
    return {"theme": container_of(request).store.meta.get("theme") or "original"}


@router.get("/doctor")
def doctor(request: Request) -> dict:
    """The health checks (M9.4) — what `infocab doctor` prints."""
    health = container_of(request).health
    checks = health.checks()
    return {
        "version": __version__,
        "status": health.worst(checks),
        "checks": [
            {"name": c.name, "status": c.status, "detail": c.detail, "fix": c.fix} for c in checks
        ],
    }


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
    return OutcomeOut.of(outcome)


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
