"""Server-rendered dashboard.

Plain HTML forms (POST → redirect → GET). The only script is ``static/keys.js``, a
progressive enhancement that maps single keys to buttons marked ``data-key``;
everything works without it (ADR-0001).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from ..auth import COOKIE_NAME
from ..bridge.actions import TAB_GROUPS
from ..domain.models import ItemStatus
from ..domain.query import Sort, parse_query
from ..domain.tags import InvalidTagPath
from ..services.curation import ItemEdit, NotFound
from .deps import container_of, is_authorized

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
router = APIRouter(prefix="/ui", include_in_schema=False)

STATUSES = [s.value for s in ItemStatus]
SORTS = [s.value for s in Sort]


def format_duration(seconds: int | None) -> str:
    if not seconds:
        return ""
    h, rest = divmod(int(seconds), 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def site_of(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def safe_href(url: str) -> str:
    """Only http(s) links are clickable — never javascript:/data: from arbitrary tabs."""
    return url if urlsplit(url).scheme in ("http", "https") else "#"


def query_url(path: str, **params: Any) -> str:
    clean = {k: v for k, v in params.items() if v not in (None, "")}
    return f"{path}?{urlencode(clean)}" if clean else path


templates.env.filters["duration"] = format_duration
templates.env.filters["href"] = safe_href
templates.env.filters["site"] = site_of
templates.env.globals["query_url"] = query_url


# --- helpers --------------------------------------------------------------------------


def _locked(request: Request) -> Response:
    return templates.TemplateResponse(request, "locked.html", status_code=401)


def _page(request: Request, template: str, **context: Any) -> Response:
    c = container_of(request)
    connected = c.hub.connected_agents()
    return templates.TemplateResponse(
        request,
        template,
        {
            "stats": c.overview.stats(),
            "connected": set(connected),
            "group_agents": [a for a in connected if TAB_GROUPS in c.hub.capabilities(a)],
            "views": c.store.views.all(),
            "msg": request.query_params.get("msg", ""),
            "statuses": STATUSES,
            "sorts": SORTS,
            **context,
        },
    )


def _back(target: str, msg: str = "") -> RedirectResponse:
    target = target if target.startswith("/ui") else "/ui"
    if msg:
        target += ("&" if "?" in target else "?") + urlencode({"msg": msg})
    return RedirectResponse(target, status_code=303)


def _tags(raw: str) -> tuple[str, ...]:
    return tuple(t for t in (part.strip().lstrip("#") for part in raw.split(",")) if t)


# --- pages ----------------------------------------------------------------------------


@router.get("/login")
def login(request: Request, token: str = "") -> Response:
    if not container_of(request).auth.check(token):
        return _locked(request)
    response = RedirectResponse("/ui", status_code=303)
    response.set_cookie(
        COOKIE_NAME, token, httponly=True, samesite="strict", max_age=60 * 60 * 24 * 365
    )
    return response


@router.get("", response_class=HTMLResponse)
def library(request: Request, q: str = "", sort: str = "") -> Response:
    if not is_authorized(request):
        return _locked(request)
    query = parse_query(q).with_sort(Sort(sort) if sort in SORTS else None)
    return _page(
        request,
        "library.html",
        q=q,
        sort=sort,
        query=query,
        hits=container_of(request).search.run(query, limit=300),
    )


@router.get("/item", response_class=HTMLResponse)
def item_page(request: Request, key: str) -> Response:
    if not is_authorized(request):
        return _locked(request)
    hit = container_of(request).search.get(key)
    if hit is None:
        return _back("/ui", f"No item {key}")
    return _page(request, "item.html", hit=hit, item=hit.item)


@router.post("/item")
def item_save(
    request: Request,
    key: str = Form(...),
    status: str = Form(""),
    priority: str = Form(""),
    notes: str | None = Form(None),
    title: str | None = Form(None),
    add_tags: str = Form(""),
    remove_tag: str = Form(""),
    back: str = Form(""),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    edit = ItemEdit(
        status=ItemStatus(status) if status in STATUSES else None,
        priority=int(priority) if priority.isdigit() else None,
        notes=notes,
        title=title,
        add_tags=_tags(add_tags),
        remove_tags=(remove_tag,) if remove_tag else (),
    )
    target = back or query_url("/ui/item", key=key)
    try:
        container_of(request).curation.edit_item(key, edit)
    except NotFound:
        return _back("/ui", f"No item {key}")
    except (ValueError, InvalidTagPath) as exc:
        return _back(target, f"Not saved: {exc}")
    return _back(target, "Saved")


@router.get("/triage", response_class=HTMLResponse)
def triage(request: Request, skip: str = "") -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    state = c.triage.next(frozenset(k for k in skip.split(",") if k))
    hit = c.search.get(state.item.key) if state.item else None
    return _page(request, "triage.html", hit=hit, remaining=state.remaining, skip=skip)


@router.post("/triage")
def triage_act(
    request: Request,
    key: str = Form(...),
    action: str = Form(...),
    add_tags: str = Form(""),
    skip: str = Form(""),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    if action == "skip":
        skip = ",".join(filter(None, [*skip.split(","), key]))
        return _back(query_url("/ui/triage", skip=skip))
    edit = ItemEdit(
        status=ItemStatus(action) if action in STATUSES else None,
        priority=int(action[1:]) if action in ("p0", "p1", "p2", "p3") else None,
        add_tags=_tags(add_tags),
    )
    try:
        container_of(request).curation.edit_item(key, edit)
    except (NotFound, ValueError, InvalidTagPath) as exc:
        return _back(query_url("/ui/triage", skip=skip), f"Not saved: {exc}")
    return _back(query_url("/ui/triage", skip=skip))


@router.get("/tags", response_class=HTMLResponse)
def tags_page(request: Request) -> Response:
    if not is_authorized(request):
        return _locked(request)
    return _page(request, "tags.html", tags=container_of(request).store.tags.tree())


@router.post("/tags/rename")
def tag_rename(request: Request, old: str = Form(...), new: str = Form(...)) -> Response:
    if not is_authorized(request):
        return _locked(request)
    try:
        n = container_of(request).curation.rename_tag(old, new)
    except (ValueError, InvalidTagPath) as exc:
        return _back("/ui/tags", f"Not renamed: {exc}")
    return _back("/ui/tags", f"Renamed #{old} → #{new} ({n} items)")


@router.post("/tags/delete")
def tag_delete(request: Request, path: str = Form(...)) -> Response:
    if not is_authorized(request):
        return _locked(request)
    n = container_of(request).curation.delete_tag(path)
    return _back("/ui/tags", f"Deleted #{path} and everything below it ({n} items untagged)")


@router.post("/group")
async def group(
    request: Request,
    agent_id: str = Form(...),
    query: str = Form(...),
    title: str = Form(...),
    back: str = Form("/ui"),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    outcome = await container_of(request).actions.group_matching(
        agent_id, parse_query(query), title
    )
    msg = f"Grouped as “{title}” in the browser" if outcome.ok else f"Not done: {outcome.error}"
    return _back(back, msg)


@router.post("/views")
def view_save(
    request: Request, name: str = Form(...), query: str = Form(""), description: str = Form("")
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    try:
        view = container_of(request).curation.save_view(name, query, description)
    except ValueError as exc:
        return _back(query_url("/ui", q=query), f"Not saved: {exc}")
    return _back(query_url("/ui", q=view.query), f"Saved view “{view.name}”")


@router.post("/views/delete")
def view_delete(request: Request, name: str = Form(...)) -> Response:
    if not is_authorized(request):
        return _locked(request)
    container_of(request).curation.delete_view(name)
    return _back("/ui", f"Deleted view “{name}”")


@router.get("/sessions", response_class=HTMLResponse)
def sessions(request: Request, closed: bool = False) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    return _page(
        request, "sessions.html", agents=c.overview.hierarchy(include_closed=closed), closed=closed
    )


@router.post("/windows/name")
async def window_name(
    request: Request,
    agent_id: str = Form(...),
    window_uid: str = Form(...),
    name: str = Form(""),
    purpose: str = Form(""),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    try:
        c.curation.name_window(agent_id, window_uid, name, purpose)
    except NotFound:
        return _back("/ui/sessions", "No such window")
    outcome = await c.actions.show_window_name(agent_id, window_uid)
    note = "" if outcome.ok else f" (title bar not updated: {outcome.error})"
    return _back("/ui/sessions", f"Window named “{name}”{note}")


@router.get("/cleanup", response_class=HTMLResponse)
def cleanup(request: Request) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    return _page(
        request,
        "cleanup.html",
        duplicates=c.search.duplicates(),
        unavailable=c.search.unavailable(),
    )


@router.post("/jump")
async def jump(
    request: Request,
    agent_id: str = Form(...),
    tab_uid: str = Form(...),
    back: str = Form("/ui"),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    outcome = await container_of(request).actions.focus_tab(agent_id, tab_uid)
    return _back(back, "" if outcome.ok else f"Could not focus tab: {outcome.error}")
