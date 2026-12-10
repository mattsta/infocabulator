// Collect the complete session state (ADR-0004: full snapshots, not deltas).

import { createdAt } from "./created.js";

export async function collectSnapshot(identity) {
  const windows = await browser.windows.getAll({ populate: true, windowTypes: ["normal"] });
  return {
    type: "snapshot",
    windows: await Promise.all(
      windows.map(async (w) => ({
        window_uid: await identity.windows.uidFor(w.id),
        focused: w.focused,
        incognito: w.incognito,
        tabs: await Promise.all(
          (w.tabs ?? []).map(async (t) => ({
            tab_uid: await identity.tabs.uidFor(t.id),
            index: t.index,
            url: t.url ?? "",
            title: t.title ?? "",
            pinned: t.pinned,
            discarded: Boolean(t.discarded),
            active: t.active,
            last_accessed: t.lastAccessed ?? null,
            created_at: await createdAt(t),
          })),
        ),
      })),
    ),
  };
}
