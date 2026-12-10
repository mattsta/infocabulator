"""Server-rendered dashboard. Plain HTML forms, no client-side JavaScript (ADR-0001)."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from ..auth import COOKIE_NAME
from ..bridge.protocol import Command
from .deps import container_of, is_authorized

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
router = APIRouter(prefix="/ui", include_in_schema=False)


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


templates.env.filters["duration"] = format_duration
templates.env.filters["href"] = safe_href
templates.env.filters["site"] = site_of


def _locked(request: Request) -> Response:
    return templates.TemplateResponse(request, "locked.html", status_code=401)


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
def library(request: Request, q: str = "") -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    return templates.TemplateResponse(
        request,
        "library.html",
        {
            "q": q,
            "hits": c.search.search(q, limit=200),
            "stats": c.overview.stats(),
            "connected": set(c.hub.connected_agents()),
        },
    )


@router.get("/sessions", response_class=HTMLResponse)
def sessions(request: Request, closed: bool = False) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    return templates.TemplateResponse(
        request,
        "sessions.html",
        {
            "agents": c.overview.hierarchy(include_closed=closed),
            "closed": closed,
            "stats": c.overview.stats(),
            "connected": set(c.hub.connected_agents()),
        },
    )


@router.get("/cleanup", response_class=HTMLResponse)
def cleanup(request: Request) -> Response:
    if not is_authorized(request):
        return _locked(request)
    c = container_of(request)
    return templates.TemplateResponse(
        request,
        "cleanup.html",
        {
            "duplicates": c.search.duplicates(),
            "unavailable": c.search.unavailable(),
            "stats": c.overview.stats(),
            "connected": set(c.hub.connected_agents()),
        },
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
    await container_of(request).hub.send_command(agent_id, Command(op="activate", tab_uid=tab_uid))
    target = back if back.startswith("/ui") else "/ui"
    return RedirectResponse(target, status_code=303)
