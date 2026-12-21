# 0010 — Capture full page content from every loaded page

**Status:** Accepted (2026-12-10)

## Context

Until now the extension only read YouTube pages; every other item reached the
server as title + URL, so search and clustering worked on ~7-word titles. The
extension runs in the user's own private browser for their own information
management, and the user explicitly granted it permission to read every page.

## Decision

- The extension requests access to **all sites** (`<all_urls>`) and injects a
  small capture script into every loaded http(s) page, including tabs that were
  already loaded when the extension started (`tabs.executeScript`).
- The script stays thin (ADR-0001): after the page renders (load, in-page
  navigation, idle) it sends the **rendered HTML** plus a few live-only signals
  (language, scroll position, YouTube player data/captions) to the server,
  gzip-compressed, size-capped.
- **All extraction runs in Python** on the server: main text, metadata,
  embedded structured data (OpenGraph, schema.org JSON-LD), headings, outgoing
  links, transcripts. Extraction is a background job queue like resolution.
- Three tiers of data, never mixed: **browser facts** (tabs, times),
  **captured content** (what the page contained, with capture time and hash),
  **derived data** (models' output, with model + confidence). Derived data
  never overwrites the other two.
- ADR-0008 still holds: the server makes no outside requests beyond oEmbed. All
  page content comes from pages the browser loaded. Loading _unloaded_ tabs to
  read them is a user-triggered action (it is real traffic and memory).
- A user-editable skip list exists but is empty by default (user's choice).

## Consequences

- Full-text search inside pages and transcripts; clustering on meaning; reading
  time and reading position for articles, not just videos.
  − Storage grows: extracted text is kept; raw HTML only short-term (size-capped)
  for re-extraction when the extractor improves.
  − Content scripts must never slow pages: capture runs when idle and skips huge DOMs.
