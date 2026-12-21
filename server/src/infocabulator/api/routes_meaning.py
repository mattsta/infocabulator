"""The Meaning screens (M8.2): map, structure, compare, model.

All computation is in ``services/meaning.py``; these routes render pages and HTML
fragments. The only browser code is ``static/meaning.js`` (draws the map, swaps fragments).
"""

from __future__ import annotations

import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from ..bridge.actions import TAB_GROUPS
from ..services.topics import Params
from .deps import container_of, is_authorized
from .routes_ui import _back, _background_jobs, _locked, _page, _tag_all, templates

router = APIRouter(prefix="/ui/meaning")


def _hits(c, keys) -> dict:
    items = c.store.items.get_many(list(keys))
    return {h.item.key: h for h in c.search.hydrate(list(items.values()))}


def _fragment(request: Request, template: str, **context) -> HTMLResponse:
    return templates.TemplateResponse(request, template, context)


@router.get("", response_class=HTMLResponse)
def meaning_map(request: Request) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    m = c.meaning.map()
    data = {
        "points": [
            {
                "k": p.key,
                "x": p.x,
                "y": p.y,
                "t": p.title,
                "s": p.site,
                "g": p.groups,
                "a": p.age_days,
                "n": p.sections,
                "m": len(p.topics),
            }
            for p in m.points
        ],
        "groups": {
            mode: [{"id": g.id, "label": g.label, "n": g.count} for g in gs]
            for mode, gs in m.groups.items()
        },
        "labels": [{"name": t.name, "x": t.x, "y": t.y, "n": t.size} for t in m.labels],
    }
    return _page(
        request,
        "meaning.html",
        tab="map",
        meaning_map=m,
        topic_names={g.id: g.label for g in m.groups["topic"]},
        data_json=json.dumps(data, ensure_ascii=False).replace("</", "<\\/"),
        coverage=c.meaning.coverage(),
        run=c.store.topics.latest(),
        enabled=c.meaning.enabled,
        hits=_hits(c, [p.key for p in m.points]),
    )


@router.get("/page", response_class=HTMLResponse)
def meaning_page(request: Request, key: str) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    detail = c.meaning.page(key)
    keys = [key, *(n.key for n in detail.neighbours)] if detail else [key]
    return _fragment(request, "meaning_page.html", detail=detail, key=key, hits=_hits(c, keys))


@router.get("/similar")
def meaning_similar(request: Request, key: str) -> Response:
    if not is_authorized(request):
        return JSONResponse({"error": "not signed in"}, status_code=401)
    return JSONResponse(container_of(request).meaning.similarities(key))


@router.post("/selection", response_class=HTMLResponse)
async def meaning_selection(request: Request) -> Response:
    if not is_authorized(request):
        return _locked(request)
    form = await request.form()
    keys = [k for k in form.getlist("key") if isinstance(k, str)]
    c = container_of(request)
    hits = _hits(c, keys)
    return _fragment(
        request,
        "meaning_selection.html",
        keys=[k for k in keys if k in hits],
        hits=hits,
        group_agents=[a for a in c.hub.connected_agents() if TAB_GROUPS in c.hub.capabilities(a)],
    )


@router.get("/query")
def meaning_query(request: Request, q: str = "") -> Response:
    if not is_authorized(request):
        return JSONResponse({"error": "not signed in"}, status_code=401)
    c = container_of(request)
    placed = c.meaning.place_query(q)
    hits = _hits(c, [k for k, _, _ in placed.hits])
    html = templates.get_template("meaning_hits.html").render(
        placed=placed, hits=hits, query_url=templates.env.globals["query_url"]
    )
    return JSONResponse(
        {
            "x": placed.x,
            "y": placed.y,
            "hits": [{"k": k, "score": s, "section": sec} for k, s, sec in placed.hits],
            "html": html,
            "unavailable": c.search.semantic.unavailable if c.search.semantic else None,
        }
    )


