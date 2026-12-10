"""Composition root — the only place that knows how the pieces fit together."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from . import __version__
from .auth import Authenticator, OwnerToken
from .bridge.actions import BrowserActions
from .bridge.declutter import Declutter
from .bridge.hub import AgentHub
from .config import Settings
from .domain.time import Clock, utcnow
from .resolution.base import Resolver
from .resolution.pages import PageTitleResolver
from .resolution.throttle import HostThrottle
from .resolution.worker import ResolutionWorker
from .resolution.youtube import YouTubeOEmbedResolver
from .services.activity import AttentionMeter
from .services.curation import CurationService, TriageService
from .services.explore import ExploreService
from .services.housekeeping import Housekeeper
from .services.ingest import Ingestor
from .services.overview import SessionOverview
from .services.planner import PlannerService
from .services.playback import PlaybackTracker
from .services.review import ReviewService
from .services.search import SearchService
from .services.session_sync import SessionSync
from .storage import Store

USER_AGENT = f"Mozilla/5.0 (compatible; infocabulator/{__version__})"


@dataclass
class Container:
    settings: Settings
    store: Store
    auth: Authenticator
    hub: AgentHub
    search: SearchService
    explore: ExploreService
    overview: SessionOverview
    sync: SessionSync
    playback: PlaybackTracker
    attention: AttentionMeter
    planner: PlannerService
    review: ReviewService
    ingest: Ingestor
    curation: CurationService
    triage: TriageService
    actions: BrowserActions
    declutter: Declutter
    housekeeper: Housekeeper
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
        if resolvers is None:
            # ADR-0008: the only external lookups. Everything else comes from live pages.
            resolvers = [
                YouTubeOEmbedResolver(http, HostThrottle(settings.oembed_interval)),
                PageTitleResolver(http, HostThrottle(2.0), enabled=settings.resolve_pages),
            ]
        worker = ResolutionWorker(store, resolvers, clock)
        hub = AgentHub()
        search = SearchService(store)
        actions = BrowserActions(store, hub, clock, settings.command_ttl_hours)
        playback = PlaybackTracker(store, clock, on_jobs_queued=worker.wake)
        attention = AttentionMeter(store, clock)
        curation = CurationService(store, clock)
        playback.on_playing = attention.note_playing
        return cls(
            settings=settings,
            store=store,
            auth=Authenticator(
                OwnerToken.load_or_create(settings.token_path), store.devices, clock
            ),
            hub=hub,
            search=search,
            explore=ExploreService(search),
            overview=SessionOverview(store),
            sync=SessionSync(store, clock, on_jobs_queued=worker.wake),
            playback=playback,
            attention=attention,
            curation=curation,
            planner=PlannerService(store, clock),
            review=ReviewService(store, curation, clock),
            ingest=Ingestor(store, clock),
            triage=TriageService(store),
            actions=actions,
            declutter=Declutter(store, actions, clock),
            housekeeper=Housekeeper(store, clock, settings.stale_agent_hours),
            worker=worker,
            http=http,
            instance_id=store.instance_id(),
            clock=clock,
        )

    async def aclose(self) -> None:
        await self.http.aclose()
        self.store.close()
