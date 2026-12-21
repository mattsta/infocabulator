# M7 — Know the pages, then find structure

**Status:** done — pending real-browser verification · **Owner:** Claude + user review · **ADRs:** 0008, 0010, 0011, 0012

## Goal

Every item becomes a real document: what the page actually said (text, structure,
transcript), not a 7-word title. On top of that, find structure you didn't create by
hand — _mechanical_ (from browser facts and content fingerprints) and _semantic_
(from meaning) — shown as suggestions you accept or dismiss, never silently applied.

## Non-goals

- No server-side fetching of pages (ADR-0008); content only from pages the browser loaded.
- No cloud models by default; everything runs locally.
- No automatic re-organization: derived results are suggestions.

## Design

### Ingestion pipeline (ADR-0011)

```
 Firefox (thin)                         Server (Python), in memory until "retain"
 ─────────────                          ─────────────────────────────────────────
 capture script ──page_capture──▶ queue ─▶ extract ─▶ normalize ─▶ chunk ─▶ embed
 (rendered HTML,                  (bounded)  text, meta,  clean text,  exact     vectors
  lang, scroll,                              JSON-LD,     language,    spans     per chunk
  YouTube data,                              links,       fingerprints           + pooled
  PDF text)                                  transcript                            │
                                                                   derive ◀─────────┘
                                                          (key phrases, summaries, labels)
                                                                      │
                                                     retain: full │ digest │ vectors │ skip
                                                                      ▼
                                                                  SQLite
```

- Capture triggers: page load, in-page navigation, ~5 s idle after change; at most once
  per (tab, content hash); never for huge DOMs (> 8 MB serialized) or non-http(s) pages.
- Raw HTML never touches disk. Queue bounded by bytes; overflow drops the _oldest_
  capture (the page re-captures next load).
- Retention level: global default `digest`, overridable per site (and per item).

### Data model (new tables, migration-per-iteration)

| Table          | Purpose                                                                                                       | Written at level            |
| -------------- | ------------------------------------------------------------------------------------------------------------- | --------------------------- |
| `captures`     | item, captured_at, source (page/youtube/pdf), content_hash, word_count, language, retention, pipeline_version | all but skip                |
| `content_text` | extracted main text (and transcript)                                                                          | full                        |
| `content_meta` | author, published, description, headings, OG/JSON-LD types, key phrases                                       | full, digest                |
| `fingerprints` | content hash, MinHash signature                                                                               | full, digest, vectors       |
| `links`        | outgoing links: from item → url / item key                                                                    | full, digest                |
| `chunks`       | chunk spans + text                                                                                            | full (spans only otherwise) |
| `vectors`      | chunk / pooled vectors: profile, purpose, template, pipeline_version                                          | full, digest, vectors       |
| `derived`      | any inferred fact: kind, value, method, model, confidence, created_at                                         | full, digest                |
| `suggestions`  | proposed tags/groups/clusters and the user's accept/dismiss                                                   | all                         |

Three tiers never mix (ADR-0010): **browser facts** (existing tables), **captured
content** (`captures`, `content_*`, `fingerprints`, `links`, `chunks`), **derived**
(`vectors`, `derived`, `suggestions`).

### Embedding runtime (ADR-0012)

Copied from an earlier project and adapted: profiles (per-purpose prompts, context,
pooling), one `llama-server --embeddings` per profile managed by our server, exact token
counts, over-length split never truncated, invalid-vector recovery, reference verification
in an isolated environment. Default profile **EmbeddingGemma-300m**; **bge-m3** and
**Qwen3-Embedding-0.6B** for multilingual and long text. Embed **content only**; channel
and site are shown beside clusters, not embedded (lesson from the earlier project's
board-header effect).

## Iterations

### 7.0 — Prerequisites · `done` (2026-12-10)

- [x] `llama-server` works (user reinstalled; build 13183)
- [x] Models: **hard-linked** (same volume; no extra space, independent of the other repo) into
      `<data dir>/models/{embeddinggemma-300m,bge-m3,qwen3-embedding-0.6b}/`
- [x] Free-threaded 3.14 installs: numpy, scikit-learn, sqlite-vec 0.1.9, umap-learn, lxml,
      trafilatura, selectolax — all OK. trafilatura extracted a test article without nav/footer.
