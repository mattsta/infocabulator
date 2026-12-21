// The dashboard's theme, applied to the extension's own pages (M9.12). Best effort: with
// no server or no token the pages stay in the default theme.
import { apiGet } from "./api.js";

export async function applyTheme() {
  try {
    const { theme } = await apiGet("/api/prefs");
    if (theme) document.querySelector(".eva-shell").dataset.theme = theme;
  } catch {
    // not connected yet
  }
}
