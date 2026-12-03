// Subtitle editor helpers (web/js/vtt.js). Run: node --test tests/web/vtt.test.mjs
// Also run by pytest (tests/test_web_js.py), so CI's `pytest -q` covers it.
import { test } from "node:test";
import assert from "node:assert/strict";
import { changedCues, cueAt, mmss, parseCues, seconds } from "../../web/js/vtt.js";

const VTT = `WEBVTT

1
00:03:25.000 --> 00:03:27.000
Toma Seca,

2
00:03:27.000 --> 00:03:30.000 align:center
la toma seca
no es para emborrachar.
`;

test("cues are numbered from 0, with times in seconds", () => {
  const cues = parseCues(VTT);
  assert.equal(cues.length, 2);
  assert.deepEqual(cues[0], { index: 0, start: 205, end: 207, text: "Toma Seca," });
  assert.equal(cues[1].end, 210);                         // cue settings after the time are ignored
  assert.equal(cues[1].text, "la toma seca\nno es para emborrachar.");
});

test("times read and print the way an educator sees them", () => {
  assert.equal(seconds("01:02:03.500"), 3723.5);
  assert.equal(seconds("03:25.000"), 205);
  assert.equal(mmss(205.9), "03:25");
});

test("the line being spoken is found from the video time", () => {
  const cues = parseCues(VTT);
  assert.equal(cueAt(cues, 206), 0);
  assert.equal(cueAt(cues, 208), 1);
  assert.equal(cueAt(cues, 5), -1);
});

test("only lines that really changed are sent", () => {
  const cues = parseCues(VTT);
  assert.deepEqual(changedCues(cues, { 0: "Tomaseca,", 1: "la toma seca\nno es para emborrachar.  ", 7: "x" }),
                   [{ index: 0, text: "Tomaseca," }]);
  assert.deepEqual(changedCues(cues, { 0: "   " }), []);   // emptying a line isn't an edit
});
