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
            index=p.index,
            discarded=p.discarded,
            pinned=p.pinned,
            active=p.active,
        )


class HitOut(BaseModel):
    item: ItemOut
    placements: list[PlacementOut]
    is_open: bool

    @classmethod
    def of(cls, hit: SearchHit) -> HitOut:
        return cls(
            item=ItemOut.of(hit.item),
            placements=[PlacementOut.of(p) for p in hit.placements],
            is_open=hit.is_open,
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
    items: int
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
