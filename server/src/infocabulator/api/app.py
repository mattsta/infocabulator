"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__
from ..config import Settings
from ..container import Container
from . import routes_api, routes_live, routes_meaning, routes_ui, routes_ws
from .hosts import HostCheck


def create_app(
    container: Container | None = None,
    *,
    settings: Settings | None = None,
    run_worker: bool = True,
) -> FastAPI:
    owns_container = container is None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        nonlocal container
        if container is None:
            container = Container.build(settings or Settings.from_env())
        app.state.container = container
        tasks = (
            [
                asyncio.create_task(container.worker.run_forever()),
                asyncio.create_task(container.housekeeper.run_forever()),
                asyncio.create_task(container.ingest.run_forever()),
                asyncio.create_task(container.backfill.run_forever()),
                asyncio.create_task(container.topics.run_forever()),
                asyncio.create_task(container.trickle.run_forever()),
            ]
            if run_worker
            else []
        )
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            if owns_container:
                await container.aclose()

    app = FastAPI(title="Infocabulator", version=__version__, lifespan=lifespan)
    app.include_router(routes_api.public)
    app.include_router(routes_api.router)
    app.include_router(routes_ws.router)
    app.include_router(routes_ui.router)
    app.include_router(routes_meaning.router)
    app.include_router(routes_live.router)
    app.add_middleware(HostCheck)
    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse("/ui")

    return app
