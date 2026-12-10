"""Composition root — the only place that knows how the pieces fit together."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from . import __version__
from .auth import TokenAuth
from .bridge.hub import AgentHub
from .config import Settings
from .domain.time import Clock, utcnow
from .resolution.base import Resolver
from .resolution.pages import PageTitleResolver
from .resolution.throttle import HostThrottle
from .resolution.worker import ResolutionWorker
from .resolution.youtube import YouTubeOEmbedResolver
from .resolution.youtube_api import YouTubeDataApiResolver
from .resolution.youtube_page import YouTubeWatchPageResolver
from .services.overview import SessionOverview
from .services.playback import PlaybackTracker
from .services.search import SearchService
from .services.session_sync import SessionSync
from .storage import Store

USER_AGENT = f"Mozilla/5.0 (compatible; infocabulator/{__version__})"


@dataclass
class Container:
    settings: Settings
    store: Store
    auth: TokenAuth
    hub: AgentHub
    search: SearchService
    overview: SessionOverview
    sync: SessionSync
    playback: PlaybackTracker
    worker: ResolutionWorker
    http: httpx.AsyncClient
    instance_id: str
    clock: Clock = utcnow

    @classmethod
    def build(
        cls,
        settings: Settings,
        *,
        store: Store | None = None,
        http: httpx.AsyncClient | None = None,
        resolvers: list[Resolver] | None = None,
        clock: Clock = utcnow,
    ) -> Container:
        store = store or Store.open(settings.db_path)
        http = http or httpx.AsyncClient(
            timeout=httpx.Timeout(10.0),
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en"},
        )
        throttle = HostThrottle(min_interval=0.25)
        if resolvers is None:
            # Order matters: the chain stops as soon as an item is complete.
            resolvers = [
                *(
                    [YouTubeDataApiResolver(http, throttle, settings.youtube_api_key)]
                    if settings.youtube_api_key
                    else []
                ),
                YouTubeOEmbedResolver(http, throttle),
                YouTubeWatchPageResolver(http, throttle, enabled=settings.scrape_youtube),
                PageTitleResolver(http, throttle, enabled=settings.resolve_pages),
            ]
        worker = ResolutionWorker(store, resolvers, clock)
        return cls(
            settings=settings,
            store=store,
            auth=TokenAuth.load_or_create(settings.token_path),
            hub=AgentHub(),
            search=SearchService(store),
            overview=SessionOverview(store),
            sync=SessionSync(store, clock, on_jobs_queued=worker.wake),
            playback=PlaybackTracker(store, clock, on_jobs_queued=worker.wake),
            worker=worker,
            http=http,
            instance_id=store.instance_id(),
            clock=clock,
        )

    async def aclose(self) -> None:
        await self.http.aclose()
        self.store.close()
