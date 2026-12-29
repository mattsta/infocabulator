// Meaning map (M8.2). Draws the open pages the server laid out and swaps in HTML
// fragments the server renders. No grouping, scoring or layout happens here.
//
// Colour: three groups at a time (the most a scatter can keep apart for every reader —
// palette validated per theme, app.css --map-*); each slot also has its own shape, so
// identity never relies on colour alone (and grayscale themes still work). Everything
// else is neutral; topics are labelled on the map, and every list names its pages.
(() => {
  const data = JSON.parse(document.getElementById("meaning-data").textContent);
  const canvas = document.getElementById("map");
  const ctx = canvas.getContext("2d");
  const tooltip = document.getElementById("tooltip");
  const panel = document.getElementById("panel");
  const legend = document.getElementById("legend");
  const modeGroup = document.getElementById("mode"); // eva segmented control (radios)
  const queryForm = document.getElementById("query-form");
  const slider = document.getElementById("threshold");
  const sliderOut = document.getElementById("threshold-out");
  const relatedCount = document.getElementById("related-count");
  const IDLE_HINT = relatedCount.textContent;

  const NOT_A_GROUP = new Set(["(no clear topic)", "(untagged)"]);
  const AGE_BINS = [[1, "today"], [3, "≤ 3 days"], [7, "≤ a week"], [30, "≤ a month"], [Infinity, "older"]];
  const R = 4.5; // dot radius: ≥ 8px markers

  const STORE = "infocab.meaning";
  const COLOURS = 3; // validated hues (app.css --map-1…3)
  const SLOTS = 8; // groups coloured at once: colour × shape, each unique
  const saved = (() => { try { return JSON.parse(localStorage.getItem(STORE)) || {}; } catch { return {}; } })();
  const state = {
    mode: saved.mode && data.groups[saved.mode] ? saved.mode : "topic",
    focus: {}, // mode → SLOTS × (id | null): slot i is always colour i % 3 with shape i
    scale: 1, tx: 0, ty: 0,
    hover: null,
    selected: new Set(),
    // What "related" is measured against: a clicked page or a placed search.
    related: null, // {key?, x?, y?, scores: Map(key → similarity)}
    threshold: Number(slider.value),
    drag: null, // {kind: "pan"|"lasso", x, y, moved, path}
  };
  // Colours follow groups, not ranks: each slot keeps its group across reloads and re-runs
  // (topic ids are stable). A group that disappeared frees its slot; only empty slots are
  // filled, with the largest groups not yet coloured.
  // Eight slots = the 3 validated colours (all-pairs on a scatter: no 4th hue passes) ×
  // 8 shapes — composite encoding, so every slot is unique and slots sharing a colour always
  // differ in shape. A new group takes the free slot whose colour is least used nearby, so
  // clusters of one colour sit far apart.
  for (const [mode, groups] of Object.entries(data.groups)) {
    const present = new Set(groups.map((g) => g.id));
    const slots = (saved.focus?.[mode] || []).slice(0, SLOTS).map((id) => (present.has(id) ? id : null));
    while (slots.length < SLOTS) slots.push(null);
    const centre = centres(mode);
    const spare = groups.filter((g) => !NOT_A_GROUP.has(g.id) && !slots.includes(g.id));
    for (const g of spare) {
      const free = slots.map((id, i) => (id == null ? i : -1)).filter((i) => i >= 0);
      if (!free.length) break;
      slots[bestSlot(free, g.id, slots, centre)] = g.id;
    }
    state.focus[mode] = slots;
  }
  function centres(mode) {
    const sums = new Map();
    for (const p of data.points) for (const id of p.g[mode] || []) {
      const s = sums.get(id) || [0, 0, 0];
      s[0] += p.x; s[1] += p.y; s[2] += 1; sums.set(id, s);
    }
    return new Map([...sums].map(([id, [x, y, n]]) => [id, [x / n, y / n]]));
  }
  function bestSlot(free, id, slots, centre) {
    const here = centre.get(id);
    const crowding = (slot) => slots.reduce((sum, other, j) => {
      if (other == null || j % COLOURS !== slot % COLOURS || !here || !centre.get(other)) return sum;
      const [x, y] = centre.get(other);
      return sum + 1 / (Math.hypot(here[0] - x, here[1] - y) + 0.02);
    }, 0);
    return free.reduce((best, slot) => (crowding(slot) < crowding(best) ? slot : best), free[0]);
  }
  const remember = () => {
    try { localStorage.setItem(STORE, JSON.stringify({ mode: state.mode, focus: state.focus })); } catch {}
  };
  remember();
  for (const radio of modeGroup.querySelectorAll("input")) radio.checked = radio.value === state.mode;
  const byKey = new Map(data.points.map((p) => [p.k, p]));
  const topicName = new Map((data.groups.topic || []).map((g) => [g.id, g.label])); // stable id → name

  let palette = readPalette();
  window.addEventListener("infocab-theme", () => requestAnimationFrame(() => { palette = readPalette(); renderLegend(); draw(); }));

  function readPalette() {
    const css = getComputedStyle(document.querySelector(".eva-shell"));
    const v = (name) => css.getPropertyValue(name).trim();
    return {
      series: [v("--map-1"), v("--map-2"), v("--map-3")], // COLOURS validated hues
      other: v("--map-other"),
      ramp: [0, 1, 2, 3, 4].map((i) => v(`--map-ramp-${i}`)),
      bg: v("--eva-surface"), fg: v("--eva-ink"), muted: v("--eva-muted"),
    };
  }

  // One shape per slot: ● ■ ▲ ◆ ▼ ✚ ★ ▶ (-1 = not in focus: small circle). Polygons are
  // unit outlines (x, y in −1…1), scaled by r.
  const POLYGONS = {
    2: [[0, -1.15], [1.05, 0.8], [-1.05, 0.8]],
    3: [[0, -1.25], [1.1, 0], [0, 1.25], [-1.1, 0]],
    4: [[0, 1.15], [1.05, -0.8], [-1.05, -0.8]],
    5: [[-0.35, -1], [0.35, -1], [0.35, -0.35], [1, -0.35], [1, 0.35], [0.35, 0.35], [0.35, 1],
        [-0.35, 1], [-0.35, 0.35], [-1, 0.35], [-1, -0.35], [-0.35, -0.35]],
    6: Array.from({ length: 10 }, (_, i) => {
      const a = -Math.PI / 2 + (i * Math.PI) / 5, k = i % 2 ? 0.5 : 1.25;
      return [Math.cos(a) * k, Math.sin(a) * k];
    }),
    7: [[-0.85, -1.1], [1.15, 0], [-0.85, 1.1]],
  };
  function mark(x, y, r, shape) {
    ctx.beginPath();
    if (shape === 1) ctx.rect(x - r * 0.9, y - r * 0.9, r * 1.8, r * 1.8);
    else if (POLYGONS[shape]) {
      POLYGONS[shape].forEach(([px, py], i) => (i ? ctx.lineTo : ctx.moveTo).call(ctx, x + px * r, y + py * r));
      ctx.closePath();
    } else ctx.arc(x, y, shape < 0 ? r * 0.8 : r, 0, Math.PI * 2);
  }

  // --- geometry -------------------------------------------------------------------------
  let W = 0, H = 0;
  function resize() {
    const dpr = window.devicePixelRatio || 1;
    W = canvas.clientWidth; H = canvas.clientHeight;
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    draw();
  }
  const toScreen = (x, y) => [x * W * state.scale + state.tx, y * H * state.scale + state.ty];

  function nearest(sx, sy, within = 10) {
    let best = null, bestD = within * within;
    for (const p of data.points) {
      const [x, y] = toScreen(p.x, p.y);
      const d = (x - sx) ** 2 + (y - sy) ** 2;
      if (d <= bestD) { best = p; bestD = d; }
    }
    return best;
  }

  // --- colour ---------------------------------------------------------------------------
  function ageBin(days) {
    if (days == null) return -1;
    return AGE_BINS.findIndex(([limit]) => days <= limit);
  }
  function slotOf(p) {
    if (state.mode === "age") return -1;
    const groups = p.g[state.mode] || [];
    return state.focus[state.mode].findIndex((g) => g != null && groups.includes(g));
  }
  function colourOf(p) {
    if (state.mode === "age") {
      const i = ageBin(p.a);
      return i < 0 ? palette.other : palette.ramp[i];
    }
    return slotColour(slotOf(p));
  }
  const slotColour = (slot) => (slot < 0 ? palette.other : palette.series[slot % COLOURS]);
  const focused = (p) => state.mode === "age" || slotOf(p) >= 0;

  // --- drawing --------------------------------------------------------------------------
  function draw() {
    if (!W) return;
    ctx.clearRect(0, 0, W, H);
    const order = [...data.points].sort((a, b) => focused(a) - focused(b)); // focused on top
    if (state.related) drawLinks();
    const rel = state.related;
    for (const p of order) {
      const [x, y] = toScreen(p.x, p.y);
      if (x < -20 || y < -20 || x > W + 20 || y > H + 20) continue;
      const below = rel && p.k !== rel.key && !(rel.scores.get(p.k) >= state.threshold);
      ctx.globalAlpha = below ? 0.3 : 1;
      const colour = colourOf(p);
      mark(x, y, R, state.mode === "age" ? 0 : slotOf(p));
      if (p.n > 0) { // read: filled, with a 2px surface ring so overlaps stay distinct
        ctx.fillStyle = colour; ctx.fill();
        ctx.lineWidth = 2; ctx.strokeStyle = palette.bg; ctx.stroke();
      } else { // title only: a ring
        ctx.fillStyle = palette.bg; ctx.fill();
        ctx.lineWidth = 2; ctx.strokeStyle = colour; ctx.stroke();
      }
      if (p.m > 1) { // in more than one topic
        ctx.beginPath(); ctx.arc(x, y, R + 3, 0, Math.PI * 2);
        ctx.lineWidth = 1; ctx.strokeStyle = palette.muted; ctx.stroke();
      }
      if (state.selected.has(p.k) || state.hover === p) {
        ctx.beginPath(); ctx.arc(x, y, R + 5, 0, Math.PI * 2);
        ctx.lineWidth = 2; ctx.strokeStyle = palette.fg; ctx.stroke();
      }
    }
    ctx.globalAlpha = 1;
    if (state.mode === "topic") drawLabels();
    if (state.related && state.related.key == null && state.related.x != null) drawQuery();
    if (state.drag?.kind === "lasso") drawLasso();
  }

  // Topic names at their centres; larger topics first, each nudged up/down until it no
  // longer overlaps a label already placed (never dropped silently: last resort overlaps).
  function drawLabels() {
    ctx.font = "600 12px system-ui, sans-serif";
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    const placed = [];
    const overlaps = (b) => placed.some((o) => b.x0 < o.x1 && b.x1 > o.x0 && b.y0 < o.y1 && b.y1 > o.y0);
    for (const label of data.labels) {
      const text = label.name.length > 40 ? label.name.slice(0, 39) + "…" : label.name;
      const half = ctx.measureText(text).width / 2 + 3;
      let [x, y] = toScreen(label.x, label.y);
      x = Math.min(Math.max(x, half + 2), W - half - 2); // keep the whole label inside the map
      let box = null;
      for (const dy of [-14, 16, -30, 32, -46, 48]) {
        const candidate = { x0: x - half, x1: x + half, y0: y + dy - 8, y1: y + dy + 8, y: y + dy };
        if (!overlaps(candidate)) { box = candidate; break; }
      }
      box ??= { x0: x - half, x1: x + half, y0: y - 22, y1: y - 6, y: y - 14 };
      placed.push(box);
      ctx.lineWidth = 4; ctx.strokeStyle = palette.bg; ctx.strokeText(text, x, box.y);
      ctx.fillStyle = palette.fg; ctx.fillText(text, x, box.y);
    }
  }

  // Lines from the page (or search) in focus to every page above the threshold — what
  // the slider changes, live. Closer = stronger line.
  function anchorXY() {
    const rel = state.related;
    if (rel.key != null) { const p = byKey.get(rel.key); return p ? toScreen(p.x, p.y) : null; }
    return rel.x != null ? toScreen(rel.x, rel.y) : null;
  }
  function drawLinks() {
    const from = anchorXY();
    if (!from) return;
    const span = Math.max(1 - state.threshold, 0.01);
    for (const [k, score] of state.related.scores) {
      if (score < state.threshold || k === state.related.key) continue;
      const p = byKey.get(k);
      if (!p) continue;
      const [x, y] = toScreen(p.x, p.y);
      ctx.globalAlpha = 0.2 + 0.6 * Math.min(1, (score - state.threshold) / span);
      ctx.beginPath(); ctx.moveTo(...from); ctx.lineTo(x, y);
      ctx.lineWidth = 1; ctx.strokeStyle = palette.fg; ctx.stroke();
    }
    ctx.globalAlpha = 1;
  }

  function drawQuery() {
    const [x, y] = toScreen(state.related.x, state.related.y);
    ctx.beginPath();
    ctx.moveTo(x, y - 9); ctx.lineTo(x + 9, y); ctx.lineTo(x, y + 9); ctx.lineTo(x - 9, y); ctx.closePath();
    ctx.fillStyle = palette.fg; ctx.fill();
    ctx.lineWidth = 2; ctx.strokeStyle = palette.bg; ctx.stroke();
  }

  function drawLasso() {
    const path = state.drag.path;
    if (path.length < 2) return;
    ctx.beginPath(); ctx.moveTo(...path[0]);
    for (const pt of path.slice(1)) ctx.lineTo(...pt);
    ctx.setLineDash([4, 4]); ctx.lineWidth = 1.5; ctx.strokeStyle = palette.fg; ctx.stroke();
    ctx.setLineDash([]);
  }

  // --- legend (click a group to colour it; up to three) ---------------------------------
  function renderLegend() {
    legend.replaceChildren();
    if (state.mode === "age") {
      AGE_BINS.forEach(([, label], i) => legend.append(chip(label, palette.ramp[i], false, 0)));
      return;
    }
    const focus = state.focus[state.mode];
    for (const g of data.groups[state.mode]) {
      const slot = focus.indexOf(g.id);
      const button = chip(`${g.label} (${g.n})`, slotColour(slot), slot >= 0, slot);
      button.title = slot < 0 ? "Colour this group (takes a free colour and shape, or the last one)" : "Stop colouring this group";
      button.addEventListener("click", () => {
        const i = focus.indexOf(g.id);
        if (i >= 0) focus[i] = null; // free the slot; the other colours stay put
        else {
          const free = focus.map((id, j) => (id == null ? j : -1)).filter((j) => j >= 0);
          focus[free.length ? bestSlot(free, g.id, focus, centres(state.mode)) : SLOTS - 1] = g.id;
        }
        remember(); renderLegend(); draw();
      });
      legend.append(button);
    }
  }
  function chip(text, colour, pressed, shape) {
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("aria-pressed", String(pressed));
    const swatch = document.createElement("span");
    swatch.className = "swatch"; swatch.style.background = colour;
    swatch.dataset.shape = String(shape ?? -1);
    button.append(swatch, document.createTextNode(text));
    return button;
  }

  // --- panels (server-rendered fragments) -----------------------------------------------
  async function showPage(key) {
    state.selected = new Set([key]);
    draw();
    const opts = { credentials: "same-origin" };
    const [fragment, scores] = await Promise.all([
      fetch(`/ui/meaning/page?key=${encodeURIComponent(key)}`, opts).then((r) => r.text()),
      fetch(`/ui/meaning/similar?key=${encodeURIComponent(key)}`, opts).then((r) => r.json()),
    ]);
    panel.innerHTML = fragment;
    setRelated({ key, scores: new Map(Object.entries(scores)) });
  }

  function setRelated(related) {
    state.related = related;
    slider.disabled = !related;
    applyThreshold();
    draw();
  }

  async function showSelection(keys) {
    state.selected = new Set(keys);
    setRelated(null);
    draw();
    if (!keys.length) return;
    const body = new URLSearchParams();
    keys.forEach((k) => body.append("key", k));
    const response = await fetch("/ui/meaning/selection", { method: "POST", body, credentials: "same-origin" });
    panel.innerHTML = await response.text();
  }

  async function placeQuery(text) {
    const response = await fetch(`/ui/meaning/query?q=${encodeURIComponent(text)}`, { credentials: "same-origin" });
    const result = await response.json();
    panel.innerHTML = result.unavailable ? `<p class="warn">${result.unavailable}</p>` : result.html;
    state.selected.clear();
    setRelated({ x: result.x, y: result.y, scores: new Map(result.hits.map((h) => [h.k, h.score])) });
  }

  function applyThreshold() {
    const th = state.threshold.toFixed(2);
    sliderOut.textContent = th;
    if (!state.related) { relatedCount.textContent = IDLE_HINT; return; }
    let related = 0;
    for (const [k, score] of state.related.scores) if (score >= state.threshold && k !== state.related.key) related += 1;
    const what = state.related.key != null ? "this page" : "the search";
    relatedCount.textContent = `${related} page${related === 1 ? "" : "s"} related to ${what} above ${th}`;
    let shown = 0;
    for (const li of panel.querySelectorAll("li[data-score]")) {
      li.hidden = Number(li.dataset.score) < state.threshold;
      if (!li.hidden) shown += 1;
    }
    for (const el of panel.querySelectorAll("[data-above]")) el.textContent = `${shown} above ${th}`;
  }

  function centreOn(key) {
    const p = byKey.get(key);
    if (!p) return;
    state.tx = W / 2 - p.x * W * state.scale;
    state.ty = H / 2 - p.y * H * state.scale;
    showPage(key);
  }

  // --- input ----------------------------------------------------------------------------
  const local = (e) => { const r = canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };

  canvas.addEventListener("pointerdown", (e) => {
    const [x, y] = local(e);
    canvas.setPointerCapture(e.pointerId);
    state.drag = e.shiftKey ? { kind: "lasso", path: [[x, y]] } : { kind: "pan", x, y, moved: false };
    canvas.classList.toggle("lasso", e.shiftKey);
  });
  canvas.addEventListener("pointermove", (e) => {
    const [x, y] = local(e);
    const drag = state.drag;
    if (drag?.kind === "pan") {
      if (Math.abs(x - drag.x) + Math.abs(y - drag.y) > 3) drag.moved = true;
      state.tx += x - drag.x; state.ty += y - drag.y; drag.x = x; drag.y = y;
      draw(); return;
    }
    if (drag?.kind === "lasso") { drag.path.push([x, y]); draw(); return; }
    const hit = nearest(x, y);
    if (hit !== state.hover) { state.hover = hit; draw(); }
    if (hit) {
      tooltip.hidden = false;
      tooltip.textContent = "";
      const title = document.createElement("strong"); title.textContent = hit.t;
      const meta = document.createElement("div");
      const topics = (hit.g.topic || []).map((id) => topicName.get(id) || id).join(", ");
      meta.textContent = [hit.s, topics, hit.n ? `${hit.n} sections` : "title only"].join(" · ");
      tooltip.append(title, meta);
      tooltip.style.left = `${Math.min(x + 14, W - 330)}px`; tooltip.style.top = `${y + 14}px`;
    } else tooltip.hidden = true;
  });
  canvas.addEventListener("pointerup", (e) => {
    const drag = state.drag; state.drag = null; canvas.classList.remove("lasso");
    if (!drag) return;
    if (drag.kind === "lasso") {
      const inside = data.points.filter((p) => pointInPolygon(toScreen(p.x, p.y), drag.path)).map((p) => p.k);
      showSelection(inside); return;
    }
    if (!drag.moved) {
      const [x, y] = local(e);
      const hit = nearest(x, y);
      if (hit) showPage(hit.k); else clearAll();
    }
  });
  canvas.addEventListener("pointerleave", () => { tooltip.hidden = true; state.hover = null; draw(); });
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    const [x, y] = local(e);
    const factor = Math.exp(-e.deltaY * 0.0015);
    const scale = Math.min(30, Math.max(0.5, state.scale * factor));
    const k = scale / state.scale;
    state.tx = x - (x - state.tx) * k; state.ty = y - (y - state.ty) * k; state.scale = scale;
    draw();
  }, { passive: false });

  function pointInPolygon([x, y], poly) {
    let inside = false;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const [xi, yi] = poly[i], [xj, yj] = poly[j];
      if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  }

  modeGroup.addEventListener("change", (e) => { state.mode = e.target.value; remember(); renderLegend(); draw(); });
  queryForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = document.getElementById("query").value.trim();
    if (text) placeQuery(text);
  });
  slider.addEventListener("input", () => { state.threshold = Number(slider.value); applyThreshold(); draw(); });
  document.getElementById("clear").addEventListener("click", clearAll);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") clearAll(); });
  function clearAll() {
    state.selected.clear(); state.drag = null;
    panel.innerHTML = '<p class="muted">Click a page on the map, draw around a few, or place a search.</p>';
    setRelated(null);
  }
  // "show" links in the table and panels centre the map on that page
  document.addEventListener("click", (e) => {
    const link = e.target.closest("[data-show-key]");
    if (!link) return;
    e.preventDefault();
    canvas.scrollIntoView({ block: "nearest", behavior: "smooth" });
    centreOn(link.dataset.showKey);
  });

  new ResizeObserver(resize).observe(canvas);
  renderLegend();
  resize();
  if (location.hash.length > 1) centreOn(decodeURIComponent(location.hash.slice(1)));
})();
