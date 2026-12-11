import assert from "node:assert/strict";
import test from "node:test";

// A tiny fake of the parts of the WebExtension API the reader uses.
function fakeBrowser(tabs) {
  const log = [];
  globalThis.browser = {
    tabs: {
      get: async (id) => ({ ...tabs[id] }),
      reload: async (id) => { log.push(["reload", id]); tabs[id].discarded = false; },
      update: async () => {},
      discard: async (id) => { log.push(["discard", id]); tabs[id].discarded = true; },
    },
  };
  return log;
}

test("reads at most N at once, waits for capture, unloads again", async () => {
  const { Reader } = await import("../background/reader.js");
  const tabs = Object.fromEntries([1, 2, 3, 4, 5].map((id) => [id, { id, discarded: true, active: false, url: "https://x/" + id }]));
  const log = fakeBrowser(tabs);
  const progress = [];
  const reader = new Reader({ report: (p) => progress.push(p) });
  let loaded = 0, maxLoaded = 0;
  const realReload = globalThis.browser.tabs.reload;
  globalThis.browser.tabs.reload = async (id) => {
    await realReload(id);
    loaded++; maxLoaded = Math.max(maxLoaded, loaded);
    setTimeout(() => { reader.captured(id); loaded--; }, 5);
  };
  reader.start([1, 2, 3, 4, 5], 2);
  while (reader.running) await new Promise((r) => setTimeout(r, 20));
  assert.equal(maxLoaded, 2);
  assert.deepEqual(log.filter(([op]) => op === "discard").map(([, id]) => id).sort(), [1, 2, 3, 4, 5]);
  assert.deepEqual(progress.at(-1), { done: 5, total: 5, failed: 0, finished: true });
  assert.ok(Object.values(tabs).every((t) => t.discarded));
});
