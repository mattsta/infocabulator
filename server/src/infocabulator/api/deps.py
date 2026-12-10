from __future__ import annotations

from fastapi import HTTPException, Request, status

from ..auth import COOKIE_NAME
from ..container import Container


def container_of(request: Request) -> Container:
    return request.app.state.container


def is_authorized(request: Request) -> bool:
    auth = container_of(request).auth
    return auth.check_header(request.headers.get("authorization")) or auth.check(
        request.cookies.get(COOKIE_NAME)
    )


def require_token(request: Request) -> None:
    if not is_authorized(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing or invalid token (run `infocab token`)",
        )
