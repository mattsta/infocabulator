// Command palette (M9.11): ⌘K / Ctrl-K anywhere. The server ranks (/ui/palette); this only
// draws an eva dialog and runs the choice: go to a page, run an action (POST), or bring up
// an open page's tab (same as clicking a title: /ui/open).
const dialog = document.createElement("dialog");
dialog.className = "eva-dialog palette";
dialog.setAttribute("aria-label", "Command palette");
dialog.innerHTML = `<div class="eva-dialog-inner">
  <input class="eva-input" type="search" placeholder="Go to, run, or find an open page" aria-label="Command" autocomplete="off">
  <ol class="palette-list" role="listbox"></ol>
  <p class="meta">↑↓ choose · Enter run · Esc close</p></div>`;
document.querySelector(".eva-shell")?.append(dialog);
const input = dialog.querySelector("input");
const list = dialog.querySelector("ol");
let entries = [];
let selected = 0;
let timer = null;

function open() {
  if (dialog.open) return;
  input.value = "";
  dialog.showModal();
  input.focus();
  refresh();
}

async function refresh() {
  const response = await fetch(`/ui/palette?q=${encodeURIComponent(input.value)}`, { credentials: "same-origin" });
  entries = response.ok ? await response.json() : [];
  selected = 0;
  render();
}

function render() {
  list.replaceChildren(...entries.map((e, i) => {
    const li = document.createElement("li");
    li.setAttribute("role", "option");
    li.setAttribute("aria-selected", String(i === selected));
    const kind = document.createElement("span");
    kind.className = "palette-kind";
    kind.textContent = e.kind;
    const label = document.createElement("span");
    label.className = "palette-label";
    label.textContent = e.label;
    const sub = document.createElement("span");
    sub.className = "meta";
    sub.textContent = e.sub;
    li.append(kind, label, sub);
    li.addEventListener("click", () => { selected = i; run(); });
    return li;
  }));
  list.children[selected]?.scrollIntoView({ block: "nearest" });
}

async function run() {
  const e = entries[selected];
  if (!e) return;
  dialog.close();
  if (e.post) {
    const form = document.createElement("form");
    form.method = "post";
    form.action = e.post;
    document.body.append(form);
    form.submit();
  } else if (e.key) {
    const response = await fetch("/ui/open", { method: "POST", credentials: "same-origin",
      body: new URLSearchParams({ key: e.key }) }).catch(() => null);
    const result = response?.ok ? await response.json() : { action: "none" };
    if (result.action === "none") window.open(e.href, "_blank", "noopener");
  } else if (e.href) {
    location.href = e.href;
  }
}

document.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    open();
  }
});
input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(refresh, 120); });
input.addEventListener("keydown", (event) => {
  if (event.key === "ArrowDown") { selected = Math.min(entries.length - 1, selected + 1); render(); event.preventDefault(); }
  else if (event.key === "ArrowUp") { selected = Math.max(0, selected - 1); render(); event.preventDefault(); }
  else if (event.key === "Enter") { event.preventDefault(); run(); }
});
