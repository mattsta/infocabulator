// Reading positions to restore (M7.4): set when the server opens a page for you,
// taken by the page's capture script once it has loaded.
const pending = new Map(); // tabId -> scroll fraction

export function setResume(tabId, fraction) {
  if (typeof fraction === "number" && fraction > 0) pending.set(tabId, fraction);
}

export function takeResume(tabId) {
  const fraction = pending.get(tabId);
  pending.delete(tabId);
  return fraction ?? null;
}

export function forgetResume(tabId) {
  pending.delete(tabId);
}
