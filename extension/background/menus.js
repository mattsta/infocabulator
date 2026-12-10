// Tab right-click menu: set status / priority / tags on a tab's item.
// The server identifies the item from the URL; this file only renders and forwards.

import { apiGet, apiPost } from "../shared/api.js";
import { loadSettings } from "../shared/settings.js";

const ROOT = "infocab";
const STATUSES = ["inbox", "queued", "watching", "done", "dropped"];
const TOP_TAGS = 15;
let tagItemIds = [];

export function installTabMenu() {
  const add = (props) => browser.menus.create({ contexts: ["tab"], ...props });
  add({ id: ROOT, title: "Infocabulator" });
  add({ id: "status", parentId: ROOT, title: "Status" });
  for (const status of STATUSES) add({ id: `status:${status}`, parentId: "status", title: status });
  add({ id: "priority", parentId: ROOT, title: "Priority" });
  for (const p of [3, 2, 1, 0]) add({ id: `priority:${p}`, parentId: "priority", title: p ? `p${p}` : "none" });
  add({ id: "tags", parentId: ROOT, title: "Add tag" });
  add({ id: "tags:none", parentId: "tags", title: "(no tags yet — add some in the dashboard)", enabled: false });
  add({ id: "sep", parentId: ROOT, type: "separator" });
  add({ id: "organize", parentId: ROOT, title: "Organize in dashboard…" });

  browser.menus.onShown.addListener(refreshTags);
  browser.menus.onClicked.addListener(onClicked);
}

// Rebuild the tag submenu with the most used tags each time the menu opens.
async function refreshTags(info) {
  if (!info.contexts.includes("tab")) return;
  let tags;
  try {
    tags = await apiGet(`/api/tags?top=${TOP_TAGS}`);
  } catch {
    return; // server offline: keep the placeholder
  }
  for (const id of tagItemIds) await browser.menus.remove(id);
  tagItemIds = [];
  if (tags.length) {
    await browser.menus.update("tags:none", { visible: false });
    for (const tag of tags) {
      const id = `tag:${tag.path}`;
      browser.menus.create({ id, parentId: "tags", contexts: ["tab"], title: `#${tag.path}` });
      tagItemIds.push(id);
    }
  }
  browser.menus.refresh();
}

async function onClicked(info, tab) {
  const [kind, value] = String(info.menuItemId).split(/:(.*)/s);
  const edit = { url: tab.url };
  if (kind === "status") edit.status = value;
  else if (kind === "priority") edit.priority = Number(value);
  else if (kind === "tag") edit.add_tags = [value];
  else if (kind === "organize") {
    const item = await apiPost("/api/items/by-url", edit);
    const { serverUrl } = await loadSettings();
    await browser.tabs.create({ url: `${serverUrl}/ui/item?key=${encodeURIComponent(item.key)}` });
    return;
  } else return;
  try {
    await apiPost("/api/items/by-url", edit);
  } catch (err) {
    console.error("infocabulator: menu action failed", err);
  }
}
