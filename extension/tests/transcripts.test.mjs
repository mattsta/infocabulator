// Run with: node --test extension/tests  (needs no browser)
import assert from "node:assert/strict";
import test from "node:test";
import { clock, parseTimedText, parseTranscriptPanel, videoIdFrom } from "../background/transcripts.js";

test("clock formats seconds", () => {
  assert.equal(clock(75), "1:15");
  assert.equal(clock(3725), "1:02:05");
});

test("json3 captions", () => {
  const body = JSON.stringify({ events: [{ tStartMs: 0, segs: [{ utf8: "hello " }, { utf8: "world" }] },
    { tStartMs: 754000, segs: [{ utf8: "\n" }] }, { tStartMs: 75000, segs: [{ utf8: "spice  blend" }] }] });
  assert.equal(parseTimedText(body), "[0:00] hello world\n[1:15] spice blend");
});

test("xml captions (srv3 and legacy)", () => {
  assert.equal(parseTimedText('<timedtext><body><p t="1500">a &amp; b</p></body></timedtext>'), "[0:01] a & b");
  assert.equal(parseTimedText('<transcript><text start="62.5">it&#39;s here</text></transcript>'), "[1:02] it's here");
});

test("transcript panel", () => {
  const seg = (ms, t) => ({ transcriptSegmentRenderer: { startMs: String(ms), snippet: { runs: [{ text: t }] } } });
  const body = JSON.stringify({ actions: [{ updateEngagementPanelAction: { content: { transcriptRenderer: { content: {
    transcriptSearchPanelRenderer: { body: { transcriptSegmentListRenderer: { initialSegments: [seg(0, "intro"), seg(754000, "zanzibar")] } } } } } } } }] });
  assert.equal(parseTranscriptPanel(body), "[0:00] intro\n[12:34] zanzibar");
});

test("video ids", () => {
  assert.equal(videoIdFrom("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=5"), "dQw4w9WgXcQ");
  assert.equal(videoIdFrom("https://www.youtube.com/shorts/dQw4w9WgXcQ"), "dQw4w9WgXcQ");
  assert.equal(videoIdFrom("not a url"), null);
});
