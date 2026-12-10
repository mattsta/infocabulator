// Clicking an item title brings it up instead of opening another copy:
// open in the browser you're using → that tab is focused; otherwise it opens there.
// Modified clicks (new tab/window) and no-JS keep the plain link behaviour.
(() => {
  let toastTimer = null;

  function toast(text) {
    let el = document.getElementById("toast");
    if (!el) {
      el = document.createElement("div");
      el.id = "toast";
      el.setAttribute("role", "status");
      document.body.append(el);
    }
    el.textContent = text;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 3500);
  }

  document.addEventListener("click", async (event) => {
    const link = event.target.closest("a[data-open-key]");
    if (!link || event.defaultPrevented || event.button !== 0) return;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const body = new URLSearchParams({ key: link.dataset.openKey });
    if (link.dataset.agent) body.set("agent", link.dataset.agent);
    if (link.dataset.tab) body.set("tab", link.dataset.tab);
    if (link.dataset.stash) body.set("stash", link.dataset.stash);
    let result;
    try {
      const response = await fetch("/ui/open", { method: "POST", body, credentials: "same-origin" });
      result = await response.json();
    } catch {
      result = { action: "none" };
    }
    if (result.action === "focused" && result.ok) {
      toast(result.where ? `Switched to the open tab — ${result.where}` : "Switched to the open tab");
    } else if (result.action === "opened" && result.ok) {
      toast(result.also_open?.length ? `Opened here — also open on ${result.also_open.join(", ")}` : "Opened");
    } else if (result.action === "none") {
      window.open(link.href, "_blank", "noopener"); // no browser connected: plain link
    } else {
      toast(`Couldn't open it: ${result.error ?? "unknown error"}`);
    }
  });
})();
