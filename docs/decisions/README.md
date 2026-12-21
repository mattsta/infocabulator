# Architecture Decision Records

One file per decision: `NNNN-short-title.md` with Status / Context / Decision /
Consequences. Superseding a decision = new ADR + mark the old one _Superseded by NNNN_.

| ADR                                               | Title                                                                 | Status   |
| ------------------------------------------------- | --------------------------------------------------------------------- | -------- |
| [0001](0001-python-server-thin-extension.md)      | Python server owns logic; extension is a thin bridge                  | Accepted |
| [0002](0002-sqlite-fts5-storage.md)               | SQLite + FTS5 trigram for storage and search                          | Accepted |
| [0003](0003-content-identity-and-tab-uids.md)     | Content-derived item keys; session-persisted tab UIDs                 | Accepted |
| [0004](0004-full-snapshot-sync.md)                | Full debounced snapshots instead of event deltas                      | Accepted |
| [0005](0005-firefox-mv2-persistent-background.md) | Firefox MV2 with persistent background page                           | Accepted |
| [0006](0006-agent-namespacing-for-federation.md)  | Agent/instance namespacing to enable future federation                | Accepted |
| [0007](0007-lan-hub-multi-machine.md)             | Multi-machine via one LAN hub server                                  | Accepted |
| [0008](0008-external-lookups-oembed-only.md)      | External lookups: oEmbed only; everything else from live pages        | Accepted |
| [0009](0009-two-way-bridge-primitive-commands.md) | Two-way bridge: server decides, extension executes primitives         | Accepted |
| [0010](0010-full-page-content-capture.md)         | Capture full page content from every loaded page                      | Accepted |
| [0011](0011-content-retention-levels.md)          | Content retention levels: process everything, keep only what's needed | Accepted |
| [0012](0012-own-embedding-implementation.md)      | Our own embedding implementation, adapted from an earlier project     | Accepted |
| [0013](0013-active-only-by-default.md)            | Only open tabs matter: active by default everywhere; history expires  | Accepted |
| [0014](0014-small-visualization-modules.md)       | Small plain-JS visualization modules for the dashboard (amends 0001)  | Accepted |
| [0015](0015-eva-ui-and-layout-system.md)          | eva-ui as the UI kit, with our own layout system (grid, page anatomy) | Accepted |
| [0016](0016-self-managing-islands.md)             | Self-managing islands: backups, undo, health, service; network later  | Accepted |
| [0017](0017-topic-splits-are-your-choice.md)      | Splitting a topic is your choice, stored as page groups               | Accepted |
