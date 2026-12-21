// One WebSocket to the server: handshake, reconnect with backoff, message dispatch.

import { agentId, loadSettings } from "../shared/settings.js";
import { capabilities } from "./commands.js";

const PROTOCOL_VERSION = 1;
const MIN_BACKOFF_MS = 1_000;
const MAX_BACKOFF_MS = 30_000;

export class ServerBridge {
  #socket = null;
  #backoff = MIN_BACKOFF_MS;
  #retryTimer = null;
  #status = { state: "disconnected", detail: "" };

  constructor({ onConnected, onCommand }) {
    this.onConnected = onConnected;
    this.onCommand = onCommand;
  }

  get status() {
    return this.#status;
  }

  async connect() {
    clearTimeout(this.#retryTimer);
    const { serverUrl, token } = await loadSettings();
    if (!token) {
      this.#setStatus("unconfigured", "Set the server token in the extension options.");
      return;
    }
    const url = new URL("/ws", serverUrl);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    url.searchParams.set("token", token);

    this.#setStatus("connecting", serverUrl);
    const socket = new WebSocket(url);
    this.#socket = socket;

    socket.addEventListener("open", async () => {
      const info = await browser.runtime.getBrowserInfo();
      const platform = await browser.runtime.getPlatformInfo();
      const { machineName } = await loadSettings();
      this.#send({
        type: "hello",
        protocol: PROTOCOL_VERSION,
        agent_id: await agentId(),
        browser: `${info.name} ${info.version}`,
        label: "",
        capabilities: capabilities(),
        machine: machineName,
        platform: `${platform.os}/${platform.arch}`,
        version: browser.runtime.getManifest().version, // so the server can say "reload me" (M9.4)
      });
    });
    socket.addEventListener("message", (event) => this.#onMessage(event.data));
    socket.addEventListener("close", (event) => {
      if (this.#socket !== socket) return; // superseded by a reconnect
      this.#socket = null;
      this.#setStatus("disconnected", event.reason || `closed (${event.code})`);
      this.#scheduleReconnect();
    });
  }

  reconnect() {
    this.#backoff = MIN_BACKOFF_MS;
    const old = this.#socket;
    this.#socket = null;
    old?.close();
    return this.connect();
  }

  send(message) {
    return this.#status.state === "connected" && this.#send(message);
  }

  #send(message) {
    if (this.#socket?.readyState !== WebSocket.OPEN) return false;
    this.#socket.send(JSON.stringify(message));
    return true;
  }

  async #onMessage(raw) {
    let message;
    try {
      message = JSON.parse(raw);
    } catch {
      return;
    }
    switch (message.type) {
      case "welcome":
        this.#backoff = MIN_BACKOFF_MS;
        this.#setStatus("connected", `server ${message.server_version}`);
        this.onConnected();
        break;
      case "command": {
        let result = { type: "command_result", command_id: message.command_id, ok: true, error: null };
        try {
          const data = await this.onCommand(message);
          if (data) result.data = data;
        } catch (err) {
          result = { ...result, ok: false, error: String(err?.message ?? err) };
        }
        this.#send(result);
        break;
      }
      case "error":
        this.#setStatus("error", message.message);
        break;
    }
  }

  #scheduleReconnect() {
    clearTimeout(this.#retryTimer);
    this.#retryTimer = setTimeout(() => this.connect(), this.#backoff);
    this.#backoff = Math.min(this.#backoff * 2, MAX_BACKOFF_MS);
  }

  #setStatus(state, detail) {
    this.#status = { state, detail };
    browser.runtime.sendMessage({ type: "bridge-status", status: this.#status }).catch(() => {});
  }
}
