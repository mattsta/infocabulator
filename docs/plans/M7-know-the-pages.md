# M7 — Know the pages, then find structure

**Status:** planned · **Owner:** Claude + user review · **ADRs:** 0008, 0010, 0011, 0012

## Goal
Every item becomes a real document: what the page actually said (text, structure,
transcript), not a 7-word title. On top of that, find structure you didn't create by
hand — *mechanical* (from browser facts and content fingerprints) and *semantic*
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
- Raw HTML never touches disk. Queue bounded by bytes; overflow drops the *oldest*
  capture (the page re-captures next load).
- Retention level: global default `digest`, overridable per site (and per item).

### Data model (new tables, migration-per-iteration)
| Table | Purpose | Written at level |
|---|---|---|
| `captures` | item, captured_at, source (page/youtube/pdf), content_hash, word_count, language, retention, pipeline_version | all but skip |
| `content_text` | extracted main text (and transcript) | full |
| `content_meta` | author, published, description, headings, OG/JSON-LD types, key phrases | full, digest |
| `fingerprints` | content hash, MinHash signature | full, digest, vectors |
| `links` | outgoing links: from item → url / item key | full, digest |
| `chunks` | chunk spans + text | full (spans only otherwise) |
| `vectors` | chunk / pooled vectors: profile, purpose, template, pipeline_version | full, digest, vectors |
| `derived` | any inferred fact: kind, value, method, model, confidence, created_at | full, digest |
| `suggestions` | proposed tags/groups/clusters and the user's accept/dismiss | all |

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

### 7.0 — Prerequisites · `planned`
- [ ] `llama-server` works on this machine (currently broken: Homebrew llama.cpp can't find
      `libggml.0.dylib` → `brew reinstall llama.cpp` or `brew upgrade ggml llama.cpp`; user action)
- [ ] Models available to our data dir (link to the three GGUFs already in
      `an existing models folder`, or copy) — decide link vs copy
- [ ] Confirm free-threaded Python 3.14 installs for: an HTML extractor (trafilatura/lxml or
      fallback), numpy, scikit-learn, sqlite-vec, umap-learn (numba) — record results here

**Acceptance:** `infocab models check` lists each profile as runnable and embeds a test sentence.

### 7.1 — Capture · `planned`
- [ ] Extension: `<all_urls>` content script (thin): serialize rendered DOM, language, scroll
      position; gzip (CompressionStream) + base64; `page_capture` protocol message
- [ ] Inject into tabs already loaded at startup (`tabs.executeScript`)
- [ ] Triggers and dedupe (load, in-page navigation, idle; once per content hash)
- [ ] Server: bounded in-memory ingestion queue; retention settings (global + per site);
      skip list (empty by default)
- [ ] Settings UI: retention default, per-site overrides, "forget this site's content"

**Acceptance:** 50 open tabs captured within a minute of startup; capture adds < 50 ms
main-thread time on a typical article (measured); no raw HTML on disk at any level.

### 7.2 — Extract · `planned`
- [ ] Main text + title/author/dates/description/headings/links/language/word count
- [ ] Structured data: OpenGraph, schema.org JSON-LD (Article, VideoObject, Product, …)
- [ ] YouTube: description, chapters, captions (content script reads caption tracks in-page)
- [ ] PDFs in Firefox's viewer: text layer
- [ ] Fingerprints: normalized-text hash + MinHash
- [ ] Persist per retention level (tests per level: exactly the right tables written)

**Acceptance:** on a fixture set of handcrafted/saved pages, main text recall ≥ 0.9 against
hand-marked text; metadata fields correct; a `vectors`-level item stores no text anywhere.

### 7.3 — Search inside pages · `planned`
- [ ] FTS over `content_text` (full) and key phrases/headings (digest); snippets with highlights
- [ ] Results say *why* they matched (title / text / transcript / key phrase / meaning)
- [ ] Transcript hits deep-link to the moment in the video

**Acceptance:** a phrase that appears only in a page's body (full) or a transcript finds it,
with a snippet, in under 200 ms at 5,000 items.

### 7.4 — Reading time & reading position · `planned`
- [ ] Reading time = words ÷ 230 wpm → planner plans articles alongside videos
- [ ] Scroll position reported as progress; opening an article restores it

**Acceptance:** Plan page can include articles; reopening an article lands where you stopped.

### 7.5 — Read unloaded tabs now · `planned`
- [ ] User-triggered: load N at a time (default 3), wait for capture, unload again; progress
      and cancel in the UI

**Acceptance:** 100 unloaded tabs captured without more than N loaded at once; all re-unloaded.

### 7.6 — Embeddings · `planned`
- [ ] Copy + adapt profiles, runtime, token counting, recovery, chunker, reference check (ADR-0012)
- [ ] Embed in the ingestion path (before retention); pooled item vectors (mean of chunks)
- [ ] `infocab models verify`: recompute pooled vectors, compare a sample with the reference

**Acceptance:** 0 verification mismatches on the fixture set; invalid vectors never stored.

### 7.7 — Mechanical structure · `planned`
- [ ] Opened together (window + time), read/watched in sequence (activity log)
- [ ] Same content at different URLs (hash / MinHash) → merge suggestions
- [ ] Link graph between items; "links here" on the item page

### 7.8 — Semantic structure · `planned`
- [ ] Similar to this (meaning), across sites
- [ ] UMAP → HDBSCAN clusters; c-TF-IDF names; explain panel (site/channel shares, typical
      items); per-cluster stability (bootstrap Jaccard; noise excluded)
- [ ] Discovery UI: "these N look like one topic" → accept as tag / group / stash, or dismiss
- [ ] Unit tests for the clustering core on synthetic data

### 7.9 — Summaries & labels · `planned`
- [ ] Extractive summaries and key phrases (local, no LLM)
- [ ] Optional local-LLM labels with JSON-schema output; off by default

## Risks & open questions
| Risk / question | Mitigation / decision point |
|---|---|
| Capture slows pages | idle-time capture, size cap, measured budget (7.1 acceptance) |
| Free-threaded 3.14 can't install an extractor | evaluate in 7.0; fallback in-house extractor on the stdlib HTML parser |
| llama-server broken locally | user reinstalls (7.0); embeddings iterations wait, 7.1–7.5 don't |
| Embeddings can be partly inverted | documented in ADR-0011; data dir is private |
| Model change without stored text | vectors record pipeline version; re-capture on next load / 7.5 |
| Default retention level | `digest` proposed — **user to confirm** |
| Models: link or copy from an earlier project | **user to decide** in 7.0 |

## Change log
- 2026-12-10 — Plan created from ADR-0010/0011/0012 and the earlier project's audit.
