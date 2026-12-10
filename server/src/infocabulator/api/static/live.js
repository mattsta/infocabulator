// Progressive enhancement: a form marked data-live="<selector>" refreshes that region
// as you type or pick — no submit needed. The page is fetched normally and only the
// region is swapped, so the server stays the single source of HTML and the address
// bar always holds a shareable URL. Without this file the forms submit as usual.
for (const form of document.querySelectorAll("form[data-live]")) {
  const region = form.dataset.live;
  let timer = null;
  let inflight = null;

  async function refresh() {
    const url = new URL(form.action, location.href);
    url.search = new URLSearchParams(new FormData(form)).toString();
    inflight?.abort();
    inflight = new AbortController();
    try {
      const response = await fetch(url, { signal: inflight.signal, credentials: "same-origin" });
      if (!response.ok) return;
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      const fresh = page.querySelector(region);
      const current = document.querySelector(region);
      if (fresh && current) current.replaceWith(fresh);
      history.replaceState(null, "", url);
    } catch (err) {
      if (err.name !== "AbortError") console.error("live refresh failed", err);
    }
  }

  form.addEventListener("input", (event) => {
    clearTimeout(timer);
    timer = setTimeout(refresh, event.target.tagName === "SELECT" ? 0 : 250);
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    clearTimeout(timer);
    refresh();
  });
  for (const button of form.querySelectorAll("[data-live-hide]")) button.hidden = true;
}
