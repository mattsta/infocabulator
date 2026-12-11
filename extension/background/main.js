// Wiring: browser events → debounced snapshots → server; server commands → browser.

import { ServerBridge } from "./bridge.js";
import { focusTab, makeCommandHandler } from "./commands.js";
import { forgetCreated } from "./created.js";
import { forgetResume, takeResume } from "./resume.js";
import { IdentityRegistry } from "./identity.js";
import { installTabMenu } from "./menus.js";
import { collectSnapshot } from "./snapshot.js";

const DEBOUNCE_MS = 750;
const MAX_WAIT_MS = 5_000;

const identity = new IdentityRegistry();
const bridge = new ServerBridge({
  onConnected: () => scheduleSnapshot({ immediate: true }),
  onCommand: makeCommandHandler(identity),
});

// --- debounced snapshot scheduling -------------------------------------------
let debounceTimer = null;
let firstPendingAt = null;

function scheduleSnapshot({ immediate = false } = {}) {
  const now = Date.now();
  firstPendingAt ??= now;
  clearTimeout(debounceTimer);
  const waited = now - firstPendingAt;
  const delay = immediate ? 0 : Math.max(0, Math.min(DEBOUNCE_MS, MAX_WAIT_MS - waited));
  debounceTimer = setTimeout(sendSnapshot, delay);
}

async function sendSnapshot() {
  firstPendingAt = null;
  if (bridge.status.state !== "connected") return; // a fresh one is sent on (re)connect
  try {
    bridge.send(await collectSnapshot(identity));
  } catch (err) {
    console.error("infocabulator: snapshot failed", err);
  }
}

// --- browser events ------------------------------------------------------------
const changed = () => scheduleSnapshot();

browser.tabs.onCreated.addListener(changed);
browser.tabs.onMoved.addListener(changed);
browser.tabs.onAttached.addListener(changed);
browser.tabs.onDetached.addListener(changed);
browser.tabs.onActivated.addListener(changed);
browser.tabs.onUpdated.addListener(changed, {
  properties: ["url", "title", "discarded", "pinned", "status"],
});
browser.tabs.onRemoved.addListener((tabId) => {
  identity.tabs.forget(tabId);
  forgetCreated(tabId);
  forgetResume(tabId);
  changed();
});
browser.windows.onCreated.addListener(changed);
// Focus changes matter for attention time (M6), including leaving Firefox entirely.
browser.windows.onFocusChanged.addListener(changed);
browser.windows.onRemoved.addListener((windowId) => {
  identity.windows.forget(windowId);
  changed();
});

// --- messages from the sidebar / options page ------------------------------------
browser.runtime.onMessage.addListener(async (message, sender) => {
  switch (message?.type) {
    case "get-status":
      return bridge.status;
    case "activate-tab": {
      const tabId = identity.tabs.idFor(message.tab_uid);
      if (tabId === undefined) return { ok: false };
      await focusTab(tabId);
      return { ok: true };
    }
    case "page-capture": {
      // From content/capture.js: gzip the rendered HTML and forward it (M7).
      if (sender?.tab?.id === undefined || sender.tab.incognito) return;
      const { type: _ignored, html, ...rest } = message;
      bridge.send({
        type: "page_capture",
        tab_uid: await identity.tabs.uidFor(sender.tab.id),
        html_gz: await gzipBase64(html),
        ...rest,
      });
      return;
    }
    case "page-ready":
      // capture.js asks once per load whether to restore a reading position (M7.4)
      return { scroll: sender?.tab?.id === undefined ? null : takeResume(sender.tab.id) };
    case "page-progress":
      if (sender?.tab?.incognito) return;
      bridge.send({ type: "page_meta", url: message.url, scroll_fraction: message.fraction });
      return;
    case "page-meta": {
      // From the YouTube content script; attach this tab's stable uid and forward.
      if (sender?.tab?.id === undefined) return;
      const { type: _ignored, ...meta } = message;
      bridge.send({ type: "page_meta", tab_uid: await identity.tabs.uidFor(sender.tab.id), ...meta });
      return;
    }
    case "settings-changed":
      await bridge.reconnect();
      return bridge.status;
  }
});

installTabMenu();
bridge.connect();
injectCaptureIntoOpenTabs();

// Content scripts declared in the manifest only reach pages loaded *after* the
// extension starts; already-loaded tabs get the capture script injected once.
async function injectCaptureIntoOpenTabs() {
  const tabs = await browser.tabs.query({ discarded: false });
  for (const tab of tabs) {
    if (!/^https?:/.test(tab.url ?? "")) continue;
    browser.tabs.executeScript(tab.id, { file: "/content/capture.js", runAt: "document_idle" }).catch(() => {});
  }
}

async function gzipBase64(text) {
  const stream = new Blob([text]).stream().pipeThrough(new CompressionStream("gzip"));
  const bytes = new Uint8Array(await new Response(stream).arrayBuffer());
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return btoa(binary);
}
