// Live dashboard (M9.9): listen to /ui/events and update what changed, in place.
// Without this file pages still work (and refresh on navigation).
const source = new EventSource("/ui/events", { withCredentials: true });

source.addEventListener("status", (e) => {
  const s = JSON.parse(e.data);
  for (const el of document.querySelectorAll("[data-live-stat]")) {
    const value = s[el.dataset.liveStat];
    if (value !== undefined) el.textContent = String(value);
  }
  // "N thing(s)" as one text node: a badge is a flex box, which drops a separate leading space
  for (const el of document.querySelectorAll("[data-live-count]")) {
    const n = s[el.dataset.liveCount];
    if (n !== undefined) el.textContent = `${n} ${n === 1 ? el.dataset.one : el.dataset.many}`;
  }
  for (const el of document.querySelectorAll("[data-live-if]")) {
    el.hidden = !s[el.dataset.liveIf];
  }
});

source.addEventListener("reading", (e) => {
  const jobs = JSON.parse(e.data);
  for (const [agent, job] of Object.entries(jobs)) {
    const bar = document.querySelector(`[data-reading-agent="${agent}"]`);
    if (!bar) continue;
    bar.value = job.total ? Math.round((job.done / job.total) * 100) : 100;
    const text = document.querySelector(`[data-reading-text="${agent}"]`);
    if (text) text.textContent = `${job.done} / ${job.total}${job.failed ? ` · ${job.failed} failed` : ""}${job.finished ? " · done" : ""}`;
  }
});

let firstTopics = true;
source.addEventListener("topics", async (e) => {
  const { run } = JSON.parse(e.data);
  const here = document.querySelector("[data-topics-run]");
  if (firstTopics) { firstTopics = false; if (!here || String(run) === here.dataset.topicsRun) return; }
  if (!here || String(run) === here.dataset.topicsRun) return;
  const { notify } = await import("/static/notify.js");
  notify("New topics found", { action: "Reload", onAction: () => location.reload() });
});
