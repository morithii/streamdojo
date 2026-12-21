// =============================================================================
// Talking to Amazon Transcribe streaming over a WebSocket, without the DOM
// (tested with Node: node --test tests/web/event-stream.test.mjs).
//
// Transcribe's WebSocket speaks "AWS event stream": every message is a binary frame
//   [total length][headers length][prelude CRC32] [headers] [payload] [message CRC32]
// The browser sends AudioEvent frames (16 kHz, 16-bit mono PCM, ~100 ms each) and gets back
// TranscriptEvent frames (JSON): partial results while someone's speaking, then the final line.
// =============================================================================
const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c >>> 0;
  }
  return table;
})();

// The standard CRC-32 (the same one zip files use)
export function crc32(bytes) {
  let c = 0xffffffff;
  for (const b of bytes) c = CRC_TABLE[(c ^ b) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

const encoder = new TextEncoder();
const decoder = new TextDecoder();

// One event-stream message. headers: { name: "string value" } (all Transcribe needs is string headers)
export function encodeMessage(headers, payload = new Uint8Array(0)) {
  const parts = Object.entries(headers).map(([name, value]) => {
    const n = encoder.encode(name);
    const v = encoder.encode(value);
    const h = new Uint8Array(1 + n.length + 1 + 2 + v.length);
    h[0] = n.length;
    h.set(n, 1);
    h[1 + n.length] = 7;                                  // header type 7 = string
    new DataView(h.buffer).setUint16(2 + n.length, v.length);
    h.set(v, 4 + n.length);
    return h;
  });
  const headerLength = parts.reduce((sum, p) => sum + p.length, 0);
  const body = payload instanceof Uint8Array ? payload : new Uint8Array(payload);
  const total = 12 + headerLength + body.length + 4;
  const out = new Uint8Array(total);
  const view = new DataView(out.buffer);
  view.setUint32(0, total);
  view.setUint32(4, headerLength);
  view.setUint32(8, crc32(out.subarray(0, 8)));
  let offset = 12;
  for (const p of parts) { out.set(p, offset); offset += p.length; }
  out.set(body, offset);
  offset += body.length;
  view.setUint32(offset, crc32(out.subarray(0, offset)));
  return out;
}

// ~100 ms of audio. An EMPTY one tells Transcribe the stream has ended, so it sends the last words back.
export function audioEvent(pcm = new ArrayBuffer(0)) {
  return encodeMessage({ ":content-type": "application/octet-stream", ":event-type": "AudioEvent", ":message-type": "event" },
    new Uint8Array(pcm));
}

export function decodeMessage(buffer) {
  const bytes = buffer instanceof Uint8Array ? buffer : new Uint8Array(buffer);
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const total = view.getUint32(0);
  const headerLength = view.getUint32(4);
  if (total !== bytes.length) throw new Error("Incomplete message");
  if (crc32(bytes.subarray(0, 8)) !== view.getUint32(8)) throw new Error("Bad prelude checksum");
  if (crc32(bytes.subarray(0, total - 4)) !== view.getUint32(total - 4)) throw new Error("Bad message checksum");
  const headers = {};
  const end = 12 + headerLength;
  let offset = 12;
  while (offset < end) {
    const nameLength = bytes[offset];
    const name = decoder.decode(bytes.subarray(offset + 1, offset + 1 + nameLength));
    offset += 1 + nameLength;
    const type = bytes[offset];
    offset += 1;
    if (type === 0 || type === 1) headers[name] = type === 0;
    else if (type === 2) { headers[name] = view.getInt8(offset); offset += 1; }
    else if (type === 3) { headers[name] = view.getInt16(offset); offset += 2; }
    else if (type === 4) { headers[name] = view.getInt32(offset); offset += 4; }
    else if (type === 5 || type === 8) { headers[name] = Number(view.getBigInt64(offset)); offset += 8; }
    else if (type === 6 || type === 7) {
      const length = view.getUint16(offset);
      const value = bytes.subarray(offset + 2, offset + 2 + length);
      headers[name] = type === 7 ? decoder.decode(value) : value;
      offset += 2 + length;
    } else if (type === 9) { offset += 16; }               // uuid: not used by Transcribe
    else throw new Error(`Unknown header type ${type}`);
  }
  return { headers, payload: bytes.subarray(end, total - 4) };
}

// What a message from Transcribe means for us: finished lines, the line still being spoken, or an error
export function readTranscript(message) {
  const { headers, payload } = message;
  if (headers[":message-type"] === "exception" || headers[":message-type"] === "error") {
    let text = headers[":exception-type"] || headers[":error-code"] || "Transcribe error";
    try { text = JSON.parse(decoder.decode(payload)).Message || text; } catch { /* not JSON */ }
    return { error: text, finals: [], partial: null };
  }
  if (headers[":event-type"] !== "TranscriptEvent") return { finals: [], partial: null };
  const results = JSON.parse(decoder.decode(payload)).Transcript?.Results || [];
  const finals = [];
  let partial = null;
  for (const r of results) {
    const text = (r.Alternatives?.[0]?.Transcript || "").trim();
    if (!text) continue;
    if (r.IsPartial) partial = text;
    else finals.push(text);
  }
  return { finals, partial };
}
