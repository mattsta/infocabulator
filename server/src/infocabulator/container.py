"""Composition root — the only place that knows how the pieces fit together."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx

from . import __version__
from .auth import Authenticator, OwnerToken
from .bridge.actions import BrowserActions
from .bridge.declutter import Declutter
from .bridge.hub import AgentHub
from .bridge.journal import ActionJournal
from .bridge.trickle import ReadingTrickle
from .config import DEFAULT_PORT, Settings
from .domain.identity import is_own_server, set_own_ports
from .domain.time import Clock, utcnow
from .embedding.profiles import PROFILES
from .embedding.runtime import LlamaServer
from .resolution.base import Resolver
from .resolution.pages import PageTitleResolver
from .resolution.throttle import HostThrottle
from .resolution.worker import ResolutionWorker
from .resolution.youtube import YouTubeOEmbedResolver
from .services.activity import AttentionMeter
from .services.curation import CurationService, TriageService
from .services.discovery import Discovery
from .services.embedding import Backfill, Embedder, LlamaEmbedder
from .services.explore import ExploreService
from .services.health import Health
from .services.housekeeping import Housekeeper
from .services.ingest import Ingestor
from .services.llm import LocalLLM
from .services.meaning import MeaningService
from .services.overview import SessionOverview
from .services.planner import PlannerService
from .services.playback import PlaybackTracker
from .services.review import ReviewService
from .services.search import SearchService
from .services.semantic import SemanticIndex
from .services.session_sync import SessionSync
from .services.topics import TopicService
from .storage import Store
from .storage.backups import BackupStore

USER_AGENT = f"Mozilla/5.0 (compatible; infocabulator/{__version__})"


log = logging.getLogger(__name__)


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
    embedder: Embedder | None
    backfill: Backfill
    llama: LlamaServer | None
    discovery: Discovery
    topics: TopicService
    meaning: MeaningService
    backups: BackupStore
    journal: ActionJournal
    health: Health
    trickle: ReadingTrickle
    llm: LocalLLM | None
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
        embedder: Embedder | None = None,
    ) -> Container:
        backups = BackupStore(settings.backup_dir)
        store = store or Store.open(
            settings.db_path,
            before_migrate=lambda db, old, new: backups.snapshot(
                db, f"before-migration-{old}-to-{new}", clock()
            ),
        )
        set_own_ports({settings.port, DEFAULT_PORT})  # pages saved under the default port too
        if reclassified := store.items.mark_internal_where(is_own_server):
            log.info("reclassified %d of this dashboard's own pages as internal", reclassified)
        http = http or httpx.AsyncClient(
            timeout=httpx.Timeout(10.0),
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en"},
        )
        if resolvers is None and not settings.lookups:
            resolvers = []  # INFOCAB_LOOKUPS=0: nothing leaves the machine
        if resolvers is None:
            # ADR-0008: the only external lookups. Everything else comes from live pages.
            resolvers = [
                YouTubeOEmbedResolver(http, HostThrottle(settings.oembed_interval)),
                PageTitleResolver(http, HostThrottle(2.0), enabled=settings.resolve_pages),
            ]
        worker = ResolutionWorker(store, resolvers, clock)
        hub = AgentHub()
        llama = (
            LlamaServer(
                PROFILES[settings.embed_profile], settings.models_dir, settings.data_dir / "logs"
            )
            if embedder is None and settings.embed_profile in PROFILES
            else None
        )
        if embedder is None and llama is not None:
            embedder = LlamaEmbedder(llama)
        search = SearchService(store, SemanticIndex(store, embedder))
        topics = TopicService(store, embedder.profile_name if embedder else None, clock)
        actions = BrowserActions(store, hub, clock, settings.command_ttl_hours)
        journal = ActionJournal(store, actions, clock)
        backfill = Backfill(store, embedder)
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
            explore=ExploreService(search, store.topics),
            overview=SessionOverview(store),
            sync=SessionSync(store, clock, on_jobs_queued=worker.wake),
            playback=playback,
            attention=attention,
            curation=curation,
            planner=PlannerService(store, clock),
            review=ReviewService(store, curation, clock),
            ingest=Ingestor(store, clock, embedder),
            embedder=embedder,
            backfill=backfill,
            health=Health(
                store,
                settings.data_dir,
                backups,
                embedder=embedder,
                backfill=backfill,
                hub=hub,
                history_days=settings.history_days,
                clock=clock,
            ),
            llama=llama,
            discovery=Discovery(store, clock),
            topics=topics,
            meaning=MeaningService(
                store, embedder.profile_name if embedder else None, search.semantic, topics, clock
            ),
            llm=LocalLLM(settings.llm_url, settings.llm_model) if settings.llm_url else None,
            triage=TriageService(store),
            actions=actions,
            declutter=Declutter(store, actions, clock, journal),
            journal=journal,
            trickle=ReadingTrickle(store, actions, hub, clock),
            housekeeper=Housekeeper(
                store, clock, settings.stale_agent_hours, settings.history_days, backups
            ),
            backups=backups,
            worker=worker,
            http=http,
            instance_id=store.instance_id(),
            clock=clock,
        )

    async def aclose(self) -> None:
        if self.llama is not None:
            self.llama.stop()
        await self.http.aclose()
        self.store.close()
