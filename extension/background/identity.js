// Stable tab/window identities that survive browser restarts (ADR-0003).
//
// Firefox restores values set with sessions.setTabValue/setWindowValue along
// with the session, so a uid minted once follows the tab forever. Duplicated
// tabs inherit those values too, so a uid already owned by another live tab
// is re-minted.

const TAB_KEY = "infocab.uid";
const WINDOW_KEY = "infocab.uid";

class UidRegistry {
  #byId = new Map(); // browser id -> uid
  #byUid = new Map(); // uid -> browser id
  #pending = new Map(); // browser id -> Promise<uid>

  constructor(getValue, setValue) {
    this.getValue = getValue;
    this.setValue = setValue;
  }

  uidFor(id) {
    const known = this.#byId.get(id);
    if (known) return Promise.resolve(known);
    if (!this.#pending.has(id)) {
      const promise = this.#resolve(id).finally(() => this.#pending.delete(id));
      this.#pending.set(id, promise);
    }
    return this.#pending.get(id);
  }

  idFor(uid) {
    return this.#byUid.get(uid);
  }

  forget(id) {
    const uid = this.#byId.get(id);
    this.#byId.delete(id);
    if (uid !== undefined && this.#byUid.get(uid) === id) this.#byUid.delete(uid);
  }

  async #resolve(id) {
    let uid;
    try {
      uid = await this.getValue(id);
    } catch {
      uid = undefined; // e.g. tab vanished mid-flight
    }
    const owner = uid ? this.#byUid.get(uid) : undefined;
    if (!uid || (owner !== undefined && owner !== id)) {
      uid = crypto.randomUUID();
      try {
        await this.setValue(id, uid);
      } catch {
        // Non-persistable (e.g. private window without permission): still usable this session.
      }
    }
    this.#byId.set(id, uid);
    this.#byUid.set(uid, id);
    return uid;
  }
}

export class IdentityRegistry {
  tabs = new UidRegistry(
    (id) => browser.sessions.getTabValue(id, TAB_KEY),
    (id, uid) => browser.sessions.setTabValue(id, TAB_KEY, uid),
  );
  windows = new UidRegistry(
    (id) => browser.sessions.getWindowValue(id, WINDOW_KEY),
    (id, uid) => browser.sessions.setWindowValue(id, WINDOW_KEY, uid),
  );
}
