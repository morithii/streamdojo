// =============================================================================
// WebVTT helpers for the educator's subtitle editor (web/js/teach.js). No DOM here,
// so they can be tested with Node: node --test tests/web/vtt.test.mjs
// The server (src/educator/app.py) numbers cues the same way: cue 0 is the first spoken line.
// =============================================================================

// "00:03:25.000" or "03:25.000" -> 205 (seconds)
export function seconds(stamp) {
  const parts = String(stamp).trim().split(":").map(Number);
  return parts.reduce((total, part) => total * 60 + part, 0);
}

// 205.4 -> "03:25"
export function mmss(total) {
  const s = Math.max(0, Math.floor(total));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

// WEBVTT text -> [{ index, start, end, text }]
export function parseCues(vtt) {
  const blocks = String(vtt).replace(/\r\n/g, "\n").trim().split("\n\n");
  const cues = [];
  for (const block of blocks) {
    const lines = block.split("\n");
    const timing = lines.findIndex((line) => line.includes("-->"));
    if (timing < 0) continue;                                   // the WEBVTT header, or a NOTE
    const [from, to] = lines[timing].split("-->");
    cues.push({ index: cues.length, start: seconds(from), end: seconds(to.trim().split(/\s+/)[0]),
                text: lines.slice(timing + 1).join("\n") });
  }
  return cues;
}

// The cue being spoken at a moment in the video (or -1)
export function cueAt(cues, time) {
  return cues.findIndex((cue) => time >= cue.start && time < cue.end);
}

// Only the lines that really changed, in the shape the API expects: [{ index, text }]
export function changedCues(cues, edits) {
  return Object.entries(edits)
    .map(([index, text]) => ({ index: Number(index), text: String(text).trim() }))
    .filter(({ index, text }) => cues[index] && text && text !== cues[index].text.trim())
    .sort((a, b) => a.index - b.index);
}
