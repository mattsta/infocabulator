// YouTube content script — the ONLY source of duration, progress and publish date
// (ADR-0008). Reads YouTube's own in-page player data when a watch page loads or
// is navigated to, and the live playback position once you actually play.
//
// Runs in Firefox's isolated content-script world and reads page objects through
// wrappedJSObject. Guards:
//  - every value is checked against the video id in the URL, so data from the
//    previous video during in-page (SPA) navigation is never attributed wrongly
//  - nothing about position is sent while an ad is showing
//  - position is only sent after real playback (currentTime > 0)
(() => {
  const PERIODIC_MS = 15_000;
  const MIN_GAP_MS = 2_000;
  let lastSent = 0;

  function urlVideoId() {
    const url = new URL(location.href);
    if (url.pathname === "/watch") return url.searchParams.get("v");
    const match = url.pathname.match(/^\/(?:shorts|live)\/([A-Za-z0-9_-]{11})/);
    return match ? match[1] : null;
  }

  function playerElement() {
    for (const id of ["movie_player", "shorts-player"]) {
      const el = document.getElementById(id);
      if (el?.wrappedJSObject?.getVideoData) return el;
    }
    return null;
  }

  // YouTube's own metadata for the current video: what the page already knows.
  function playerResponse(el, id) {
    const candidates = [];
    try {
      candidates.push(el?.wrappedJSObject?.getPlayerResponse?.());
    } catch {}
    try {
      candidates.push(window.wrappedJSObject.ytInitialPlayerResponse); // first page load
    } catch {}
    return candidates.find((r) => r?.videoDetails?.videoId === id) ?? null;
  }

  function livePosition(el, id) {
    if (!el || el.classList.contains("ad-showing")) return null;
    let data;
    try {
      data = el.wrappedJSObject.getVideoData();
    } catch {
      return null;
    }
    if (data?.video_id !== id) return null;
    const video = el.querySelector("video");
    if (!video || !(video.currentTime > 0)) return null; // only after real playback
    return {
      position_sec: video.currentTime,
      duration_sec: Number.isFinite(video.duration) && video.duration > 0 ? video.duration : null,
      playback_rate: video.playbackRate,
      paused: video.paused,
    };
  }

  function read() {
    const id = urlVideoId();
    if (!id) return null;
    const el = playerElement();
    const response = playerResponse(el, id);
    const details = response?.videoDetails;
    const micro = response?.microformat?.playerMicroformatRenderer;
    const live = livePosition(el, id);
    if (!details && !live) return null;

    const length = Number(details?.lengthSeconds);
    return {
      type: "page-meta",
      url: location.href,
      title: details?.title ?? null,
      channel: details?.author ?? null,
      published_at: micro?.publishDate ?? micro?.uploadDate ?? null,
      description: details?.shortDescription || null, // M7: the video's own description
      duration_sec: live?.duration_sec ?? (length > 0 ? length : null),
      position_sec: live?.position_sec ?? null,
      playback_rate: live?.playback_rate ?? null,
      paused: live?.paused ?? null,
    };
  }

  // --- transcripts (M7.2): the video's own captions, fetched in-page like the player does
  const transcriptsSent = new Set();

  function clock(seconds) {
    const s = Math.floor(seconds);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const pad = (n) => String(n).padStart(2, "0");
    return h ? `${h}:${pad(m)}:${pad(s % 60)}` : `${m}:${pad(s % 60)}`;
  }

  async function sendTranscript(response, id) {
    if (transcriptsSent.has(id)) return;
    transcriptsSent.add(id);
    const tracks = [...(response?.captions?.playerCaptionsTracklistRenderer?.captionTracks ?? [])];
    if (!tracks.length) return;
    // manual captions before auto-generated; English first
    const rank = (t) => (t.kind === "asr" ? 2 : 0) + (/^en/.test(t.languageCode ?? "") ? 0 : 1);
    const track = tracks.sort((a, b) => rank(a) - rank(b))[0];
    try {
      const url = new URL(String(track.baseUrl), location.origin);
      url.searchParams.set("fmt", "json3");
      const response = await fetch(url, { credentials: "include" });
      const body = await response.text();
      if (!body.trim()) return; // YouTube now often requires a token: the passive listener covers it
      const data = JSON.parse(body);
      const lines = [];
      for (const event of data.events ?? []) {
        const text = (event.segs ?? []).map((s) => s.utf8 ?? "").join("").replace(/\s+/g, " ").trim();
        if (text) lines.push(`[${clock((event.tStartMs ?? 0) / 1000)}] ${text}`);
      }
      if (lines.length) {
        browser.runtime
          .sendMessage({
            type: "transcript",
            url: location.href,
            language: String(track.languageCode ?? ""),
            auto: track.kind === "asr",
            text: lines.join("\n"),
          })
          .catch(() => {});
      }
    } catch {
      // no captions for this video, or YouTube refused: nothing to send
    }
  }

  function report(force = false) {
    const now = Date.now();
    if (!force && now - lastSent < MIN_GAP_MS) return;
    const message = read();
    if (!message) return;
    const id = urlVideoId();
    const response = playerResponse(playerElement(), id);
    if (response) sendTranscript(response, id);
    lastSent = now;
    browser.runtime.sendMessage(message).catch(() => {});
  }

  // Media events don't bubble, but they can be captured at the document.
  for (const type of ["loadedmetadata", "play", "pause", "seeked", "ended", "ratechange"]) {
    document.addEventListener(type, () => report(true), true);
  }
  // In-page navigation to another video; give the player a moment to swap data.
  document.addEventListener("yt-navigate-finish", () => setTimeout(() => report(true), 1500));
  document.addEventListener("visibilitychange", () => report(true));
  window.addEventListener("pagehide", () => report(true));
  setInterval(() => {
    const video = playerElement()?.querySelector("video");
    if (video && !video.paused) report();
  }, PERIODIC_MS);

  setTimeout(() => report(true), 2000); // initial page load
})();
