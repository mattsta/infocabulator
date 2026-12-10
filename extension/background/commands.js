// Execute server → browser commands (docs/protocol.md).

export async function focusTab(tabId) {
  const tab = await browser.tabs.update(tabId, { active: true });
  await browser.windows.update(tab.windowId, { focused: true });
}

export function makeCommandHandler(identity) {
  return async function handle(command) {
    switch (command.op) {
      case "activate": {
        const tabId = identity.tabs.idFor(command.tab_uid);
        if (tabId === undefined) throw new Error(`unknown tab ${command.tab_uid}`);
        await focusTab(tabId);
        return;
      }
      case "open":
        await browser.tabs.create({ url: command.url });
        return;
      default:
        throw new Error(`unsupported op ${command.op}`);
    }
  };
}
