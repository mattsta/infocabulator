"""Checks that need the real extension in a real Firefox (``make e2e-firefox``)."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .checks import Report
from .firefox import Firefox
from .harness import LiveServer, wait_until

W = "https://en.wikipedia.org/wiki/"
ARTICLE = W + "Risotto"
OTHER = W + "Black_hole"
ARTIFACTS = Path("e2e-artifacts")
PDF = "https://www.w3.org/WAI/ER/tests/xhtml/testfiles/resources/pdf/dummy.pdf"


def _connect(server: LiveServer, ff: Firefox, report: Report) -> str:
    """Install the extension and connect it through its own options page."""
    report.note(f"installed {ff.install_extension()}")
    ff.navigate(ff.extension_url("options/options.html"))
    ff.fill("#serverUrl", server.url)
    ff.fill("#token", server.token)
    ff.fill("#machineName", "Test Firefox")
    ff.click("button[type=submit]")
    hub = server.container.hub
    wait_until(lambda: hub.connected_agents(), 30, "the extension to connect")
    (agent,) = hub.connected_agents()
    message = ""

    def answered() -> bool:
        nonlocal message
        message = ff.content("return document.getElementById('result').textContent")
        return bool(message)

    wait_until(answered, 15, "the options page to report")
    report.note(f"options page: {message.splitlines()[0]}")
    report.expect("Connected to server" in message, f"options page said {message!r}")
    return agent


def _placement(server: LiveServer, url: str):
    views = server.container.store.sessions.placements_for_items([f"url:{url}"])
    return next((v.placement for v in views.get(f"url:{url}", [])), None)


def connect_and_sync(server: LiveServer, ff: Firefox) -> Report:
    report = Report("firefox: connect and sync")
    agent = _connect(server, ff, report)
    ff.open_tab(ARTICLE)
    ff.open_tab(OTHER)
    wait_until(
        lambda: bool(_placement(server, ARTICLE) and _placement(server, OTHER)),
        30,
        "the new tabs to reach the server",
    )
    report.note(f"agent {agent}: server sees {ARTICLE} and {OTHER} as open tabs")
    return report


def _agent(server: LiveServer) -> str:
    return server.container.hub.connected_agents()[0]


def _views(server: LiveServer, key: str):
    return server.container.store.content.views(key)


def _tab_at(ff: Firefox, url: str) -> dict | None:
    return next((t for t in ff.tabs() if t["url"].startswith(url)), None)


def pages_are_read(server: LiveServer, ff: Firefox) -> Report:
    report = Report("firefox: pages are read as they load")
    for url in (ARTICLE, OTHER):
        wait_until(lambda u=url: bool(_views(server, f"url:{u}")), 60, f"capture of {url}")
        (view,) = _views(server, f"url:{url}")[:1]
        report.note(f"{url}: {view.capture.word_count} words, {view.capture.retention.value}")
    server.settle(2)
    hits = server.dashboard().get("/api/search", params={"q": "mode:meaning italian rice dish"})
    top = hits.json()[0]["item"]["url"] if hits.json() else None
    report.note(f"meaning 'italian rice dish' → {top}")
    report.expect(top == ARTICLE, f"meaning search found {top}")
    return report


def pdf_is_read(server: LiveServer, ff: Firefox) -> Report:
    report = Report("firefox: PDF is read")
    ff.open_tab(PDF)
    wait_until(lambda: bool(_views(server, f"url:{PDF}")), 60, "the PDF to be read")
    view = _views(server, f"url:{PDF}")[0]
    report.note(f"PDF: source {view.capture.source}, {view.capture.word_count} words")
    report.expect(view.capture.source == "pdf", f"captured as {view.capture.source}")
    return report


def open_focuses_existing_tab(server: LiveServer, ff: Firefox) -> Report:
    report = Report("firefox: open focuses the existing tab")
    ff.select_tab(OTHER)
    before = len(ff.tabs())
    placement = _placement(server, ARTICLE)
    reply = (
        server.dashboard()
        .post(
            "/ui/open",
            data={"key": f"url:{ARTICLE}", "agent": placement.agent_id, "tab": placement.tab_uid},
        )
        .json()
    )
    report.note(f"server: {reply['action']} ({reply.get('where')})")
    wait_until(lambda: bool((_tab_at(ff, ARTICLE) or {}).get("selected")), 10, "focus")
    report.expect(reply["action"] == "focused", f"action was {reply['action']}")
    report.expect(len(ff.tabs()) == before, "a duplicate tab was opened")
    return report


def reading_position_resumes(server: LiveServer, ff: Firefox) -> Report:
    report = Report("firefox: reading position is kept and resumed")
    key = f"url:{ARTICLE}"
    ff.in_tab(
        ARTICLE,
        """window.dispatchEvent(new WheelEvent('wheel', {deltaY: 100}));
           const max = document.documentElement.scrollHeight - window.innerHeight;
           window.scrollTo(0, max / 2);""",
    )

    def ratio() -> float:
        item = server.container.store.items.get(key)
        return (item.progress_ratio if item else None) or 0.0

    wait_until(lambda: 0.4 < ratio() < 0.6, 30, "the scroll position to reach the server")
    report.note(f"server: read {ratio():.0%}")
    ff.chrome(
        """gBrowser.removeTab(gBrowser.tabs.find(t =>
             t.linkedBrowser.currentURI.spec.startsWith(arguments[0])));""",
        ARTICLE,
    )
    wait_until(lambda: _placement(server, ARTICLE) is None, 30, "the tab close to sync")
    reply = server.dashboard().post("/ui/open", data={"key": key}).json()
    report.note(f"reopen: {reply['action']}")
    wait_until(lambda: _tab_at(ff, ARTICLE) is not None, 30, "the article to reopen")
    script = """const max = document.documentElement.scrollHeight - window.innerHeight;
                return max > 0 ? window.scrollY / max : 0;"""
    position = 0.0

    def resumed() -> bool:
        nonlocal position
        position = ff.in_tab(ARTICLE, script) or 0.0
        return 0.4 < position < 0.6

    wait_until(resumed, 30, "the article to scroll back")
    report.note(f"reopened at {position:.0%}")
    return report


def tab_group_from_server(server: LiveServer, ff: Firefox) -> Report:
    report = Report("firefox: group in browser")
    reply = (
        server.dashboard()
        .post(
            "/api/actions/group",
            json={"agent_id": _agent(server), "query": "site:en.wikipedia.org", "title": "Wiki"},
        )
        .json()
    )
    report.note(f"server: {reply}")
    wait_until(lambda: any(t["group"] == "Wiki" for t in ff.tabs()), 15, "a Firefox tab group")
    grouped = [t["url"] for t in ff.tabs() if t["group"] == "Wiki"]
    report.note(f"Firefox group 'Wiki': {len(grouped)} tabs")
    report.expect(all("wikipedia.org" in u for u in grouped), f"wrong tabs grouped: {grouped}")
    return report


def unloaded_tabs_are_read(server: LiveServer, ff: Firefox) -> Report:
    report = Report("firefox: read unloaded tabs")
    lazy = W + "Galaxy"
    ff.chrome(
        """gBrowser.addTab(arguments[0], {createLazyBrowser: true,
             triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal()});""",
        lazy,
    )
    wait_until(lambda: _placement(server, lazy) is not None, 30, "the unloaded tab to sync")
    report.expect(not _views(server, f"url:{lazy}"), "unloaded tab was read before asked")
    server.dashboard().post("/ui/content/read", data={"agent_id": _agent(server)})
    wait_until(lambda: bool(_views(server, f"url:{lazy}")), 90, "the unloaded tab to be read")
    report.note(f"{lazy}: read ({_views(server, f'url:{lazy}')[0].capture.word_count} words)")
    wait_until(lambda: bool((_tab_at(ff, lazy) or {}).get("discarded")), 30, "re-unload")
    report.note("tab unloaded again afterwards")
    return report


PLAYER_STATE = """
const v = document.querySelector('video');
const pr = window.wrappedJSObject?.ytInitialPlayerResponse ?? window.ytInitialPlayerResponse;
const tracks = pr?.captions?.playerCaptionsTracklistRenderer?.captionTracks ?? [];
const paths = [...new Set(performance.getEntriesByType('resource')
  .map(e => new URL(e.name)).filter(u => u.hostname.endsWith('youtube.com'))
  .map(u => u.pathname))].slice(0, 25);
