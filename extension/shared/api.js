// Minimal HTTP client for the server's JSON API.

import { loadSettings } from "./settings.js";

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

export function apiGet(path, { signal } = {}) {
  return request("GET", path, { signal });
}

export function apiPost(path, body) {
  return request("POST", path, { body });
}

async function request(method, path, { signal, body } = {}) {
  const { serverUrl, token } = await loadSettings();
  const headers = { Authorization: `Bearer ${token}` };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(new URL(path, serverUrl), {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
  } catch (err) {
    if (err.name === "AbortError") throw err;
    throw new ApiError("Server not reachable — is `infocab serve` running?", 0);
  }
  if (response.status === 401) throw new ApiError("Token rejected — check the extension options.", 401);
  if (!response.ok) throw new ApiError(`Server error ${response.status}`, response.status);
  return response.json();
}
