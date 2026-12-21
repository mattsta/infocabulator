// Search-as-you-type over the server index; Enter/click jumps to the tab.

import { apiGet, apiPost } from "../shared/api.js";
import { agentId, loadSettings } from "../shared/settings.js";
import { applyTheme } from "../shared/theme.js";

applyTheme();

const $query = document.getElementById("query");
const $results = document.getElementById("results");
const $status = document.getElementById("status");

const myAgent = await agentId();
let hits = [];
let selected = 0;
let inFlight = null;
let debounce = null;

function setStatus(text, isError = false) {
  $status.textContent = text;
  $status.classList.toggle("error", isError);
}

function formatDuration(sec) {
  if (!sec) return "";
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = String(sec % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}

function localPlacement(hit) {
  return hit.placements.find((p) => p.agent_id === myAgent && p.window_open);
}

function render() {
  $results.replaceChildren(
    ...hits.map((hit, i) => {
      const { item } = hit;
      const here = localPlacement(hit);
      const li = document.createElement("li");
      li.setAttribute("role", "option");
      li.setAttribute("aria-selected", String(i === selected));
      li.className = here ? "open" : "closed";

      const title = document.createElement("span");
      title.className = "title";
      const dot = document.createElement("span");
      dot.className = "dot";
      title.append(dot, item.display_title);

      const site = (() => {
        try { return new URL(item.url).hostname.replace(/^www\./, ""); } catch { return ""; }
      })();
      const where = here
        ? `${here.window_label} #${here.index + 1}${here.discarded ? " (unloaded)" : ""}`
        : hit.is_open
          ? `on ${hit.placements.find((p) => p.window_open)?.where ?? "another browser"}`
          : "not open";
      const meta = document.createElement("div");
      meta.className = "meta";
      const length = item.progress_sec && item.duration_sec
        ? `${formatDuration(item.progress_sec)} / ${formatDuration(item.duration_sec)}`
        : formatDuration(item.duration_sec);
      const organized = [
        item.status !== "inbox" ? item.status : "",
        item.priority ? `p${item.priority}` : "",
        ...item.tags.map((t) => `#${t}`),
      ].filter(Boolean).join(" ");
      meta.textContent = [item.channel || site, length, organized, where]
        .filter(Boolean)
        .join(" · ");

      li.append(title, meta);
      if (hit.match && hit.match.kind !== "title") {
        const why = document.createElement("div");
        why.className = "why";
        if (hit.match.kind === "text") {
          // \u0002 … \u0003 mark the matched words; render them as <mark> safely
          for (const [i, part] of hit.match.snippet.split(/[\u0002\u0003]/).entries()) {
            const node = i % 2 ? document.createElement("mark") : document.createTextNode(part);
            if (i % 2) node.textContent = part;
            why.append(node);
          }
        } else {
          why.textContent = `by meaning${hit.match.label ? ` · “${hit.match.label}”` : ""} · ${hit.match.score.toFixed(2)}`;
        }
        li.append(why);
      }
      li.addEventListener("click", (event) => choose(i, { move: event.shiftKey }));
      li.title = here ? "Click: focus · Shift+click: move here (close elsewhere)" : "Click: open here · Shift+click: move here (close elsewhere)";
      return li;
    }),
  );
}

async function search() {
  inFlight?.abort();
  inFlight = new AbortController();
  const q = $query.value.trim();
  try {
    hits = await apiGet(`/api/search?limit=60&q=${encodeURIComponent(q)}`, { signal: inFlight.signal });
    selected = 0;
    render();
    setStatus(hits.length ? `${hits.length} result${hits.length === 1 ? "" : "s"}` : q ? "No matches" : "");
  } catch (err) {
    if (err.name === "AbortError") return;
    hits = [];
    render();
    setStatus(err.message, true);
  }
}

// Enter/click: focus it here, or bring it here (resuming videos).
// Shift+Enter/Shift+click: *move* it here — also close it on other machines.
async function choose(index, { move = false } = {}) {
  const hit = hits[index];
  if (!hit) return;
  const here = localPlacement(hit);
  if (here && !move) {
    const res = await browser.runtime.sendMessage({ type: "activate-tab", tab_uid: here.tab_uid });
    if (res?.ok) return;
  }
  try {
    const report = await apiPost("/api/actions/summon", {
      item_key: hit.item.key,
      to_agent: myAgent,
      close_elsewhere: move,
    });
    if (report.opened.ok) {
      if (move) setStatus(`Moved here; closed ${report.closed.filter((c) => c.ok || c.queued).length} elsewhere`);
      return;
    }
  } catch {
    // server unreachable: fall back to opening locally
  }
  await browser.tabs.create({ url: hit.item.url });
}

$query.addEventListener("input", () => {
  clearTimeout(debounce);
  debounce = setTimeout(search, 120);
});

$query.addEventListener("keydown", (event) => {
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    const step = event.key === "ArrowDown" ? 1 : -1;
    selected = Math.max(0, Math.min(hits.length - 1, selected + step));
    render();
    $results.children[selected]?.scrollIntoView({ block: "nearest" });
  } else if (event.key === "Enter") {
    event.preventDefault();
    choose(selected, { move: event.shiftKey });
  } else if (event.key === "Escape") {
    $query.value = "";
    search();
  }
});

document.getElementById("dashboard").addEventListener("click", async (event) => {
  event.preventDefault();
  const { serverUrl, token } = await loadSettings();
  browser.tabs.create({ url: `${serverUrl}/ui/login?token=${encodeURIComponent(token)}` });
});
document.getElementById("options").addEventListener("click", (event) => {
  event.preventDefault();
  browser.runtime.openOptionsPage();
});

browser.runtime.onMessage.addListener((message) => {
  if (message?.type === "bridge-status" && message.status.state !== "connected") {
    setStatus(`Bridge: ${message.status.state} — ${message.status.detail}`, true);
  }
});

const bridgeStatus = await browser.runtime.sendMessage({ type: "get-status" });
if (bridgeStatus && bridgeStatus.state !== "connected") {
  setStatus(`Bridge: ${bridgeStatus.state} — ${bridgeStatus.detail}`, true);
}
search();
