# 0009 — Two-way bridge: the server decides, the extension executes primitives

**Status:** Accepted (2026-12-10)

## Context

Organizing (M3), stashing/restoring (M5) and multi-machine control (M4) all need the
server to change things in the browser: name windows, group tabs, open/close/move
tabs. The question was whether that logic lives in the extension or the server.

## Decision

- All decisions stay in Python: _which_ tabs, _what_ name, _which_ hierarchy level
  becomes a browser group, _what_ a saved session contains.
- The extension exposes a small, growing set of **primitive commands**
  (`activate`, `open`, `set_window_title`, `group_tabs`, `ungroup_tabs`; later
  `close`, `discard`, `open_window`, `move`). Each op is a thin wrapper over one
  WebExtension API call and knows nothing about tags or views.
- Commands are **request/response**: the server awaits a `command_result`
  (default timeout 5 s) so the dashboard can tell the user what actually happened.
- The extension reports optional browser features in `hello.capabilities`
  (e.g. `tab_groups`); the server only offers actions the browser supports.
- The server's tag hierarchy is _projected_ onto the browser's flat native tab
  groups (one level), never the other way around.

## Consequences

- Browser-feature churn is isolated to one small JS file (`background/commands.js`).
- New organizing features are mostly Python + one new primitive at most.
  − Replies arrive on the same socket loop that receives messages, so server code
  running _inside_ the socket handler must not await a command (spawn a task instead).
