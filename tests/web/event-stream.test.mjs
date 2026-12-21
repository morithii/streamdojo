// node --test tests/web/event-stream.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { audioEvent, crc32, decodeMessage, encodeMessage, readTranscript } from "../../web/js/event-stream.js";

const bytes = (s) => new TextEncoder().encode(s);

test("crc32 is the standard CRC-32", () => {
  assert.equal(crc32(bytes("123456789")), 0xcbf43926);
  assert.equal(crc32(new Uint8Array(0)), 0);
});

test("an audio event round-trips with its headers and payload", () => {
  const pcm = new Int16Array([1, -1, 32767, -32768]).buffer;
  const message = decodeMessage(audioEvent(pcm));
  assert.equal(message.headers[":event-type"], "AudioEvent");
  assert.equal(message.headers[":message-type"], "event");
  assert.equal(message.headers[":content-type"], "application/octet-stream");
  assert.deepEqual([...new Int16Array(message.payload.slice().buffer)], [1, -1, 32767, -32768]);
});

test("the empty audio event that ends a stream is 12 + headers + 4 bytes", () => {
  const frame = audioEvent();
  const view = new DataView(frame.buffer);
  assert.equal(view.getUint32(0), frame.length);
  assert.equal(frame.length, 12 + view.getUint32(4) + 4);
});

test("a damaged message is refused", () => {
  const frame = audioEvent(new Int16Array([5, 6]).buffer);
  frame[frame.length - 6] ^= 0xff;
  assert.throws(() => decodeMessage(frame), /checksum/);
});

test("transcript events give finished lines and the line still being spoken", () => {
  const event = encodeMessage({ ":event-type": "TranscriptEvent", ":message-type": "event", ":content-type": "application/json" },
    bytes(JSON.stringify({ Transcript: { Results: [
      { IsPartial: false, Alternatives: [{ Transcript: "CloudFront caches at the edge." }] },
      { IsPartial: true, Alternatives: [{ Transcript: "Can I ask about" }] },
      { IsPartial: false, Alternatives: [{ Transcript: "  " }] }] } })));
  assert.deepEqual(readTranscript(decodeMessage(event)), { finals: ["CloudFront caches at the edge."], partial: "Can I ask about" });
});

test("an exception from Transcribe becomes a readable error", () => {
  const event = encodeMessage({ ":message-type": "exception", ":exception-type": "BadRequestException" },
    bytes(JSON.stringify({ Message: "Your request timed out because no new audio was received for 15 seconds." })));
  assert.match(readTranscript(decodeMessage(event)).error, /no new audio/);
});
