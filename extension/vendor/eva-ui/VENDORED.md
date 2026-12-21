# eva-ui (vendored)

Private copy of eva-ui, the project's UI kit (ADR-0015). Do not edit files here:
override in `static/app.css` (unlayered rules beat eva-ui's `@layer eva`).

- Source: eva-ui's `components/eva-ui` folder (re-vendor with `devtools.vendor_eva SRC`)
- Commit: ffa3141 Format Markdown with Prettier and keep the generated reference formatted
- Copied: 2026-12-21
- Left out: the opt-in WebGPU post layer (`js/post/`, `js/components/post-layer.js`);
  demos, docs site and tests. Fonts are self-hosted separately (`static/vendor/fonts/`).

Update: `uv run --project server python -m devtools.vendor_eva <path to eva-ui>`.
