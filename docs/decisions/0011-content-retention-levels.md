# 0011 — Content retention levels: process everything, keep only what's needed

**Status:** Accepted (2026-12-10)

## Context

ADR-0010 lets the extension read every page. Keeping a plain-text copy of
everything you browse is more than most uses need. The user proposed an
embedding endpoint that parses, normalizes and embeds page content _without_
keeping the page text: a deliberate reduction from "a copy of everything".

## Decision

One ingestion pipeline for all content (pages, transcripts, PDFs):

    capture → extract → normalize → chunk → embed / derive → **retain (policy)**

Everything up to _retain_ happens **in memory**. The retention level, chosen per
site with a global default, decides what is written to disk:

| Level              | Kept on disk                                                                                        | You can do                                                                                   |
| ------------------ | --------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| `full`             | extracted text + metadata + derived data + vectors                                                  | exact search with snippets, reading position, summaries, everything                          |
| `digest` (default) | metadata (title, author, dates, language, word count, headings), key phrases, fingerprints, vectors | meaning search, clustering, similar items, reading time, keyword-ish search over key phrases |
| `vectors`          | vectors, fingerprints, word count                                                                   | meaning search, clustering, similar items, duplicate detection                               |
| `skip`             | nothing beyond the browser facts                                                                    | —                                                                                            |

- Raw HTML is never written to disk at any level. The in-memory queue is
  bounded; if the model server is down, `vectors`/`digest` captures wait in
  memory (size-capped) and are otherwise dropped — the next page load
  re-captures them.
- Fingerprints = content hash + MinHash signature (duplicate detection across
  URLs without keeping text).
- Every stored vector records model, profile, chunker and pipeline version, so a
  later model change can tell which items must be re-captured (text isn't kept
  to re-embed from, except at `full`).

## Honest limits

- **Embeddings are not encryption.** Published inversion attacks reconstruct
  much of short texts from their embeddings. `digest`/`vectors` reduce what is
  stored and make casual reading impossible; they don't make content secret.
  The database stays local; the data directory should be treated as private.
- Changing models without stored text means re-capturing pages as they are
  next loaded (or via "read unloaded tabs now").

## Consequences

- One pipeline, one place for the policy; the level is a property of storage,
  not a different code path.
- The default keeps a useful working set without a plain copy of the web.
  − Exact phrase search and snippets exist only for `full` sites.
