"""Request helpers shared by the routes: the container, and who is calling (token or cookie)."""

from __future__ import annotations

from fastapi import HTTPException, Request, status

from ..auth import COOKIE_NAME, Principal
from ..container import Container


def container_of(request: Request) -> Container:
    return request.app.state.container


def principal_of(request: Request) -> Principal | None:
    auth = container_of(request).auth
    host = request.client.host if request.client else None
    return auth.authenticate_header(request.headers.get("authorization"), host) or (
        auth.authenticate(request.cookies.get(COOKIE_NAME), host)
    )


def is_authorized(request: Request) -> bool:
    return principal_of(request) is not None


def require_token(request: Request) -> None:
    if not is_authorized(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing or invalid token (run `infocab token`, or pair this device)",
        )


def require_owner(request: Request) -> None:
    principal = principal_of(request)
    if principal is None or not principal.is_owner:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="only the hub owner, on the hub machine, can manage devices",
        )
