import { apiGet } from "../shared/api.js";
import { agentId, loadSettings, originPattern, saveSettings } from "../shared/settings.js";
import { applyTheme } from "../shared/theme.js";

applyTheme();

const form = document.getElementById("form");
const result = document.getElementById("result");

function show(text, ok) {
  result.textContent = text;
  result.className = ok ? "ok" : "err";
}

const settings = await loadSettings();
form.serverUrl.value = settings.serverUrl;
form.token.value = settings.token;
form.machineName.value = settings.machineName;
document.getElementById("agent").textContent = await agentId();

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const serverUrl = form.serverUrl.value.replace(/\/+$/, "");
  // A hub on another machine needs a host permission; ask *before* any other await,
  // while the click still counts as a user action.
  const pattern = (() => {
    try { return originPattern(serverUrl); } catch { return null; }
  })();
  if (pattern) {
    const granted = await browser.permissions.request({ origins: [pattern] });
    if (!granted) {
      show(`Permission to reach ${pattern} was declined; the extension can't talk to that hub.`, false);
      return;
    }
  }
  await saveSettings({
    serverUrl,
    token: form.token.value.trim(),
    machineName: form.machineName.value.trim(),
  });
  try {
    const status = await apiGet("/api/status");
    const bridge = await browser.runtime.sendMessage({ type: "settings-changed" });
    show(
      `Connected to server ${status.version}: ${status.items} items, ${status.open_tabs} open tabs.\n` +
        `Bridge: ${bridge?.state ?? "unknown"}`,
      true,
    );
  } catch (err) {
    show(err.message, false);
  }
});
