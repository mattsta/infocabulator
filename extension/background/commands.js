// Execute server → browser commands (docs/protocol.md). Each op is one primitive
// browser action; all decisions about *why* are made by the server.

import { setResume } from "./resume.js";

export async function focusTab(tabId) {
  const tab = await browser.tabs.update(tabId, { active: true });
  await browser.windows.update(tab.windowId, { focused: true });
}

// Optional features this browser can drive, reported in `hello`.
export function capabilities() {
  const caps = [];
  if (typeof browser.tabs.group === "function" && browser.tabGroups) caps.push("tab_groups");
  return caps;
}

export function makeCommandHandler(identity, reader) {
  const tabId = (uid) => {
    const id = identity.tabs.idFor(uid);
    if (id === undefined) throw new Error(`unknown tab ${uid}`);
    return id;
  };

  return async function handle(command) {
    switch (command.op) {
      case "activate":
        await focusTab(tabId(command.tab_uid));
        return;
      case "open": {
        const tab = await browser.tabs.create({ url: command.url });
        setResume(tab.id, command.scroll_fraction);
        return;
      }
      case "set_window_title": {
        const windowId = identity.windows.idFor(command.window_uid);
        if (windowId === undefined) throw new Error(`unknown window ${command.window_uid}`);
        await browser.windows.update(windowId, {
          titlePreface: command.title ? `${command.title} — ` : "",
        });
        return;
      }
      case "group_tabs": {
        const tabIds = command.tab_uids.map((uid) => identity.tabs.idFor(uid)).filter((id) => id !== undefined);
        if (!tabIds.length) throw new Error("none of the tabs are open");
        const groupId = await browser.tabs.group({ tabIds });
        await browser.tabGroups.update(groupId, {
          title: command.title ?? "",
          ...(command.color ? { color: command.color } : {}),
        });
        return;
      }
      case "close": {
        const tabIds = command.tab_uids.map((uid) => identity.tabs.idFor(uid)).filter((id) => id !== undefined);
        if (!tabIds.length) throw new Error("none of the tabs are open");
        await browser.tabs.remove(tabIds);
        return;
      }
      case "discard": {
        const tabIds = command.tab_uids.map((uid) => identity.tabs.idFor(uid)).filter((id) => id !== undefined);
        if (!tabIds.length) throw new Error("none of the tabs are open");
        await browser.tabs.discard(tabIds);
        return;
      }
      case "reopen": {
        // Undo of a close (M9.2): put tabs back where they were, unloaded (nothing starts
        // playing); into a new window when the original one is gone.
        let windowId = command.window_uid ? identity.windows.idFor(command.window_uid) : undefined;
        const urls = command.urls ?? [];
        const indexes = command.indexes ?? [];
        if (windowId === undefined) {
          const win = await browser.windows.create({ url: urls[0], focused: false });
          windowId = win.id;
          for (const url of urls.slice(1)) {
            await browser.tabs.create({ windowId, url, active: false, discarded: true })
              .catch(() => browser.tabs.create({ windowId, url, active: false }));
          }
        } else {
          for (const [i, url] of urls.entries()) {
            const at = indexes[i] ?? undefined;
            await browser.tabs.create({ windowId, url, index: at, active: false, discarded: true })
              .catch(() => browser.tabs.create({ windowId, url, index: at, active: false }));
          }
        }
        return { window_uid: await identity.windows.uidFor(windowId) };
      }
      case "open_window": {
        // Open with lazy (unloaded) tabs except the first, so 40 videos don't all start at once.
        const [first, ...rest] = command.urls;
        const scrolls = command.scroll_fractions ?? [];
        const win = await browser.windows.create({ url: first });
        setResume(win.tabs?.[0]?.id, scrolls[0]);
        for (const [i, url] of rest.entries()) {
          const tab = await browser.tabs
            .create({ windowId: win.id, url, active: false, discarded: true })
            .catch(() => browser.tabs.create({ windowId: win.id, url, active: false }));
          setResume(tab.id, scrolls[i + 1]); // applied whenever that tab is first loaded
        }
        if (command.title) await browser.windows.update(win.id, { titlePreface: `${command.title} — ` });
        return { window_uid: await identity.windows.uidFor(win.id) };
      }
      case "move_tabs": {
        const tabIds = command.tab_uids.map((uid) => identity.tabs.idFor(uid)).filter((id) => id !== undefined);
        if (!tabIds.length) throw new Error("none of the tabs are open");
        let windowId = command.window_uid ? identity.windows.idFor(command.window_uid) : undefined;
        if (windowId === undefined) {
          const win = await browser.windows.create({ tabId: tabIds.shift() });
          windowId = win.id;
        }
        if (tabIds.length) await browser.tabs.move(tabIds, { windowId, index: -1 });
        if (command.title) await browser.windows.update(windowId, { titlePreface: `${command.title} — ` });
        return { window_uid: await identity.windows.uidFor(windowId) };
      }
      case "read_tabs": {
        const tabIds = command.tab_uids.map((uid) => identity.tabs.idFor(uid)).filter((id) => id !== undefined);
        if (!tabIds.length) throw new Error("none of the tabs are open");
        reader.start(tabIds, command.concurrency ?? 3); // runs in the background; progress follows
        return { started: String(tabIds.length) };
      }
      case "read_tabs_cancel":
        reader.cancel();
        return;
      case "ungroup_tabs": {
        const tabIds = command.tab_uids.map((uid) => identity.tabs.idFor(uid)).filter((id) => id !== undefined);
        if (tabIds.length) await browser.tabs.ungroup(tabIds);
        return;
      }
      default:
        throw new Error(`unsupported op ${command.op}`);
    }
  };
}
