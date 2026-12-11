// YouTube transcripts (M7.2). YouTube refuses direct caption downloads without a client
// attestation token (verified 2026-12-11: empty bodies / "Precondition check failed"),
// so we *listen*: when YouTube's own page fetches captions (CC on) or a transcript
// ("Show transcript"), Firefox's filterResponseData lets us read that response.

export function clock(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const pad = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(s % 60)}` : `${m}:${pad(s % 60)}`;
}

const clean = (text) => text.replace(/\s+/g, " ").trim();

// Player captions: json3 ({events:[{tStartMs, segs:[{utf8}]}]}) or XML (<p t="ms">…</p>, <text start="s">…</text>).
export function parseTimedText(body) {
  const lines = [];
  const trimmed = body.trimStart();
  if (trimmed.startsWith("{")) {
    for (const event of JSON.parse(trimmed).events ?? []) {
      const text = clean((event.segs ?? []).map((s) => s.utf8 ?? "").join(""));
      if (text) lines.push(`[${clock((event.tStartMs ?? 0) / 1000)}] ${text}`);
    }
    return lines.join("\n");
  }
  const decode = (s) =>
    s.replace(/<[^>]+>/g, "").replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">")
      .replace(/&quot;/g, '"').replace(/&#39;/g, "'");
  for (const m of trimmed.matchAll(/<p\b[^>]*\bt="(\d+)"[^>]*>([\s\S]*?)<\/p>/g)) {
    const text = clean(decode(m[2]));
    if (text) lines.push(`[${clock(Number(m[1]) / 1000)}] ${text}`);
  }
  for (const m of trimmed.matchAll(/<text\b[^>]*\bstart="([\d.]+)"[^>]*>([\s\S]*?)<\/text>/g)) {
    const text = clean(decode(m[2]));
    if (text) lines.push(`[${clock(Number(m[1]))}] ${text}`);
  }
  return lines.join("\n");
}

// The "Show transcript" panel: youtubei/v1/get_transcript response.
export function parseTranscriptPanel(body) {
  const data = JSON.parse(body);
  const segments =
    data?.actions?.[0]?.updateEngagementPanelAction?.content?.transcriptRenderer?.content
      ?.transcriptSearchPanelRenderer?.body?.transcriptSegmentListRenderer?.initialSegments ?? [];
  return segments
    .map((s) => s.transcriptSegmentRenderer)
    .filter(Boolean)
    .map((r) => [Number(r.startMs ?? 0), clean((r.snippet?.runs ?? []).map((x) => x.text ?? "").join(""))])
    .filter(([, text]) => text)
    .map(([ms, text]) => `[${clock(ms / 1000)}] ${text}`)
    .join("\n");
}

export function videoIdFrom(url) {
  try {
    const u = new URL(url);
    return u.searchParams.get("v") || u.pathname.match(/^\/(?:shorts|live)\/([\w-]{11})/)?.[1] || null;
  } catch {
    return null;
  }
}

// Wire the listener (Firefox-only API; silently absent elsewhere).
export function listenForTranscripts(send) {
  if (!browser.webRequest?.filterResponseData) return false;
  const sent = new Set();
  browser.webRequest.onBeforeRequest.addListener(
    (details) => {
      const filter = browser.webRequest.filterResponseData(details.requestId);
      const chunks = [];
      filter.ondata = (event) => {
        chunks.push(event.data);
        filter.write(event.data); // pass through untouched
      };
      filter.onstop = async () => {
        filter.close();
        try {
          const body = new TextDecoder().decode(await new Blob(chunks).arrayBuffer());
          const panel = details.url.includes("/get_transcript");
          const text = panel ? parseTranscriptPanel(body) : parseTimedText(body);
          if (!text) return;
          const tab = details.tabId >= 0 ? await browser.tabs.get(details.tabId) : null;
          const id = (!panel && new URL(details.url).searchParams.get("v")) || videoIdFrom(tab?.url ?? "");
          if (!id || tab?.incognito) return;
          const key = `${id}|${text.length}`;
          if (sent.has(key)) return;
          sent.add(key);
          const lang = new URL(details.url).searchParams.get("lang");
          send({ url: `https://www.youtube.com/watch?v=${id}`, language: lang, auto: details.url.includes("kind=asr"), text });
        } catch {
          // not a transcript we understand
        }
      };
    },
    { urls: ["*://www.youtube.com/api/timedtext*", "*://www.youtube.com/youtubei/v1/get_transcript*"] },
    ["blocking"],
  );
  return true;
}