return {time: v?.currentTime, paused: v?.paused, ready: v?.readyState,
        playability: pr?.playabilityStatus?.status, tracks: tracks.map(t => t.languageCode),
        consent: location.hostname, paths};
"""


def _shape(body: str) -> str:
    """Keys that look transcript-related, and the first object carrying a start time."""
    try:
        data = json.loads(body)
    except ValueError:
        return f"{len(body)} bytes, not JSON: {body[:120]!r}"
    keys: dict[str, int] = {}
    sample = None

    def walk(node: object) -> None:
        nonlocal sample
        if isinstance(node, list):
            for child in node:
                walk(child)
        elif isinstance(node, dict):
            for key, child in node.items():
                if re.search(r"(?i)transcript|segment|cue", key):
                    keys[key] = keys.get(key, 0) + 1
                if sample is None and re.search(r"(?i)start(ms|offset|time)", key):
                    sample = json.dumps(node)[:400]
                walk(child)

    walk(data)
    return f"{len(body)} bytes; keys {dict(list(keys.items())[:12])}; sample {sample}"


def youtube_transcript(server: LiveServer, ff: Firefox) -> Report:
    report = Report("firefox: YouTube transcript is kept")
    video = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    ff.record_responses(r"youtube\.com/(api/timedtext|youtubei/v1/get_(transcript|panel))")
    ff.open_tab(video, select=True)
    time.sleep(8)
    clicked = ff.in_tab(
        video,
        """const v = document.querySelector('video');
           if (v) { v.muted = true; v.play().catch(() => {}); }
           const b = document.querySelector('.ytp-subtitles-button');
           if (!b) return 'no captions button';
           if (b.getAttribute('aria-pressed') !== 'true') b.click();
           return 'captions ' + b.getAttribute('aria-pressed');""",
    )
    report.note(f"player: {clicked}")

    def transcript() -> bool:
        return any(v.capture.source == "transcript" for v in _views(server, "yt:dQw4w9WgXcQ"))

    requests = """return performance.getEntriesByType('resource')
        .filter(e => /timedtext|get_transcript/.test(e.name))
        .map(e => e.name.split('?')[0].split('/').pop() + ' ' + e.encodedBodySize + 'B');"""
    try:
        wait_until(transcript, 30, "a transcript from captions")
    except TimeoutError:
        report.note(f"captions requests seen: {ff.in_tab(video, requests)}")
        panel = ff.in_tab(
            video,
            """document.querySelector('#description-inline-expander #expand')?.click();
               const b = document.querySelector(
                 'ytd-video-description-transcript-section-renderer button');
               if (!b) return 'no Show transcript button';
               b.click(); return 'opened Show transcript';""",
        )
        report.note(f"panel: {panel}")
        try:
            wait_until(transcript, 30, "a transcript from the panel")
        finally:
            report.note(f"all requests seen: {ff.in_tab(video, requests)}")
            report.note(f"player state: {ff.in_tab(video, PLAYER_STATE)}")
            for i, response in enumerate(ff.recorded()):
                report.note(f"response {response['url'].split('?')[0]}: {_shape(response['body'])}")
                saved = ARTIFACTS / f"youtube-response-{i}.txt"
                saved.parent.mkdir(exist_ok=True)
                saved.write_text(response["body"])
    report.note("transcript stored for yt:dQw4w9WgXcQ")
    return report


def undo_reopens_closed_tab(server: LiveServer, ff: Firefox) -> Report:
    report = Report("firefox: undo reopens a closed tab")
    url = W + "Neapolitan_pizza"
    ff.open_tab(url)
    ff.open_tab(url)
    wait_until(
        lambda: len([t for t in ff.tabs() if t["url"].startswith(url)]) == 2, 30, "two copies"
    )
    wait_until(
        lambda: (
            len(
                server.container.store.sessions.placements_for_items([f"url:{url}"]).get(
                    f"url:{url}", []
                )
            )
            == 2
        ),
        30,
        "both copies to sync",
    )
    client = server.dashboard()
    client.post("/ui/duplicates/close", data={"key": f"url:{url}"})
    wait_until(
        lambda: len([t for t in ff.tabs() if t["url"].startswith(url)]) == 1, 15, "one copy closed"
    )
    action = server.container.journal.recent()[0]
    report.note(f"closed a duplicate; journal: {action.summary!r}")
    client.post("/ui/undo", data={"id": action.id, "back": "/ui/activity"})
    wait_until(
        lambda: len([t for t in ff.tabs() if t["url"].startswith(url)]) == 2,
        20,
        "the tab to come back",
    )
    report.note("undo reopened it in the same window")
    return report


def background_reading(server: LiveServer, ff: Firefox) -> Report:
    report = Report("firefox: background reading while idle")
    hub = server.container.hub
    agent = _agent(server)
    connection = hub._connections[agent]
    wait_until(lambda: connection.idle_reported, 30, "the extension to report its idle state")
    report.note(f"extension reports idle state: {connection.idle}")
    lazy = W + "Galaxy_rotation_curve"
    ff.chrome(
        """gBrowser.addTab(arguments[0], {createLazyBrowser: true,
             triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal()});""",
        lazy,
    )
    wait_until(lambda: _placement(server, lazy) is not None, 30, "the unloaded tab to sync")
    hub.set_idle(agent, "idle")  # stand in for walking away from the computer
    done = server.run(server.container.trickle.tick())
    report.note(f"trickle: {done.get(agent)}")
    wait_until(lambda: bool(_views(server, f"url:{lazy}")), 90, "the trickle to read it")
    report.note(f"read {lazy} in the background")
    return report


def sidebar_in_eva(server: LiveServer, ff: Firefox) -> Report:
    report = Report("firefox: sidebar in eva, theme shared with the dashboard")
    client = server.dashboard()
    hits = client.get("/api/search", params={"q": "is:open"}).json()
    report.expect(bool(hits), "no open page to search for")
    word = max(hits[0]["item"]["display_title"].split(), key=len)
    # its own tab: navigating the selected tab would close a page other checks rely on
    sidebar = ff.extension_url("sidebar/sidebar.html")
    ff.open_tab(sidebar, select=True)
    wait_until(lambda: any(t["url"] == sidebar for t in ff.tabs()), 10, "the sidebar tab")
    ff.switch_to(sidebar)
    theme = "return document.querySelector('.eva-shell').dataset.theme"
    results = "return document.querySelectorAll('#results li').length"

    def search() -> None:
        wait_until(lambda: ff.content("return !!document.querySelector('#query')"), 10, "sidebar")
        ff.fill("#query", word)
        wait_until(lambda: ff.content(results) > 0, 15, f"sidebar results for {word!r}")

    wait_until(
        lambda: ff.content("return !!document.querySelector('.eva-shell')"), 10, "the sidebar"
    )
    report.expect(ff.content(theme) == "original", "sidebar didn't start in the default theme")
    search()
    ff.screenshot(ARTIFACTS / "sidebar-original.png")
    client.post("/ui/theme", data={"theme": "modern"})
    ff.navigate(ff.extension_url("sidebar/sidebar.html"))  # this tab is the sidebar's own
    wait_until(lambda: ff.content(theme) == "modern", 10, "the sidebar to take the theme")
    search()
    ff.screenshot(ARTIFACTS / "sidebar-modern.png")
    client.post("/ui/theme", data={"theme": "original"})
    report.note(f"searched {word!r} in eva; switched to Modern when the dashboard did")
    return report


CHECKS = {
    "connect": connect_and_sync,
    "pages": pages_are_read,
    "pdf": pdf_is_read,
    "open-focuses": open_focuses_existing_tab,
    "reading-resume": reading_position_resumes,
    "group": tab_group_from_server,
    "read-unloaded": unloaded_tabs_are_read,
    "transcript": youtube_transcript,
    "undo": undo_reopens_closed_tab,
    "trickle": background_reading,
    "sidebar": sidebar_in_eva,
}


def run(server: LiveServer, ff: Firefox, names: list[str]) -> list[str]:
    failed = []
    for name in names:
        print(f"== firefox {name}", flush=True)
        started = time.monotonic()
        try:
            CHECKS[name](server, ff)
            print(f"   ok ({time.monotonic() - started:.0f}s)")
        except Exception as error:  # report every failure, keep going
            failed.append(name)
            print(f"   FAILED: {type(error).__name__}: {error}")
    return failed
