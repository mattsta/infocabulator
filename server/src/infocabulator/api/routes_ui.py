"""Server-rendered dashboard.

Plain HTML forms (POST → redirect → GET). The only script is ``static/keys.js``, a
progressive enhancement that maps single keys to buttons marked ``data-key``;
everything works without it (ADR-0001).
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from ..auth import COOKIE_NAME
from ..bridge.actions import TAB_GROUPS
from ..content.policy import Retention
from ..domain.models import ItemStatus
from ..domain.query import SortField, SortSpec, parse_query
from ..domain.tags import InvalidTagPath, normalize_tag_path
from ..services.curation import ItemEdit, NotFound
from ..services.discovery import SCOPES
from ..services.explore import DIMENSION_LABELS, Dimension
from .columns import COLUMNS, DEFAULT_COLUMNS, META_KEY, parse_columns
from .deps import container_of, is_authorized, principal_of

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
router = APIRouter(prefix="/ui", include_in_schema=False)

STATUSES = [s.value for s in ItemStatus]
SORTS = [s.value for s in SortField]
PAGE_SIZE = 200


def format_duration(seconds: int | None) -> str:
    if not seconds:
        return ""
    h, rest = divmod(int(seconds), 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_ago(when: datetime | None) -> str:
    """Compact relative time: "now", "5m", "3h", "4d", "7w", "5mo", "2y"."""
    if when is None:
        return ""
    seconds = (datetime.now(UTC) - when).total_seconds()
    for unit, size in (
        ("y", 31_536_000),
        ("mo", 2_592_000),
        ("w", 604_800),
        ("d", 86_400),
        ("h", 3_600),
        ("m", 60),
    ):
        if seconds >= size:
            return f"{int(seconds // size)}{unit}"
    return "now"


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
templates.env.filters["ago"] = format_ago  # compact, for table cells: "3d"


def format_ago_text(when: datetime | None) -> str:
    """Sentence form: "just now", "3d ago"."""
    if when is None:
        return "never"
    short = format_ago(when)
    return "just now" if short == "now" else f"{short} ago"


templates.env.filters["ago_text"] = format_ago_text


def highlight(snippet: str) -> Markup:
    """Escape a page snippet, then turn the \x02…\x03 match markers into <mark>."""
    return Markup(str(escape(snippet)).replace("\x02", "<mark>").replace("\x03", "</mark>"))


templates.env.filters["highlight"] = highlight

_MOMENT = re.compile(r"\[(?:(\d+):)?(\d+):(\d{2})\]")


def moment(hit) -> tuple[str, str] | None:
    """(url at that moment, "12:34") when a video matched inside its transcript."""
    match = hit.match
    if match is None or hit.item.kind.value != "video":
        return None
    found = _MOMENT.search(match.label or "") or _MOMENT.search(match.snippet or "")
    if not found:
        return None
    hours, minutes, seconds = (int(g) if g else 0 for g in found.groups())
    total = hours * 3600 + minutes * 60 + seconds
    return f"{hit.item.url}&t={total}s", found.group(0).strip("[]")


templates.env.globals["moment"] = moment
templates.env.globals["query_url"] = query_url
templates.env.globals["COLUMNS"] = COLUMNS


def open_attrs(
    item_key: str, agent_id: str = "", tab_uid: str = "", stash_id: int | str = ""
) -> Markup:
    """Attributes that make a title link bring the item up *without* making a copy
    (static/open.js). The plain href still works for new-tab clicks and without JS."""
    parts = [f'data-open-key="{escape(item_key)}"']
    if agent_id and tab_uid:
        parts += [f'data-agent="{escape(agent_id)}"', f'data-tab="{escape(tab_uid)}"']
    if stash_id != "":
        parts.append(f'data-stash="{escape(str(stash_id))}"')
    return Markup(" ".join(parts))


templates.env.globals["open_attrs"] = open_attrs


# --- helpers --------------------------------------------------------------------------


def _locked(request: Request) -> Response:
    return templates.TemplateResponse(request, "locked.html", status_code=401)


THEMES = ("original", "red", "episode-bw", "sound-only", "modern", "mono")


def _theme(request: Request) -> str:
    """The eva-ui theme you picked: this browser's cookie, else the one saved on the server
    (shared with the extension's sidebar), so pages render in it without a flash."""
    theme = request.cookies.get("infocab_theme") or container_of(request).store.meta.get("theme")
    return theme if theme in THEMES else "original"


@router.post("/theme")
async def set_theme(request: Request, theme: str = Form(...)) -> Response:
    """Remember the theme on the server too, so the extension's pages match (M9.12)."""
    if not is_authorized(request):
        return JSONResponse({"ok": False}, status_code=401)
    if theme not in THEMES:
        return JSONResponse({"ok": False, "error": "unknown theme"}, status_code=400)
    container_of(request).store.meta.set("theme", theme)
    response = JSONResponse({"ok": True})
    response.set_cookie("infocab_theme", theme, max_age=31_536_000, samesite="lax")
    return response


def _page(request: Request, template: str, **context: Any) -> Response:
    c = container_of(request)
    connected = c.hub.connected_agents()
    principal = principal_of(request)
    return templates.TemplateResponse(
        request,
        template,
        {
            "stats": c.overview.stats(),
            "theme": _theme(request),
            "history_days": c.settings.history_days,
            "connected": set(connected),
            "group_agents": [a for a in connected if TAB_GROUPS in c.hub.capabilities(a)],
            "views": c.store.views.all(),
            "msg": request.query_params.get("msg", ""),
            "undo_id": request.query_params.get("undo", ""),
            "here": _without(request, "msg", "undo"),
            "statuses": STATUSES,
            "sorts": SORTS,
            "columns": _default_columns(request),
            "agents_all": c.store.sessions.agents(),
            "is_owner": bool(principal and principal.is_owner),
            "principal": principal,
            **context,
        },
    )


def _back(target: str, msg: str = "", undo: int | None = None) -> RedirectResponse:
    """Redirect with a message; ``undo`` (a journal id) puts an Undo button beside it."""
    target = target if target.startswith("/ui") else "/ui"
    params = {"msg": msg} if msg else {}
    if undo is not None:
        params["undo"] = str(undo)
    if params:
        target += ("&" if "?" in target else "?") + urlencode(params)
    return RedirectResponse(target, status_code=303)


def _without(request: Request, *names: str) -> str:
    """This page's URL without some query parameters (to come back to after an Undo)."""
    params = [(k, v) for k, v in request.query_params.multi_items() if k not in names]
    return request.url.path + (f"?{urlencode(params)}" if params else "")


@router.post("/undo")
async def undo(request: Request, id: int = Form(...), back: str = Form("/ui")) -> Response:
    if not is_authorized(request):
        return _locked(request)
    result = await container_of(request).journal.undo(id)
    return _back(back, result.message)


@router.get("/palette")
def palette(request: Request, q: str = "") -> Response:
    if not is_authorized(request):
        return JSONResponse([], status_code=401)
    from dataclasses import asdict

    from ..services.palette import Palette

    c = container_of(request)
    return JSONResponse([asdict(e) for e in Palette(c.store, c.search).find(q)])


@router.post("/backup")
async def backup_now(request: Request) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    backup = await asyncio.to_thread(c.backups.snapshot, c.store.db, "manual", c.clock())
    c.backups.rotate(c.clock())
    return _back("/ui/system", f"Backed up ({backup.size / 1e6:.1f} MB)")


@router.get("/system", response_class=HTMLResponse)
def system(request: Request) -> Response:
    if not is_authorized(request):
        return _locked(request)
    from .. import service

    c = container_of(request)
    checks = c.health.checks()
    _, service_line = service.status(c.settings, Path.home())
    return _page(
        request,
        "system.html",
        checks=checks,
        worst=c.health.worst(checks),
        backups=c.backups.all(),
        service_line=service_line,
        data_dir=c.settings.data_dir,
    )


@router.get("/activity", response_class=HTMLResponse)
def activity(request: Request) -> Response:
    if not is_authorized(request):
        return _locked(request)
    journal = container_of(request).journal
    actions = journal.recent()
    return _page(
        request,
        "activity.html",
        actions=actions,
        undoable={a.id for a in actions if journal.can_undo(a)},
    )


def _tag_all(c, keys: list[str], name: str) -> tuple[int, list[tuple[str, str]]]:
    """Add tag ``name`` to every item; returns (count, the (key, tag) pairs that are new —
    what an Undo should remove; tags the items already had are left alone)."""
    tag = normalize_tag_path(name)
    had = c.store.tags.tags_for(keys)
    for key in keys:
        c.curation.edit_item(key, ItemEdit(add_tags=(name,)))
    return len(keys), [(k, tag) for k in keys if tag not in had.get(k, ())]


def _default_columns(request: Request) -> tuple[str, ...]:
    stored = container_of(request).store.meta.get(META_KEY)
    return parse_columns(stored) or DEFAULT_COLUMNS


def _similar(c, key: str) -> list[tuple[object, float]]:
    """(hit, score) for items nearest in meaning, best first."""
    if c.search.semantic is None:
        return []
    ranked = c.search.semantic.similar(key, 8)
    found = c.store.items.get_many(k for k, _ in ranked)
    scores = dict(ranked)
    hits = c.search.hydrate([found[k] for k, _ in ranked if k in found])
    return [(hit, scores[hit.item.key]) for hit in hits]


def _tags(raw: str) -> tuple[str, ...]:
    return tuple(t for t in (part.strip().lstrip("#") for part in raw.split(",")) if t)


# --- pages ----------------------------------------------------------------------------


@router.get("/login")
def login(request: Request, token: str = "", next: str = "/ui") -> Response:
    host = request.client.host if request.client else None
    if container_of(request).auth.authenticate(token, host) is None:
        return _locked(request)
    target = next if next.startswith("/ui") and not next.startswith("/ui/login") else "/ui"
    response = RedirectResponse(target, status_code=303)
    response.set_cookie(
        COOKIE_NAME, token, httponly=True, samesite="strict", max_age=60 * 60 * 24 * 365
    )
    return response


@router.get("", response_class=HTMLResponse)
def library(
    request: Request,
    q: str = "",
    sort: str = "",
    cols: str = "",
    c: Annotated[list[str] | None, Query()] = None,  # column picker checkboxes
    limit: int = PAGE_SIZE,
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    query = parse_query(q).with_sort(SortSpec.parse(sort))
    columns = parse_columns(c or cols) or _default_columns(request)
    limit = max(1, min(limit, 5000))
    return _page(
        request,
        "library.html",
        q=q,
        sort=sort,
        query=query,
        active_sort=query.effective_sort,
        columns=columns,
        cols=",".join(columns),
        page=container_of(request).search.page(query, limit),
        page_size=PAGE_SIZE,
    )


@router.post("/columns/default")
def columns_default(request: Request, cols: str = Form(...), back: str = Form("/ui")) -> Response:
    if not is_authorized(request):
        return _locked(request)
    columns = parse_columns(cols) or DEFAULT_COLUMNS
    container_of(request).store.meta.set(META_KEY, ",".join(columns))
    return _back(back, "These columns are now the default")


@router.get("/explore", response_class=HTMLResponse)
def explore(request: Request, q: str = "", by: str = "tag", size: str = "count") -> Response:
    if not is_authorized(request):
        return _locked(request)
    dimension = Dimension(by) if by in Dimension._value2member_map_ else Dimension.TAG
    tree = container_of(request).explore.tree(parse_query(q), dimension)
    return _page(
        request,
        "explore.html",
        q=q,
        by=dimension.value,
        size="length" if size == "length" else "count",
        tree=tree,
        dimensions=DIMENSION_LABELS,
    )


@router.get("/item", response_class=HTMLResponse)
def item_page(request: Request, key: str) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    hit = c.search.get(key)
    if hit is None:
        return _back("/ui", f"No item {key}")
    return _page(
        request,
        "item.html",
        hit=hit,
        item=hit.item,
        sightings=c.store.sessions.sightings(key),
        content=c.store.content.views(key),
        similar=_similar(c, key),
        links_out=len(c.store.content.links_from(key)),
        links_in=c.search.hydrate(
            list(c.store.items.get_many(c.store.content.links_to(key)).values())
        ),
    )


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
    request: Request,
    name: str = Form(...),
    query: str = Form(""),
    description: str = Form(""),
    cols: str = Form(""),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    try:
        view = container_of(request).curation.save_view(
            name, query, description, parse_columns(cols)
        )
    except ValueError as exc:
        return _back(query_url("/ui", q=query), f"Not saved: {exc}")
    return _back(
        query_url("/ui", q=view.query, cols=",".join(view.columns)), f"Saved view “{view.name}”"
    )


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


# --- across machines (M4) -------------------------------------------------------------


def _report_msg(report, verb: str) -> str:
    opened = report.opened
    if opened.queued:
        msg = f"{verb}: queued until that browser reconnects"
    elif opened.ok:
        msg = f"{verb}: done"
    else:
        return f"Not done: {opened.error}"
    closed_ok = sum(1 for c in report.closed if c.ok)
    closed_held = sum(1 for c in report.closed if c.queued)
    if closed_ok or closed_held:
        msg += f"; closed {closed_ok} tab(s)" + (f", {closed_held} queued" if closed_held else "")
    return msg


@router.post("/summon")
async def summon(
    request: Request,
    key: str = Form(...),
    to_agent: str = Form(...),
    close_elsewhere: bool = Form(False),
    back: str = Form("/ui"),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    report = await container_of(request).actions.summon(
        key, to_agent, close_elsewhere=close_elsewhere
    )
    return _back(back, _report_msg(report, "Opened" if not close_elsewhere else "Moved"))


@router.post("/tabs")
async def tabs_action(
    request: Request,
    agent_id: str = Form(...),
    tab_uid: str = Form(...),
    op: str = Form(...),
    back: str = Form("/ui"),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    actions = c.actions
    undo = None
    if op == "close":
        closing = c.store.sessions.placements_by_uids(agent_id, [tab_uid])
        outcome = await actions.close_tabs(agent_id, [tab_uid])
        if outcome.ok or outcome.queued:
            undo = c.journal.record("close-tab", "Closed a tab", closed=closing)
    elif op == "discard":
        outcome = await actions.discard_tabs(agent_id, [tab_uid])
    else:
        return _back(back, f"Unknown action {op}")
    verb = "Closed" if op == "close" else "Unloaded"
    if outcome.queued:
        return _back(back, f"{verb}: queued until that browser reconnects", undo)
    return _back(back, verb if outcome.ok else f"Not done: {outcome.error}", undo)


@router.post("/windows/send")
async def send_window(
    request: Request,
    from_agent: str = Form(...),
    window_uid: str = Form(...),
    to_agent: str = Form(...),
    close_source: bool = Form(False),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    report = await container_of(request).actions.send_window(
        from_agent, window_uid, to_agent, close_source=close_source
    )
    return _back("/ui/sessions", _report_msg(report, "Window sent"))


@router.get("/devices", response_class=HTMLResponse)
def devices(request: Request) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    return _page(
        request,
        "devices.html",
        devices=c.store.devices.all(),
        new_token="",
        new_name="",
        settings=c.settings,
    )


@router.post("/devices/pair")
def device_pair(request: Request, name: str = Form(...)) -> Response:
    principal = principal_of(request)
    if principal is None or not principal.is_owner:
        return _back("/ui/devices", "Only the hub owner, on the hub machine, can pair devices")
    try:
        token = container_of(request).auth.pair(name)
    except ValueError as exc:
        return _back("/ui/devices", f"Not paired: {exc}")
    except sqlite3.IntegrityError:
        return _back("/ui/devices", f"A device named “{name}” already exists")
    # Shown once on the next page; never stored in clear.
    return templates.TemplateResponse(
        request,
        "devices.html",
        {
            "devices": container_of(request).store.devices.all(),
            "new_token": token,
            "new_name": " ".join(name.split()),
            "settings": container_of(request).settings,
            "is_owner": True,
            "views": [],
            "msg": "",
        },
    )


@router.post("/devices/revoke")
def device_revoke(request: Request, name: str = Form(...)) -> Response:
    principal = principal_of(request)
    if principal is None or not principal.is_owner:
        return _back("/ui/devices", "Only the hub owner, on the hub machine, can revoke devices")
    revoked = container_of(request).auth.revoke(name)
    return _back("/ui/devices", f"Revoked “{name}”" if revoked else f"“{name}” was not active")


# --- declutter (M5) ---------------------------------------------------------------------


def _stash_msg(report) -> str:
    if not report.stashed:
        return "Nothing to stash"
    msg = f"Stashed {report.stashed} tab(s) in “{report.name}”"
    closed = report.closed
    if closed is None:
        return msg
    if closed.queued:
        return msg + " — tabs close when that browser reconnects"
    return msg if closed.ok else msg + f" (tabs not closed: {closed.error})"


@router.get("/stash", response_class=HTMLResponse)
def stash_page(request: Request) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    stashes = c.store.stashes.all()
    keys = [e.item_key for s in stashes for e in s.entries]
    items = c.store.items.get_many(keys)
    totals = {
        s.id: sum(items[e.item_key].duration_sec or 0 for e in s.entries if e.item_key in items)
        for s in stashes
    }
    return _page(request, "stash.html", stashes=stashes, items=items, totals=totals)


@router.post("/stash/tabs")
async def stash_tabs(
    request: Request,
    agent_id: str = Form(...),
    tab_uid: str = Form(...),
    into: str = Form(""),
    back: str = Form("/ui"),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    report = await container_of(request).declutter.stash_tabs(agent_id, [tab_uid], into=into)
    return _back(back, _stash_msg(report), report.action_id)


@router.post("/stash/window")
async def stash_window(
    request: Request, agent_id: str = Form(...), window_uid: str = Form(...)
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    report = await container_of(request).declutter.stash_window(agent_id, window_uid)
    return _back("/ui/sessions", _stash_msg(report), report.action_id)


@router.post("/stash/matching")
async def stash_matching(
    request: Request,
    agent_id: str = Form(...),
    query: str = Form(...),
    into: str = Form(""),
    back: str = Form("/ui"),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    report = await container_of(request).declutter.stash_matching(
        agent_id, parse_query(query), into
    )
    return _back(back, _stash_msg(report), report.action_id)


@router.post("/stash/restore")
async def stash_restore(
    request: Request,
    stash_id: int = Form(...),
    to_agent: str = Form(...),
    item_key: str = Form(""),
    keep: bool = Form(False),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    declutter = container_of(request).declutter
    if item_key:
        outcome = await declutter.restore_item(stash_id, item_key, to_agent)
    else:
        outcome = await declutter.restore(stash_id, to_agent, keep=keep)
    if outcome.queued:
        return _back("/ui/stash", "Restore queued until that browser reconnects")
    return _back("/ui/stash", "Restored" if outcome.ok else f"Not restored: {outcome.error}")


@router.post("/stash/delete")
def stash_delete(request: Request, stash_id: int = Form(...)) -> Response:
    if not is_authorized(request):
        return _locked(request)
    container_of(request).store.stashes.delete(stash_id)
    return _back("/ui/stash", "Stash forgotten (its items stay in the library)")


@router.post("/bulk")
async def bulk(
    request: Request,
    agent_id: str = Form(...),
    query: str = Form(...),
    op: str = Form(...),
    name: str = Form(""),
    back: str = Form("/ui"),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    declutter = container_of(request).declutter
    if op == "unload":
        n, outcome = await declutter.unload_matching(agent_id, parse_query(query))
        verb = f"Unloaded {n} tab(s)"
    elif op == "gather":
        n, outcome = await declutter.gather_matching(agent_id, parse_query(query), name)
        verb = f"Gathered {n} tab(s) into one window"
    else:
        return _back(back, f"Unknown action {op}")
    if outcome.queued:
        return _back(back, f"{verb}: queued until that browser reconnects")
    return _back(back, verb if outcome.ok else f"Not done: {outcome.error}")


@router.post("/windows/forget")
def window_forget(
    request: Request,
    agent_id: str = Form(""),
    window_uid: str = Form(""),
    older_than: str = Form(""),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    declutter = container_of(request).declutter
    if older_than.isdigit():
        n = declutter.forget_closed_windows(int(older_than))
        return _back("/ui/sessions?closed=1", f"Forgot {n} closed window layout(s)")
    ok = declutter.forget_window(agent_id, window_uid)
    return _back(
        "/ui/sessions?closed=1",
        "Window layout forgotten" if ok else "Only closed windows can be forgotten",
    )


# --- plan & review (M6) ---------------------------------------------------------------


@router.get("/plan", response_class=HTMLResponse)
def plan(request: Request, minutes: str = "30", q: str = "") -> Response:
    if not is_authorized(request):
        return _locked(request)
    planner = container_of(request).planner
    budget = int(minutes) if minutes.isdigit() else 30
    budget = max(1, min(budget, 24 * 60))
    return _page(
        request,
        "plan.html",
        minutes=budget,
        q=q,
        result=planner.pick(budget, q),
        week=planner.week(q),
        backlog=planner.backlog(q),
        rate=planner.rate,
        slots_text=planner.slots_text,
    )


@router.post("/plan/settings")
def plan_settings(request: Request, rate: str = Form("1"), slots: str = Form("")) -> Response:
    if not is_authorized(request):
        return _locked(request)
    planner = container_of(request).planner
    try:
        planner.set_rate(float(rate))
        if slots.strip():
            planner.set_slots(slots)
    except ValueError as exc:
        return _back("/ui/plan", f"Not saved: {exc}")
    return _back("/ui/plan", "Saved")


@router.get("/review", response_class=HTMLResponse)
def review(request: Request, habits_by: str = "tag") -> Response:
    if not is_authorized(request):
        return _locked(request)
    service = container_of(request).review
    forgotten, forgotten_total = service.forgotten()
    by = "channel" if habits_by == "channel" else "tag"
    return _page(
        request,
        "review.html",
        forgotten=container_of(request).search.hydrate(forgotten),
        forgotten_total=forgotten_total,
        digest=service.digest(),
        history=service.history(),
        habits=service.habits(by),
        habits_by=by,
    )


@router.post("/review")
def review_act(request: Request, key: str = Form(...), action: str = Form(...)) -> Response:
    if not is_authorized(request):
        return _locked(request)
    service = container_of(request).review
    if action == "keep":
        service.keep(key)
        return _back("/ui/review", "Kept — it won't resurface for 30 days")
    if action in ("queued", "dropped", "done"):
        service.decide(key, ItemStatus(action))
        return _back("/ui/review", f"Marked {action}")
    return _back("/ui/review", f"Unknown action {action}")


# --- open without duplicating; prune duplicates (M8) ------------------------------------


@router.post("/open")
async def open_item(
    request: Request,
    key: str = Form(...),
    agent: str = Form(""),
    tab: str = Form(""),
    stash: str = Form(""),
) -> Response:
    """JSON for static/open.js: focus an open copy, or open it in the browser in use."""
    if not is_authorized(request):
        return JSONResponse({"action": "none", "error": "not signed in"}, status_code=401)
    c = container_of(request)
    result = await c.actions.open_item(key, agent_id=agent or None, tab_uid=tab or None)
    if stash.isdigit() and result.action == "opened" and result.ok:
        c.store.stashes.remove(int(stash), [key])
        c.store.stashes.delete_if_empty(int(stash))
    return JSONResponse(
        {
            "action": result.action,
            "ok": result.ok,
            "where": result.where,
            "also_open": list(result.also_open),
            "error": result.error,
        }
    )


@router.post("/duplicates/close")
async def close_duplicates(request: Request, key: str = Form("")) -> Response:
    if not is_authorized(request):
        return _locked(request)
    declutter = container_of(request).declutter
    closed, outcomes = await declutter.close_duplicates(key or None)
    queued = sum(1 for o in outcomes if o.queued)
    failed = [o.error for o in outcomes if not (o.ok or o.queued)]
    msg = f"Closed {closed} duplicate tab(s)" if closed else "No duplicate tabs to close"
    if queued:
        msg += f" ({queued} browser(s) offline — they close on reconnect)"
    if failed:
        msg += f"; not done: {failed[0]}"
    return _back("/ui/cleanup", msg, declutter.last_action if closed else None)


# --- page content settings (M7) ------------------------------------------------------


@router.get("/content", response_class=HTMLResponse)
def content_settings(request: Request) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    return _page(
        request,
        "content.html",
        default=c.store.content.default_retention().value,
        policies=c.store.content.site_policies(),
        levels=[level.value for level in Retention],
        stats=c.overview.stats(),
        content_stats=c.store.content.stats(),
        pending=c.ingest.pending,
        dropped=c.ingest.dropped,
        readers=[
            {
                "agent": a,
                "unread": len(c.actions.unread_tabs(a.agent_id)),
                "job": c.actions.reading.get(a.agent_id),
            }
            for a in c.store.sessions.agents()
            if c.hub.is_connected(a.agent_id)
        ],
        embed_error=c.ingest.embed_error
        or (c.search.semantic.unavailable if c.search.semantic else None),
        vectors=c.store.vectors.counts(c.embedder.profile_name) if c.embedder else {},
        profile=c.embedder.profile_name if c.embedder else None,
        trickle_on=c.trickle.enabled,
        trickle_last=c.trickle.last,
        coverage=_read_coverage(c),
    )


def _read_coverage(c) -> tuple[int, int]:
    """(open pages that have been read, open pages)."""
    open_keys = list(c.store.active.keys())
    return len(c.store.content.captured_keys(open_keys)), len(open_keys)


@router.post("/content/trickle")
async def content_trickle(request: Request, on: str = Form("")) -> Response:
    if not is_authorized(request):
        return _locked(request)
    container_of(request).trickle.set_enabled(on == "on")
    return _back("/ui/content", "Background reading " + ("on" if on == "on" else "off"))


@router.post("/content")
def content_settings_save(
    request: Request,
    default: str = Form(""),
    site: str = Form(""),
    level: str = Form(""),
    forget: str = Form(""),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    content = container_of(request).store.content
    if forget.strip():
        n = container_of(request).ingest.forget_site(forget)
        return _back("/ui/content", f"Forgot captured content for {n} item(s) on {forget.strip()}")
    if default in Retention._value2member_map_:
        content.set_default_retention(Retention(default))
        return _back("/ui/content", f"Default is now “{default}” (applies to new captures)")
    if site.strip():
        rule = Retention(level) if level in Retention._value2member_map_ else None
        content.set_site_policy(site, rule)
        return _back("/ui/content", f"{site.strip()}: {level or 'default'}")
    return _back("/ui/content")


@router.post("/content/read")
async def read_unloaded(
    request: Request, agent_id: str = Form(...), limit: str = Form(""), cancel: str = Form("")
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    actions = container_of(request).actions
    if cancel:
        await actions.cancel_reading(agent_id)
        return _back("/ui/content", "Stopping after the tabs already loading")
    outcome = await actions.read_tabs(agent_id, int(limit) if limit.isdigit() else 0)
    if outcome.ok:
        return _back("/ui/content", "Reading unloaded tabs — a few at a time")
    return _back("/ui/content", f"Not started: {outcome.error}")


# --- discover (M7.7–7.9) ----------------------------------------------------------------

_KIND_TITLES = {
    "topic": "Topics by meaning",
    "together": "Opened together",
    "same-content": "Same content at different URLs",
    "linked": "Linked to each other",
}
_background_jobs: set = set()


def _member_rows(keys: tuple[str, ...], hits: dict) -> list[list]:
    """Every member, in order; members with the same title on the same site share a row
    (e.g. one map page saved at 12 different ?bbox= URLs) that expands to each of them."""
    rows: dict[tuple[str, str], list] = {}
    for key in keys:
        if (hit := hits.get(key)) is not None:
            item = hit.item
            rows.setdefault((item.display_title, site_of(item.url) or ""), []).append(hit)
    return list(rows.values())


def _discover_url(scope: str) -> str:
    return "/ui/discover" + ("?scope=all" if scope == "all" else "")


@router.get("/discover", response_class=HTMLResponse)
def discover(request: Request, scope: str = "open") -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    found = c.discovery.findings(scope)
    groups = found.groups
    keys = {k for suggestions in groups.values() for s in suggestions for k in s.keys}
    hits = {h.item.key: h for h in c.search.hydrate(list(c.store.items.get_many(keys).values()))}
    rows = {
        s.id: _member_rows(tuple(k for k in s.keys if k not in s.also_keys), hits)
        for ss in groups.values()
        for s in ss
    }
    also_rows = {
        s.id: [(hits[k], section) for k, section in s.also if k in hits]
        for ss in groups.values()
        for s in ss
    }
    run = c.store.topics.latest()
    baseline = c.topics.site_baseline(run) if run is not None else None
    explanations = {t.cluster: c.topics.explain(t, baseline) for t in run.topics} if run else {}
    return _page(
        request,
        "discover.html",
        found=found,
        scopes=SCOPES,
        groups=groups,
        rows=rows,
        also_rows=also_rows,
        titles=_KIND_TITLES,
        hits=hits,
        run=run,
        explanations=explanations,
        topics_running=c.topics.running,
        topics_error=c.topics.last_error,
        detail=c.topics.params().detail,
        splits=len(c.topics.splits()),
        llm=c.llm is not None,
    )


@router.post("/discover/topics")
async def discover_topics(request: Request, scope: str = Form("open")) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    if not c.topics.running:
        keys = c.discovery.scope(scope)
        task = asyncio.create_task(
            asyncio.to_thread(c.topics.compute, None, keys, "all" if scope == "all" else "open")
        )
        _background_jobs.add(task)
        task.add_done_callback(_background_jobs.discard)
        await asyncio.sleep(0)  # let the job flip `running` before the redirect renders
    return _back(_discover_url(scope), "Finding topics — this page refreshes when it's done")


@router.get("/discover/split", response_class=HTMLResponse)
async def discover_split_page(request: Request, cluster: int, scope: str = "open") -> Response:
    """The ways a topic can be split — you choose (or pick pages yourself)."""
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    topic, options = await asyncio.to_thread(c.topics.split_options, cluster)
    if topic is None:
        return _back(_discover_url(scope), "That topic is gone — find topics again")
    keys = [k for k, _ in topic.members]
    return _page(
        request,
        "discover_split.html",
        topic=topic,
        options=options,
        items=c.store.items.get_many(keys),
        keys=keys,
        run_id=c.store.topics.latest().id,
        scope=scope,
    )


@router.post("/discover/split")
async def discover_split(
    request: Request,
    cluster: int = Form(...),
    run_id: int = Form(...),
    option: int = Form(-1),
    key: Annotated[list[str] | None, Form()] = None,
    scope: str = Form("open"),
) -> Response:
    """Apply a split: one of the offered options, or the pages you ticked vs the rest."""
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    back = _discover_url(scope)
    run = c.store.topics.latest()
    if run is None or run.id != run_id or c.topics.running:
        return _back(back, "Topics changed while you were choosing — open Split again")
    topic, options = await asyncio.to_thread(c.topics.split_options, cluster)
    if topic is None:
        return _back(back, "That topic is gone — find topics again")
    if option >= 0:
        if option >= len(options):
            return _back(back, "That option is gone — open Split again")
        parts = [list(group) for _, group in options[option].groups]
    else:
        ticked = set(key or ())
        parts = [sorted(ticked), [k for k, _ in topic.members if k not in ticked]]
    return _back(back, await asyncio.to_thread(c.topics.split, cluster, parts))


@router.post("/discover/detail")
async def discover_detail(
    request: Request, detail: str = Form(...), scope: str = Form("open")
) -> Response:
    """How detailed topics are (broader / automatic / finer); finds topics again."""
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    c.topics.set_detail(detail)
    if not c.topics.running:
        task = asyncio.create_task(
            asyncio.to_thread(
                c.topics.compute,
                None,
                c.discovery.scope(scope),
                "all" if scope == "all" else "open",
            )
        )
        _background_jobs.add(task)
        task.add_done_callback(_background_jobs.discard)
        await asyncio.sleep(0)
    return _back(_discover_url(scope), "Finding topics at that level of detail")


@router.post("/discover/unsplit")
async def discover_unsplit(request: Request, scope: str = Form("open")) -> Response:
    """Forget every split you made; topics are found again as the data has them."""
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    n = c.topics.unsplit_all()
    run = c.store.topics.latest()
    if run is not None and not c.topics.running:
        scope_keys = c.store.topics.run_keys(run.id)
        await asyncio.to_thread(c.topics.compute, None, scope_keys, run.params.get("scope", "open"))
    return _back(_discover_url(scope), f"Merged back {n} split topic(s)")


@router.post("/discover/act")
async def discover_act(
    request: Request,
    id: str = Form(...),
    action: str = Form(...),
    label: str = Form(""),
    agent_id: str = Form(""),
    scope: str = Form("open"),
) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    pool = [s for suggestions in c.discovery.all(scope).values() for s in suggestions]
    suggestion = c.discovery.find(id, pool)
    back = _discover_url(scope)
    if suggestion is None:
        return _back(back, "That suggestion is gone (already decided or changed)")
    keys = list(suggestion.keys)
    name = label.strip() or suggestion.name
    decision = (suggestion.kind, tuple(suggestion.keys))
    if action == "dismiss":
        c.discovery.decide(suggestion, "dismissed")
        undo = c.journal.add_decision(None, "Dismissed a suggestion", decision)
        return _back(back, "Dismissed — it won't be suggested again for these items", undo)
    if action == "tag":
        if not name:
            return _back(back, "Give the tag a name")
        n, added = _tag_all(c, keys, name)
        undo = c.journal.record("tag", f"Tagged {n} items #{name}", tags=added, decision=decision)
        c.discovery.decide(suggestion, "accepted", name)
        return _back(back, f"Tagged {n} items #{name}", undo)
    if action == "group":
        outcome = await c.actions.group_items(agent_id, keys, name or "group")
        if outcome.ok:
            c.discovery.decide(suggestion, "accepted", name)
            return _back(back, f"Grouped as “{name}” in the browser")
        return _back(back, f"Not grouped: {outcome.error}")
    if action == "stash":
        n = await c.declutter.stash_items(keys, name or "Discovered")
        c.discovery.decide(suggestion, "accepted", name)
        undo = c.journal.add_decision(c.declutter.last_action, "Accepted a suggestion", decision)
        return _back(back, f"Stashed {n} open tab(s) in “{name or 'Discovered'}”", undo)
    if action == "keep-one":
        closed, _ = await c.declutter.keep_one_of(keys)
        c.discovery.decide(suggestion, "accepted")
        undo = c.journal.add_decision(c.declutter.last_action, "Accepted a suggestion", decision)
        return _back(back, f"Kept one; closed {closed} duplicate tab(s)", undo)
    if action == "name-llm" and c.llm is not None and suggestion.ref is not None:
        run = c.store.topics.latest()
        items = c.store.items.get_many(keys[:8])
        label = await asyncio.to_thread(
            c.llm.label_topic, suggestion.name, [i.display_title for i in items.values()]
        )
        if run is not None and label:
            c.store.topics.set_label(run.id, suggestion.ref, label)
            return _back(back, f"Named “{label}”")
        return _back(back, "The local model gave no label")
    return _back(back, f"Unknown action {action}")
