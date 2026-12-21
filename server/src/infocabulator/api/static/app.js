// Theme picker: one attribute on the shell, remembered in a cookie so the server renders
// the right theme on the next page (no flash). Pages work without this file.
const picker = document.getElementById("theme");
picker?.addEventListener("change", () => {
  const theme = picker.value;
  document.querySelector(".eva-shell").dataset.theme = theme;
  document.cookie = `infocab_theme=${encodeURIComponent(theme)}; path=/; max-age=31536000; samesite=lax`;
  // also on the server, so the extension's sidebar uses it (M9.12)
  fetch("/ui/theme", { method: "POST", body: new URLSearchParams({ theme }), credentials: "same-origin" });
  window.dispatchEvent(new CustomEvent("infocab-theme", { detail: theme }));
});
