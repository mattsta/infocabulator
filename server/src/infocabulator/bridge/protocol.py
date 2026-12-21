"""Wire protocol v1 between extension and server — see docs/protocol.md."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from ..domain.models import ObservedTab, ObservedWindow
from ..domain.time import from_epoch_ms

PROTOCOL_VERSION = 1


class _Message(BaseModel):
    model_config = ConfigDict(extra="ignore")


# --- client → server -------------------------------------------------------------


class Hello(_Message):
    type: Literal["hello"]
    protocol: int
    agent_id: str = Field(min_length=1, max_length=128)
    browser: str = ""
    label: str = ""
    # Optional browser features this agent can drive (additive, M3), e.g. "tab_groups".
    capabilities: list[str] = []
    # Provenance (additive, M4)
    machine: str = Field(default="", max_length=80)
    platform: str = Field(default="", max_length=40)
    # Extension version (additive, M9.4): the doctor flags one older than the server
    version: str = Field(default="", max_length=40)


class TabState(_Message):
    tab_uid: str
    index: int
    url: str
    title: str = ""
    pinned: bool = False
    discarded: bool = False
    active: bool = False
    last_accessed: float | None = None  # epoch milliseconds (Firefox lastAccessed)
    created_at: float | None = None  # epoch ms, stamped by the extension; null = unknown


class WindowState(_Message):
    window_uid: str
    focused: bool = False
    incognito: bool = False
    tabs: list[TabState] = []


class Snapshot(_Message):
    type: Literal["snapshot"]
    windows: list[WindowState]

    def to_observed(self) -> list[ObservedWindow]:
        return [
            ObservedWindow(
                window_uid=w.window_uid,
                focused=w.focused,
                incognito=w.incognito,
                tabs=tuple(
                    ObservedTab(
                        tab_uid=t.tab_uid,
                        index=t.index,
                        url=t.url,
                        title=t.title,
                        pinned=t.pinned,
                        discarded=t.discarded,
                        active=t.active,
                        last_accessed=from_epoch_ms(t.last_accessed),
                        created_at=from_epoch_ms(t.created_at),
                    )
                    for t in w.tabs
                ),
            )
            for w in self.windows
        ]


class CommandResult(_Message):
    type: Literal["command_result"]
    command_id: str
    ok: bool
    error: str | None = None
    data: dict[str, str] | None = None  # e.g. {"window_uid": …} for open_window (M4)


class PageMeta(_Message):
    """What a content script saw inside a loaded page (M2: YouTube player)."""

    type: Literal["page_meta"]
    tab_uid: str | None = None
    url: str
    title: str | None = None
    channel: str | None = None
    published_at: datetime | None = None
    duration_sec: float | None = Field(default=None, ge=0)
    position_sec: float | None = Field(default=None, ge=0)  # only after real playback
    playback_rate: float | None = None
    paused: bool | None = None
    description: str | None = None  # M7: YouTube's own description from the open page
    scroll_fraction: float | None = Field(default=None, ge=0, le=1)  # M7.4: reading position


class PageCapture(_Message):
    """The rendered page, captured by the extension (M7, ADR-0010)."""

    type: Literal["page_capture"]
    tab_uid: str | None = None
    url: str
    title: str | None = None
    language: str | None = None
    html_gz: str | None = None  # base64 of gzip(UTF-8 HTML)
    pdf_gz: str | None = None  # base64 of gzip(PDF bytes) — PDFs open in Firefox's viewer
    reason: str = ""  # load | navigate | idle | hidden | pdf


class Transcript(_Message):
    """A video's captions, fetched in-page by the YouTube script (M7.2)."""

    type: Literal["transcript"]
    url: str
    language: str | None = None
    auto: bool = False  # auto-generated captions
    text: str = Field(max_length=2_000_000)  # one "[m:ss] words" line per caption


class ReadProgress(_Message):
    """Progress of a read_tabs job (M7.5)."""

    type: Literal["read_progress"]
    done: int
    total: int
    failed: int = 0
    finished: bool = False


class IdleState(_Message):
    """Is anyone at this computer? (Firefox idle API, 60 s.) Unloaded tabs are read in the
    background only while idle (M9.6)."""

    type: Literal["idle"]
    state: Literal["active", "idle", "locked"]


AnyClientMessage = (
    Hello
    | Snapshot
    | CommandResult
    | PageMeta
    | PageCapture
    | Transcript
    | ReadProgress
    | IdleState
)
ClientMessage = Annotated[AnyClientMessage, Field(discriminator="type")]
client_message: TypeAdapter[AnyClientMessage] = TypeAdapter(ClientMessage)


# --- server → client ---------------------------------------------------------------


class Welcome(_Message):
    type: Literal["welcome"] = "welcome"
    protocol: int = PROTOCOL_VERSION
    server_version: str
    instance_id: str


CommandOp = Literal[
    "activate",
    "open",
    "set_window_title",
    "group_tabs",
    "ungroup_tabs",
    "close",
    "discard",
    "open_window",
    "reopen",
    "move_tabs",
    "read_tabs",
    "read_tabs_cancel",
]


class Command(_Message):
    """A primitive browser action. The server decides *why*; the extension only does it.

    activate          tab_uid
    open              url
    set_window_title  window_uid, title ("" clears)
    group_tabs        tab_uids, title, color — native Firefox tab group (needs "tab_groups")
    ungroup_tabs      tab_uids
    close             tab_uids                      (M4)
    discard           tab_uids — unload from memory, keep the tab  (M4)
    open_window       urls, title → result data {"window_uid"}     (M4)
    move_tabs         tab_uids, window_uid (absent = new window) → data {"window_uid"}  (M5)
    reopen            urls, indexes, window_uid — undo of a close: tabs back at their
                      positions, unloaded; a new window if that one is gone (M9.2)
    read_tabs         tab_uids, concurrency — load unloaded tabs a few at a time, let them be
                      captured, unload again; progress arrives as `read_progress` (M7.5)
    read_tabs_cancel  stop the current read job
    """

    type: Literal["command"] = "command"
    command_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    op: CommandOp
    tab_uid: str | None = None
    url: str | None = None
    window_uid: str | None = None
    tab_uids: list[str] | None = None
    urls: list[str] | None = None
    # M7.4: where to scroll pages once they load (open: one value; open_window: per url)
    scroll_fraction: float | None = None
    scroll_fractions: list[float | None] | None = None
    indexes: list[int] | None = None  # reopen: tab positions
    concurrency: int | None = None
    title: str | None = None
    color: str | None = None


class ErrorMessage(_Message):
    type: Literal["error"] = "error"
    message: str
