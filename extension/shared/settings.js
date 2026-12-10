// Persistent extension settings + this profile's agent identity (ADR-0006).

const DEFAULTS = Object.freeze({
  serverUrl: "http://127.0.0.1:8737",
  token: "",
  machineName: "", // e.g. "Studio Mac" — shown everywhere this browser's tabs appear (M4)
});

const LOCAL_HOSTS = new Set(["127.0.0.1", "localhost", "[::1]"]);

// Host permission pattern needed to reach a hub on another machine (M4).
export function originPattern(serverUrl) {
  const url = new URL(serverUrl);
  return LOCAL_HOSTS.has(url.hostname) ? null : `${url.protocol}//${url.hostname}/*`;
}

export async function loadSettings() {
  const stored = await browser.storage.local.get(Object.keys(DEFAULTS));
  return { ...DEFAULTS, ...stored };
}

export async function saveSettings(patch) {
  await browser.storage.local.set(patch);
}

export async function agentId() {
  const { agentId } = await browser.storage.local.get("agentId");
  if (agentId) return agentId;
  const fresh = crypto.randomUUID();
  await browser.storage.local.set({ agentId: fresh });
  return fresh;
}
