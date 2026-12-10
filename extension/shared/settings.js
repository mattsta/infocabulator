// Persistent extension settings + this profile's agent identity (ADR-0006).

const DEFAULTS = Object.freeze({
  serverUrl: "http://127.0.0.1:8737",
  token: "",
});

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
