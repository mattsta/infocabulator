// Page capture (M7, ADR-0010): send the *rendered* page to the server, which does all
// extraction in Python. Deliberately thin and cheap:
//  - runs when the page is idle, re-captures after changes at most once a minute,
//    and once more when you leave the tab (so late-loading content is included);
//  - skips pages it already sent unchanged, and very large DOMs;
//  - YouTube watch pages are handled by youtube.js (the page HTML can describe the
//    previous video after in-page navigation; the player knows the current one).
(() => {
  if (window.__infocabCapture) return; // injected twice (manifest + startup injection)
  window.__infocabCapture = true;
  if (!/^https?:$/.test(location.protocol)) return;

  const MAX_CHARS = 8 * 1024 * 1024;
  const MIN_GAP_MS = 60_000;
  const SETTLE_MS = 5_000;
  let lastSentAt = 0;
  let lastSignature = "";
  let settleTimer = null;

  function isYouTubeVideo() {
    return /(^|\.)youtube\.com$/.test(location.hostname) && /^\/(watch|shorts\/|live\/)/.test(location.pathname);
  }

  function signature(html) {
    // Cheap change detector: length + samples. Exact dedupe happens server-side.
    const mid = Math.floor(html.length / 2);
    return `${location.href}|${html.length}|${html.slice(0, 64)}|${html.slice(mid, mid + 64)}|${html.slice(-64)}`;
  }

  function capture(reason, { force = false } = {}) {
    if (isYouTubeVideo() || document.visibilityState === "prerender") return;
    const now = Date.now();
    if (!force && now - lastSentAt < MIN_GAP_MS) return;
    const html = document.documentElement.outerHTML;
    if (html.length > MAX_CHARS) return;
    const sig = signature(html);
    if (sig === lastSignature) return;
    lastSignature = sig;
    lastSentAt = now;
    browser.runtime
      .sendMessage({
        type: "page-capture",
        url: location.href,
        title: document.title,
        language: document.documentElement.lang || null,
        html,
        reason,
      })
      .catch(() => {});
  }

  function whenIdle(fn) {
    if ("requestIdleCallback" in window) requestIdleCallback(fn, { timeout: 4000 });
    else setTimeout(fn, 1000);
  }

  // --- reading position (M7.4) -------------------------------------------------------
  let scrolledByUser = false;
  let lastProgressAt = 0;

  function readingFraction() {
    const max = document.documentElement.scrollHeight - window.innerHeight;
    return max > 400 ? Math.min(1, Math.max(0, window.scrollY / max)) : null;
  }

  function reportProgress(force = false) {
    if (!scrolledByUser || isYouTubeVideo()) return;
    const now = Date.now();
    if (!force && now - lastProgressAt < 5000) return;
    const fraction = readingFraction();
    if (fraction === null) return;
    lastProgressAt = now;
    browser.runtime.sendMessage({ type: "page-progress", url: location.href, fraction }).catch(() => {});
  }

  window.addEventListener("wheel", () => (scrolledByUser = true), { passive: true });
  window.addEventListener("touchmove", () => (scrolledByUser = true), { passive: true });
  window.addEventListener("keydown", (e) => {
    if (["PageDown", "PageUp", "ArrowDown", "ArrowUp", " ", "End", "Home"].includes(e.key)) scrolledByUser = true;
  });
  window.addEventListener("scroll", () => reportProgress(), { passive: true });

  // Opened by Infocabulator to resume reading? Scroll back once the layout has settled.
  browser.runtime
    .sendMessage({ type: "page-ready" })
    .then((reply) => {
      if (!reply?.scroll) return;
      setTimeout(() => {
        const max = document.documentElement.scrollHeight - window.innerHeight;
        window.scrollTo({ top: reply.scroll * max, behavior: "instant" });
      }, 800);
    })
    .catch(() => {});

  // First capture once the page has settled.
  setTimeout(() => whenIdle(() => capture("load", { force: true })), 1500);

  // Content changes (single-page apps, lazy loading): settle, then capture.
  const observer = new MutationObserver(() => {
    clearTimeout(settleTimer);
    settleTimer = setTimeout(() => whenIdle(() => capture("idle")), SETTLE_MS);
  });
  observer.observe(document.documentElement, { childList: true, subtree: true, characterData: true });

  // In-page navigation changes the URL without a load.
  let lastUrl = location.href;
  setInterval(() => {
    if (location.href !== lastUrl) {
      lastUrl = location.href;
      setTimeout(() => whenIdle(() => capture("navigate", { force: true })), 2000);
    }
  }, 1000);

  // Leaving the tab: one last look (late content, final state).
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") {
      capture("hidden");
      reportProgress(true);
    }
  });
})();