@router.post("/act")
async def meaning_act(
    request: Request,
    action: Annotated[str, Form()],
    label: Annotated[str, Form()] = "",
    agent_id: Annotated[str, Form()] = "",
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    form = await request.form()
    keys = [k for k in form.getlist("key") if isinstance(k, str)]
    c = container_of(request)
    name = label.strip()
    if not keys:
        return _back("/ui/meaning", "Nothing selected")
    if action == "tag":
        if not name:
            return _back("/ui/meaning", "Give the tag a name")
        n, added = _tag_all(c, keys, name)
        undo = c.journal.record("tag", f"Tagged {n} pages #{name}", tags=added)
        return _back("/ui/meaning", f"Tagged {n} pages #{name}", undo)
    if action == "group":
        outcome = await c.actions.group_items(agent_id, keys, name or "group")
        return _back(
            "/ui/meaning",
            f"Grouped as “{name or 'group'}”" if outcome.ok else f"Not grouped: {outcome.error}",
        )
    if action == "stash":
        n = await c.declutter.stash_items(keys, name or "From the map")
        return _back(
            "/ui/meaning",
            f"Stashed {n} open tab(s) in “{name or 'From the map'}”",
            c.declutter.last_action,
        )
    return _back("/ui/meaning", f"Unknown action {action}")


@router.post("/rearrange")
async def meaning_rearrange(request: Request) -> Response:
    if not is_authorized(request):
        return _locked(request)
    n = await asyncio.to_thread(container_of(request).meaning.rearrange)
    return _back("/ui/meaning", f"Re-arranged {n} pages (aligned to the previous map)")


@router.get("/structure", response_class=HTMLResponse)
def meaning_structure(request: Request, by: str = "tag") -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    by = by if by in ("tag", "site", "age") else "tag"
    outliers = c.meaning.outliers()
    bridges = c.meaning.bridges()
    run = c.store.topics.latest()
    keys = {o.key for o in outliers} | {o.nearest for o in outliers if o.nearest}
    keys |= {b.key for b in bridges}
    return _page(
        request,
        "meaning_structure.html",
        tab="structure",
        table=c.meaning.crosstab(by),
        outliers=outliers,
        bridges=bridges,
        names={t.cluster: t.title for t in run.topics} if run else {},
        hits=_hits(c, keys),
        enabled=c.meaning.enabled,
    )


@router.get("/compare", response_class=HTMLResponse)
def meaning_compare(request: Request, a: str = "", b: str = "") -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    comparison = c.meaning.compare(a, b) if a and b else None
    return _page(
        request,
        "meaning_compare.html",
        tab="compare",
        a=a,
        b=b,
        comparison=comparison,
        hits=_hits(
            c,
            [k for k in (a, b) if k]
            + (
                list(comparison.near_both + comparison.near_a + comparison.near_b)
                if comparison
                else []
            ),
        ),
        choices=_hits(c, c.store.active.keys()),
    )


@router.get("/model", response_class=HTMLResponse)
def meaning_model(request: Request) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    diagnostics = c.meaning.diagnostics()
    keys = {k for d in diagnostics for k, _, _ in d.near_misses}
    return _page(
        request,
        "meaning_model.html",
        tab="model",
        coverage=c.meaning.coverage(),
        run=c.store.topics.latest(),
        diagnostics=diagnostics,
        hits=_hits(c, keys),
        profile=c.embedder.profile_name if c.embedder else None,
        backfill=c.backfill,
        topics_running=c.topics.running,
        topics_error=c.topics.last_error,
        defaults=Params(),
    )


@router.post("/model/run")
async def meaning_model_run(
    request: Request,
    reducer: Annotated[str, Form()] = "umap",
    min_cluster_size: Annotated[int, Form()] = 0,
    min_samples: Annotated[int, Form()] = 1,
    dims: Annotated[int, Form()] = 10,
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    params = Params(
        dims=max(2, min(dims, 50)),
        min_cluster_size=max(0, min_cluster_size),
        min_samples=max(1, min_samples),
        reducer=reducer if reducer in ("umap", "pca") else "umap",
    )
    if not c.topics.running:
        task = asyncio.create_task(asyncio.to_thread(c.topics.compute, params))
        _background_jobs.add(task)
        task.add_done_callback(_background_jobs.discard)
        await asyncio.sleep(0)
    return _back("/ui/meaning/model", "Finding topics with these settings — refreshes when done")
