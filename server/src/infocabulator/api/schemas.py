"""HTTP response/request shapes. Built from domain objects; never persisted."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from ..domain.models import Item, PlacementView
from ..services.overview import AgentEntry
from ..services.search import SearchHit


class ItemOut(BaseModel):
    key: str
    kind: str
    url: str
    title: str | None
    display_title: str
    title_source: str | None
    channel: str | None
    thumbnail_url: str | None
    duration_sec: int | None
    progress_sec: int | None
    progress_ratio: float | None
    published_at: datetime | None
    status: str
    priority: int
    notes: str
    tags: list[str]
    resolution: str

    @classmethod
    def of(cls, item: Item) -> ItemOut:
        return cls(
            key=item.key,
            kind=item.kind.value,
            url=item.url,
            title=item.title,
            display_title=item.display_title,
            title_source=item.title_source.value if item.title_source else None,
            channel=item.channel,
            thumbnail_url=item.thumbnail_url,
            duration_sec=item.duration_sec,
            progress_sec=item.progress_sec,
            progress_ratio=item.progress_ratio,
            published_at=item.published_at,
            status=item.status.value,
            priority=item.priority,
            notes=item.notes,
            tags=list(item.tags),
            resolution=item.resolution.value,
        )


class PlacementOut(BaseModel):
    agent_id: str
    tab_uid: str
    window_uid: str
    window_label: str
    window_open: bool
    machine: str
    where: str
    index: int
    discarded: bool
    pinned: bool
    active: bool

    @classmethod
    def of(cls, view: PlacementView) -> PlacementOut:
        p = view.placement
        return cls(
            agent_id=p.agent_id,
            tab_uid=p.tab_uid,
            window_uid=p.window_uid,
            window_label=view.window_label,
            window_open=view.window_open,
            machine=view.machine,
            where=view.where,
            index=p.index,
            discarded=p.discarded,
            pinned=p.pinned,
            active=p.active,
        )


class MatchOut(BaseModel):
    kind: str  # title | text | meaning
    snippet: str = ""  # \x02 … \x03 mark the matched words
    label: str = ""
    score: float = 0.0


class HitOut(BaseModel):
    item: ItemOut
    placements: list[PlacementOut]
    is_open: bool
    match: MatchOut | None = None

    @classmethod
    def of(cls, hit: SearchHit) -> HitOut:
        return cls(
            item=ItemOut.of(hit.item),
            placements=[PlacementOut.of(p) for p in hit.placements],
            is_open=hit.is_open,
            match=MatchOut(
                kind=hit.match.kind,
                snippet=hit.match.snippet,
                label=hit.match.label,
                score=round(hit.match.score, 3),
            )
            if hit.match
            else None,
        )


class TabOut(BaseModel):
    tab_uid: str
    index: int
    item_key: str
    url: str
    title: str
    discarded: bool
    pinned: bool
    active: bool


class WindowOut(BaseModel):
    window_uid: str
    label: str
    name: str
    purpose: str
    is_open: bool
    focused: bool
    tabs: list[TabOut]


class AgentOut(BaseModel):
    agent_id: str
    label: str
    browser: str
    machine: str
    platform: str
    display_name: str
    connected: bool
    last_seen_at: datetime
    windows: list[WindowOut]

    @classmethod
    def of(cls, entry: AgentEntry, connected: bool) -> AgentOut:
        a = entry.agent
        return cls(
            agent_id=a.agent_id,
            label=a.label,
            browser=a.browser,
            machine=a.machine,
            platform=a.platform,
            display_name=a.display_name,
            connected=connected,
            last_seen_at=a.last_seen_at,
            windows=[
                WindowOut(
                    window_uid=w.window.window_uid,
                    label=w.window.label,
                    name=w.window.name,
                    purpose=w.window.purpose,
                    is_open=w.window.is_open,
                    focused=w.window.focused,
                    tabs=[
                        TabOut(
                            tab_uid=t.placement.tab_uid,
                            index=t.placement.index,
                            item_key=t.placement.item_key,
                            url=t.placement.url,
                            title=t.title,
                            discarded=t.placement.discarded,
                            pinned=t.placement.pinned,
                            active=t.placement.active,
                        )
                        for t in w.tabs
                    ],
                )
                for w in entry.windows
            ],
        )


class StatusOut(BaseModel):
    version: str
    instance_id: str
    items: int  # open now (active)
    history: int = 0  # closed items kept; forgotten after INFOCAB_HISTORY_DAYS if untouched
    open_tabs: int
    pending_jobs: int
    by_resolution: dict[str, int]
    connected_agents: list[str]


class CommandIn(BaseModel):
    agent_id: str
    op: Literal["activate", "open"]
    tab_uid: str | None = None
    url: str | None = None


class OutcomeOut(BaseModel):
    delivered: bool
    ok: bool
    error: str | None = None
    queued: bool = False

    @classmethod
    def of(cls, outcome) -> OutcomeOut:
        return cls(
            delivered=outcome.delivered, ok=outcome.ok, error=outcome.error, queued=outcome.queued
        )


class MoveOut(BaseModel):
    opened: OutcomeOut
    closed: list[OutcomeOut]

    @classmethod
    def of(cls, report) -> MoveOut:
        return cls(
            opened=OutcomeOut.of(report.opened), closed=[OutcomeOut.of(c) for c in report.closed]
        )


class AgentInfoOut(BaseModel):
    agent_id: str
    display_name: str
    machine: str
    platform: str
    browser: str
    remote_addr: str
    connected: bool
    first_seen_at: datetime | None
    last_seen_at: datetime
    queued_commands: int


class SummonIn(BaseModel):
    item_key: str
    to_agent: str
    close_elsewhere: bool = False


class SendWindowIn(BaseModel):
    from_agent: str
    window_uid: str
    to_agent: str
    close_source: bool = False


class TabsActionIn(BaseModel):
    agent_id: str
    tab_uids: list[str] = Field(min_length=1)
    op: Literal["close", "discard"]


class StashIn(BaseModel):
    """Stash exactly one of: some tabs, a window, or everything matching a query."""

    agent_id: str
    tab_uids: list[str] | None = None
    window_uid: str | None = None
    query: str | None = None
    into: str = ""


class StashReportOut(BaseModel):
    stash_id: int | None
    name: str
    stashed: int
    closed: OutcomeOut | None


class StashEntryOut(BaseModel):
    item_key: str
    url: str
    pinned: bool
    stashed_at: datetime


class StashOut(BaseModel):
    id: int
    name: str
    purpose: str
    source: str
    created_at: datetime
    updated_at: datetime
    entries: list[StashEntryOut]


class RestoreIn(BaseModel):
    to_agent: str
    keep: bool = False
    item_key: str | None = None  # restore just this item


class BulkIn(BaseModel):
    agent_id: str
    query: str
    name: str = ""


class BulkOut(BaseModel):
    tabs: int
    outcome: OutcomeOut


class DeviceOut(BaseModel):
    name: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class PairIn(BaseModel):
    name: str


class PairOut(BaseModel):
    name: str
    token: str


class ItemEditIn(BaseModel):
    status: Literal["inbox", "queued", "watching", "done", "dropped"] | None = None
    priority: int | None = Field(default=None, ge=0, le=3)
    notes: str | None = None
    title: str | None = None
    add_tags: list[str] = []
    remove_tags: list[str] = []


class ItemEditByUrlIn(ItemEditIn):
    url: str


class TagOut(BaseModel):
    path: str
    direct: int
    total: int
    color: str | None
    description: str


class TagRenameIn(BaseModel):
    old: str
    new: str


class ViewIn(BaseModel):
    name: str
    query: str
    description: str = ""


class ViewOut(BaseModel):
    name: str
    query: str
    description: str


class WindowNameIn(BaseModel):
    agent_id: str
    window_uid: str
    name: str
    purpose: str = ""


class GroupIn(BaseModel):
    agent_id: str
    query: str
    title: str
