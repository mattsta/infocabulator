# 0012 — Our own embedding implementation, adapted from an earlier project

**Status:** Accepted (2026-12-10)

## Context
An earlier project of the author's has a measured local embedding stack
(official GGUF models served by `llama-server --embeddings`, prompts copied from
each model's published config, reference verification, recursive chunking,
UMAP → HDBSCAN clustering, c-TF-IDF naming, sweeps). Options: share it as a
library, or copy it.

## Decision
**Copy and adapt** into `infocabulator` as a single-purpose, tightly coupled
implementation (the user's call: best accuracy, performance, usability and
interactivity for this product). No shared package, no runtime dependency on
the other repo.

Carried over (adapted to our architecture — domain/storage/services layers,
container wiring, job queue, tests):
- model profiles with per-purpose prompts (`query`, `document`, `clustering`),
  context and pooling from the model card;
- one `llama-server` per profile, started/stopped by the server, exact token
  counts via `/tokenize`, over-length inputs split never truncated;
- invalid-vector rejection and recovery (restart, retry, one-by-one);
- the recursive structure-aware chunker (exact character spans);
- reference verification against sentence-transformers in an isolated env;
- clustering pipeline and c-TF-IDF-over-documents naming.

Improved on the way in (from the 2026-12-10 audit):
- stability measured without treating HDBSCAN noise as a cluster, plus
  per-cluster (bootstrap Jaccard) stability;
- unit tests for the clustering core on synthetic data;
- silhouette reported alongside coverage.

## Consequences
+ We can tune everything for tabs/pages/transcripts without cross-repo coupling.
− Fixes in one project don't flow to the other automatically.