- [x] Default retention level: **`digest`** (user: "a viable first attempt; iterate on accuracy
      and performance")

**Notes:** importing lxml re-enables the GIL (it hasn't declared free-threading support). The
server doesn't depend on parallel Python threads, so this only costs theoretical parallelism.
`models check` moves to 7.6 (embeddings), where the runtime lands.

### 7.1 — Capture · `verified (automated + real pages)` (2026-12-10)

- [x] Extension: all-sites capture script (thin): rendered DOM on settle / in-page navigation /
      leaving the tab; re-capture ≤ 1/min; unchanged pages skipped; > 8 MB DOMs skipped
- [x] Background gzips (CompressionStream) + base64; `page_capture` protocol message
- [x] Injected into tabs already loaded at startup (`tabs.executeScript`); double-injection guard
- [x] Server: bounded in-memory queue (64 MB; drops oldest), extraction in a worker thread;
      decompression capped at 16 MB (rejects gzip bombs, non-base64, non-gzip)
- [x] Retention: global default + per-site rules (suffix match, most specific wins); skip list
- [x] _Content_ page: default level, per-site levels, forget a site's content, queue stats
- [ ] Measure 50 open tabs at startup in real Firefox (needs the user's session)

**Acceptance status:** capture cost measured in real Chrome on real pages: **1–2 ms** to
serialize 180–930 KB pages (budget 50 ms); compressed ~5×. No raw HTML on disk at any level
(tests assert which tables each level writes, and that the body text appears nowhere below `full`).

### 7.2 — Extract · `verified (automated)`; transcripts pending real-browser confirmation

- [x] Main text (trafilatura, recall-oriented), title, author, published, description, site name,
      language, headings (boilerplate and ¶/[edit] marks removed), links, word count, reading time
- [x] Structured data: OpenGraph, schema.org JSON-LD incl. `@graph` (types, headline, author, date)
- [x] YouTube: the current video's description from the player (not stale page HTML)
- [x] Fingerprints: normalized-text SHA-256 + 64-permutation MinHash over 5-word shingles
- [x] Persist per retention level; page title fills items that have none (ranks below live/oEmbed)
- [x] Key phrases baseline: no crossing punctuation, no stop words, reference noise removed,
      plurals folded (iterate in 7.9)
- [x] PDFs: Firefox's viewer blocks extension scripts, so the background re-downloads the PDF
      (signed in as you, ≤ 30 MB, once per session) and the server extracts text + title (pypdf).
      Note: this is one extra request to the PDF's site, made by your browser.
- [~] YouTube transcripts, timestamped "[m:ss]" lines → search snippets, chunk labels (kept at
  `digest`), "▶ 12:34" jump links. **Capture is the open question:** YouTube refuses direct
  caption downloads without a client attestation token (verified: empty bodies, and
  "Precondition check failed" from the transcript endpoint). The extension therefore _listens_
  (Firefox `filterResponseData`) and keeps the transcript whenever YouTube's own page fetches it
  — captions on, or "Show transcript" opened. Parsers are unit-tested (`make ext-test`); in
  headless Chrome even YouTube's own requests came back empty, so **real capture must be
  confirmed in the user's Firefox**.

**Notes (2026-12-10):**

- Real pages (Python docs, Wikipedia): correct titles, authors, dates, schema types, 20+ clean
  headings, ~340–390 links each.
- **At `digest`, search covers description + headings + key phrases only.** Words that appear only
  in the body ("gather", "first fit decreasing") are not found until 7.6 adds meaning search
  (vectors are computed in memory from the full body, so `digest` gets deep search without
  keeping text). `full` gives exact body search now.
- Key phrases come from the body, so frequent body phrases _are_ kept at `digest` (by design;
  ADR-0011 lists key phrases).
- lxml turns the GIL back on (see 7.0 notes); extraction runs in a worker thread regardless.

### 7.3 — Search inside pages · `verified (automated + real model)` (2026-12-11)

- [x] Hybrid ranking: title/channel/tag matches → words inside captured content → meaning
      matches (best chunk per item, cosine ≥ 0.35); `mode:exact` / `mode:meaning`
- [x] Every hit says why: "in the page: …<mark>words</mark>…" or "by meaning · “section” · score";
      same in the API (`match`) and the sidebar
- [x] Snippets built in Python (~160 chars, word boundaries, all terms marked) — FTS5's snippet()
      counts trigram fragments as tokens and produced 16-character snippets (found in testing)
- [x] Similar to this (pooled vectors) on every item page
- [x] **Bulk actions (stash/unload/gather/group) use exact matches only**, never meaning matches
- [ ] Transcript hits deep-link to the moment in the video → with captions (7.2)

**Verification:** real EmbeddingGemma, real pages at `digest` (no page text stored): "first fit
decreasing" → Bin packing problem; "gather several coroutines concurrently" → Coroutines and tasks;
"how to cook garlic noodles" → Spaghetti aglio e olio; "dynamic programming weight capacity" →
Knapsack problem. **~12 ms per query**; 4 pages ingested + embedded in ~2 s incl. model start.

### 7.4 — Reading time & reading position · `verified (automated + real browser)` (2026-12-11)

- [x] Articles (≥ 150 words) get length = reading time (words ÷ 230 wpm) → Plan, Length/Left
      columns and remaining-time maths cover reading; Plan says "min read" / "% read"
- [x] Reading position = scroll fraction, reported only after real user scrolling (wheel, keys,
      touch), throttled to every 5 s and on leaving the tab → the item's progress
- [x] Resume: opening, summoning, restoring a stash or a window carries the reading position;
      the page asks for it once loaded and scrolls back (lazy tabs apply it when first loaded)
- [x] Found in testing: naming a new window for a browser that hasn't sent its first snapshot hit
      a foreign-key error after the window opened — now skipped (the next snapshot brings it)

**Verification:** real Chrome on Wikipedia: restore to 50% → scrolled to 7,157 / 14,360 px, no
progress reported for the automatic scroll; a real wheel scroll then reported 67%.

### 7.5 — Read unloaded tabs now · `verified (automated)` (2026-12-11)

- [x] Content page: per connected browser, how many unloaded tabs were never read, "Read now"
      (optionally only N), live progress (auto-refresh while running), Stop
- [x] `read_tabs` / `read_tabs_cancel` commands; `read_progress` messages
- [x] Extension reader: ≤ N loaded at once (default 3), never activates tabs, waits for the page's
      capture (or 25 s), then unloads it again; tabs loaded meanwhile are left to their own capture
- [x] Tests: server selection/commands/progress; extension reader against a fake browser API
      (max concurrency held, every tab unloaded again, final progress correct)
- [ ] Real Firefox run on a large session (needs the user's browser)

### 7.6 — Embeddings · `verified (automated + real model)` (2026-12-11)

- [x] Copied + adapted (ADR-0012): profiles with published prompts (EmbeddingGemma's
      `title: {title} | text:` document format uses the real title), llama-server per profile started
      lazily and stopped with the app, exact token counts, recursive chunker (unchanged),
      invalid-vector recovery (restart → retry → one-by-one)
- [x] Embedding happens in the ingestion worker _before_ retention: chunk 0 = title + description,
      then body chunks (≤ 64) labelled with their nearest heading (labels dropped at `vectors`)
- [x] Pooled item vector = normalized mean of all chunk vectors across sources
- [x] Backfill: items without content get a `title` vector, so every item is searchable/clusterable
- [x] Unchanged pages are not re-embedded; forgetting a site removes its vectors too
- [x] `infocab models check` (each profile runs; meaning-gap probe) and `infocab models verify`
      (finite unit vectors, pooled = mean of chunks, title vectors reproduce)

**Notes:** real-model probe "packing items into bins" vs "pasta" against a bin-packing doc:
EmbeddingGemma **+0.39**, Qwen3-0.6B +0.18, bge-m3 +0.04 → EmbeddingGemma stays default.
Reference (sentence-transformers) agreement for these exact GGUF files is carried from the
an earlier project audit (0 mismatches / 43,056 vectors); re-running it here would need the
multi-GB reference stack, so `verify` does self-consistency checks instead.

### 7.7 — Mechanical structure · `verified (automated + real pages)` (2026-12-21)

- [x] **Opened together**: tabs opened in one window within 15 min of each other (≥ 3), from the
      tab-open stamps
- [x] **Same content at different URLs**: identical normalized text (hash) + near-duplicates
      (MinHash, 16 bands × 4 rows LSH, Jaccard ≥ 0.8), groups merged → "Keep one copy"
- [x] **Linked to each other**: connected groups of library items that link to one another
- [x] Decisions table: accepted/dismissed per (kind, member set) — never suggested again
- [x] Discover page with actions: Tag all, Group in browser, Stash open tabs, Keep one copy, Dismiss

### 7.8 — Semantic structure · `verified (automated + real model)` (2026-12-21)

- [x] Similar to this (pooled vectors) — shipped with 7.3
- [x] Topics: UMAP (cosine, min_dist 0; PCA below 20 items) → HDBSCAN (min_samples 1, eom,
      automatic min size) → **stability filter**: clusters that don't reappear in ≥ 50% of 80%
      resamples (bootstrap Jaccard, noise never counted) become "no clear topic"
- [x] Names: c-TF-IDF over documents, **title words count double**, citation clutter ignored,
      ties prefer the longer phrase
- [x] Explain: site and channel shares; "mostly one site" only when far above the library's mix
- [x] Persisted runs (last 5), background "Find topics", Explore → Topic dimension
- [x] Core unit-tested on synthetic data (three separated groups → three stable topics; random
      noise → no confident topics; naming regressions)

**Findings (real pages, real model):** 12 Wikipedia/Python-docs pages in four subjects → astronomy,
Italian food and Python concurrency found in **1.0 s**; the three optimization pages were held back
by the stability filter but surfaced under _Linked to each other_. Fixed along the way: HDBSCAN with
min_samples 1 found 9 "topics" in pure noise (→ stability filter); names were API words like
"return · timeout" (→ title weighting gave "parallelism"); a ported naming loop stopped instead of
skipping (→ food topic lost its name; regression test); the one-site warning fired on every topic
in a Wikipedia-heavy library (→ relative to the library's own mix).

### 7.9 — Summaries & labels · `verified (automated)` (2026-12-21)

- [x] Extractive summaries (the page's own sentences covering its key phrases, slight preference
      for the opening) — kept at `full` only, since they are page text
- [x] Optional local language model (OpenAI-compatible: llama-server / Ollama / LM Studio) names
      topics: JSON-schema output, temperature 0, ≤ 5 words; off unless `INFOCAB_LLM_URL` is set
- [ ] Real local-LLM run (no chat model is installed here; client tested against a mock)

## Risks & open questions

| Risk / question                               | Mitigation / decision point                                            |
| --------------------------------------------- | ---------------------------------------------------------------------- |
| Capture slows pages                           | idle-time capture, size cap, measured budget (7.1 acceptance)          |
| Free-threaded 3.14 can't install an extractor | evaluate in 7.0; fallback in-house extractor on the stdlib HTML parser |
| llama-server broken locally                   | user reinstalls (7.0); embeddings iterations wait, 7.1–7.5 don't       |
| Embeddings can be partly inverted             | documented in ADR-0011; data dir is private                            |
| Model change without stored text              | vectors record pipeline version; re-capture on next load / 7.5         |
| Default retention level                       | `digest` proposed — **user to confirm**                                |
| Models: link or copy from an earlier project   | **user to decide** in 7.0                                              |

## Change log

- 2026-12-21 — Review of Discover on the real library: scope (open tabs by default), every member listed (same-title rows collapse and expand), dashboard pages internal, cross-site links only, opening-time coverage shown (0.8.3).

- 2026-12-21 — Real-Firefox suite (`make e2e-firefox`): found the missing `tabGroups` permission and YouTube's new `get_panel` transcript format; both fixed (0.8.1). Caption files return empty under automation; the panel path is the verified one.
- 2026-12-21 — 7.7–7.9 done: Discover (facts + topics), summaries, optional local-model names.
- 2026-12-11 — 7.5 done: read unloaded tabs a few at a time.
- 2026-12-11 — 7.2 finished: PDFs; transcripts via passive capture (YouTube blocks direct downloads).
- 2026-12-11 — 7.4 done: reading time, reading position, resume for articles.
- 2026-12-11 — 7.3 done: hybrid search with reasons; meaning search works at `digest`.
- 2026-12-11 — 7.6 done: local embeddings in the ingestion path, backfill, models check/verify.
- 2026-12-10 — 7.1 verified on real pages; 7.2 core extraction done (captions, PDFs pending).
- 2026-12-10 — 7.0 done: models hard-linked, deps verified on 3.14t, default retention `digest`.
- 2026-12-10 — Plan created from ADR-0010/0011/0012 and the earlier project's audit.
