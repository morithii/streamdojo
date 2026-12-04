// Re-process progress (web/js/progress.js). Run: node --test tests/web/progress.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { reprocessSteps } from "../../web/js/progress.js";

const now = 1_000_000;
const states = (r) => r.steps.map((s) => `${s.label}:${s.state}`);

test("nothing running: no tracker", () => {
  assert.deepEqual(reprocessSteps({ reprocessStartedAt: null }, now), { running: false, failed: false, stalled: false, steps: [] });
});

test("a re-transcribe moves through transcribing, translating and drafting", () => {
  const base = { reprocessStartedAt: now - 60, reprocessMode: "captions", captionStatus: "PENDING", languages: [] };
  assert.deepEqual(states(reprocessSteps({ ...base, stage: "TRANSCRIBING" }, now)),
                   ["Transcribing:active", "Translating:todo", "ClipSensei drafting:todo"]);
  const translating = reprocessSteps({ ...base, stage: "TRANSLATING", languages: ["gl", "en"] }, now);
  assert.deepEqual(states(translating), ["Transcribing:done", "Translating:active", "ClipSensei drafting:todo"]);
  assert.equal(translating.steps[1].detail, "2 languages ready: gl, en");
  assert.deepEqual(states(reprocessSteps({ ...base, stage: "DRAFTING", languages: ["gl", "en", "fr", "es", "it", "el"] }, now)),
                   ["Transcribing:done", "Translating:done", "ClipSensei drafting:active"]);
});

test("a redraft shows only the drafting step", () => {
  const r = reprocessSteps({ reprocessStartedAt: now - 10, reprocessMode: "draft", stage: "DRAFTING" }, now);
  assert.deepEqual(states(r), ["ClipSensei drafting:active"]);
  assert.ok(r.running);
});

test("failures and stalls stop the spinner", () => {
  const failed = reprocessSteps({ reprocessStartedAt: now - 60, reprocessMode: "captions", captionStatus: "FAILED", stage: "TRANSCRIBING" }, now);
  assert.ok(failed.failed && !failed.running);
  const draftFailed = reprocessSteps({ reprocessStartedAt: now - 60, reprocessMode: "draft", objectivesStatus: "FAILED" }, now);
  assert.ok(draftFailed.failed);
  const stalled = reprocessSteps({ reprocessStartedAt: now - 31 * 60, reprocessMode: "draft", stage: "DRAFTING" }, now);
  assert.ok(stalled.stalled && !stalled.running);
});

test("the bar moves with time inside the current step, and never reaches 100% early", () => {
  const draft = (ago) => reprocessSteps({ reprocessStartedAt: now - ago, reprocessMode: "draft", stage: "DRAFTING" }, now).percent;
  assert.ok(draft(10) < draft(60) && draft(60) < draft(140));
  assert.ok(draft(600) <= 95);                                   // past the usual time: waits just short of the end
  const film = { reprocessMode: "captions", captionStatus: "PENDING", durationMs: 300_000, languages: [] };
  const transcribing = reprocessSteps({ ...film, reprocessStartedAt: now - 1000, stage: "TRANSCRIBING" }, now).percent;
  const translating = reprocessSteps({ ...film, reprocessStartedAt: now - 1, stage: "TRANSLATING", languages: ["gl"] }, now).percent;
  assert.ok(transcribing < 50 && translating >= 46);             // a finished step jumps the bar forward
});
