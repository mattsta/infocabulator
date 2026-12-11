// Read unloaded tabs (M7.5): load a few at a time in the background, wait until the
// page has been captured (or a timeout), then unload it again. Never activates tabs.

const CAPTURE_TIMEOUT_MS = 25_000;
const AFTER_LOAD_MS = 6_000; // pages capture ~1.5 s after settling; give them time

export class Reader {
  #queue = [];
  #active = 0;
  #done = 0;
  #failed = 0;
  #total = 0;
  #concurrency = 3;
  #waiting = new Map(); // tabId -> resolve
  #cancelled = false;

  constructor({ report }) {
    this.report = report; // (progress) => void
  }

  get running() {
    return this.#active > 0 || this.#queue.length > 0;
  }

  start(tabIds, concurrency = 3) {
    this.#queue = [...tabIds];
    this.#total = tabIds.length;
    this.#done = this.#failed = 0;
    this.#concurrency = concurrency;
    this.#cancelled = false;
    this.#progress();
    for (let i = 0; i < concurrency; i++) this.#next();
  }

  cancel() {
    this.#cancelled = true;
    this.#total -= this.#queue.length;
    this.#queue = [];
    this.#progress();
  }

  // Called by main.js when a tab sends a capture/page-meta: that tab has been read.
  captured(tabId) {
    this.#waiting.get(tabId)?.();
  }

  async #next() {
    const tabId = this.#queue.shift();
    if (tabId === undefined) {
      if (this.#active === 0) this.#progress();
      return;
    }
    this.#active++;
    try {
      await this.#read(tabId);
      this.#done++;
    } catch {
      this.#failed++;
    } finally {
      this.#active--;
      this.#progress();
      if (!this.#cancelled) this.#next();
    }
  }

  async #read(tabId) {
    const tab = await browser.tabs.get(tabId);
    if (!tab.discarded) return; // loaded meanwhile: its own capture covers it
    const captured = new Promise((resolve) => this.#waiting.set(tabId, resolve));
    const timeout = new Promise((_, reject) => setTimeout(() => reject(new Error("timeout")), CAPTURE_TIMEOUT_MS));
    try {
      await browser.tabs.reload(tabId).catch(() => browser.tabs.update(tabId, { url: tab.url }));
      await Promise.race([captured, timeout]);
      await new Promise((r) => setTimeout(r, AFTER_LOAD_MS / 3)); // let a final capture flush
    } finally {
      this.#waiting.delete(tabId);
      const now = await browser.tabs.get(tabId).catch(() => null);
      if (now && !now.active) await browser.tabs.discard(tabId).catch(() => {});
    }
  }

  #progress() {
    this.report({
      done: this.#done,
      total: this.#total,
      failed: this.#failed,
      finished: !this.running || this.#cancelled,
    });
  }
}
