import { apiGet } from "../shared/api.js";
import { agentId, loadSettings, saveSettings } from "../shared/settings.js";

const form = document.getElementById("form");
const result = document.getElementById("result");

function show(text, ok) {
  result.textContent = text;
  result.className = ok ? "ok" : "err";
}

const settings = await loadSettings();
form.serverUrl.value = settings.serverUrl;
form.token.value = settings.token;
document.getElementById("agent").textContent = await agentId();

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  await saveSettings({
    serverUrl: form.serverUrl.value.replace(/\/+$/, ""),
    token: form.token.value.trim(),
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
