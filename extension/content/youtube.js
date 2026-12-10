// YouTube content script: report the real player state (duration, position, rate)
// for the video this tab is showing. Runs in Firefox's isolated content-script
// world; reads player data through wrappedJSObject (Xray vision).
//
// Guards against the two classic sources of wrong data:
//  - ads: the <video> element plays the ad, so nothing is sent while an ad shows
//  - SPA navigation: the URL changes before the player swaps videos, so data is
//    only sent when the player's own video id matches the URL's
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

  function player() {
    for (const id of ["movie_player", "shorts-player"]) {
      const el = document.getElementById(id);
      if (el?.wrappedJSObject?.getVideoData) return el;
    }
    return null;
  }

  function read() {
    const id = urlVideoId();
    const el = player();
    if (!id || !el || el.classList.contains("ad-showing")) return null;
    let data;
    try {
      data = el.wrappedJSObject.getVideoData();
    } catch {
      return null;
    }
    if (!data || data.video_id !== id) return null;
    const video = el.querySelector("video");
    if (!video || !Number.isFinite(video.duration) || video.duration <= 0) return null;
    return {
      type: "page-meta",
      url: location.href,
      title: data.title || null,
      channel: data.author || null,
      duration_sec: video.duration,
      position_sec: video.currentTime,
      playback_rate: video.playbackRate,
      paused: video.paused,
    };
  }

  function report(force = false) {
    const now = Date.now();
    if (!force && now - lastSent < MIN_GAP_MS) return;
    const message = read();
    if (!message) return;
    lastSent = now;
    browser.runtime.sendMessage(message).catch(() => {});
  }

  // Media events don't bubble, but they can be captured at the document.
  for (const type of ["loadedmetadata", "pause", "seeked", "ended", "ratechange"]) {
    document.addEventListener(type, () => report(true), true);
  }
  document.addEventListener("yt-navigate-finish", () => setTimeout(() => report(true), 1500));
  document.addEventListener("visibilitychange", () => report(true));
  window.addEventListener("pagehide", () => report(true));
  setInterval(() => {
    const video = player()?.querySelector("video");
    if (video && !video.paused) report();
  }, PERIODIC_MS);

  setTimeout(() => report(true), 3000);
})();
