// When was a tab opened? Firefox's WebExtension API doesn't say, so we stamp it.
//
// The stamp is stored with sessions.setTabValue, so it survives restarts. The first
// time we meet a tab we must tell a *new* tab from one that is merely being *restored*
// (or existed before this extension): a restored tab keeps its old lastAccessed, so if
// lastAccessed is more than a minute old we record 0 = "unknown" instead of guessing.

const KEY = "infocab.created";
const FRESH_MS = 60_000;
const cache = new Map(); // tabId -> epoch ms, or 0 for unknown

export async function createdAt(tab) {
  let stamp = cache.get(tab.id);
  if (stamp === undefined) {
    try {
      stamp = await browser.sessions.getTabValue(tab.id, KEY);
    } catch {
      stamp = undefined;
    }
    if (typeof stamp !== "number") {
      const now = Date.now();
      const fresh = tab.lastAccessed === undefined || now - tab.lastAccessed < FRESH_MS;
      stamp = fresh ? now : 0;
      browser.sessions.setTabValue(tab.id, KEY, stamp).catch(() => {});
    }
    cache.set(tab.id, stamp);
  }
  return stamp > 0 ? stamp : null;
}

export function forgetCreated(tabId) {
  cache.delete(tabId);
}
