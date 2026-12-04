// =============================================================================
// Re-process progress for the educator's review page: which step a redraft / re-transcribe is on.
// Built from what the pipeline records on the lesson (stage, captionStatus, subtitle languages...).
// No DOM here - tested with Node: node --test tests/web/progress.test.mjs
// =============================================================================
export const STALL_MINUTES = 30;            // the API also allows a new re-process after this long
const AFTER_TRANSCRIBING = ["TRANSLATING", "SAFETY_CHECK", "DRAFTING", "DRAFT_READY"];
const AFTER_TRANSLATING = ["SAFETY_CHECK", "DRAFTING", "DRAFT_READY"];

// How long each step usually takes, in seconds. Transcribe grows with the film; ClipSensei's 4-5 calls don't much.
const DRAFT_SECONDS = 150;
const TRANSLATE_SECONDS = 60;
const transcribeSeconds = (durationMs) => 60 + 0.4 * ((durationMs || 300_000) / 1000);

// An honest estimate of how far along it is: each step owns a share of the bar, and within the step it's in,
// the bar moves with the time that has passed - but never past the end of that step, and never to 100%
// before it has really finished.
export function estimatePercent(progress, steps, nowSeconds = Date.now() / 1000) {
  const p = progress || {};
  const durations = p.reprocessMode === "captions"
    ? [transcribeSeconds(p.durationMs), TRANSLATE_SECONDS, DRAFT_SECONDS] : [DRAFT_SECONDS];
  const total = durations.reduce((a, b) => a + b, 0);
  const active = steps.findIndex((s) => s.state === "active" || s.state === "todo");
  if (active < 0) return 99;
  const start = durations.slice(0, active).reduce((a, b) => a + b, 0);
  const end = start + durations[active];
  const elapsed = Math.max(0, nowSeconds - p.reprocessStartedAt);
  const within = Math.min(Math.max(elapsed, start), end - durations[active] * 0.05);   // stop just short of the step's end
  return Math.max(1, Math.min(99, Math.round((within / total) * 100)));
}

// progress: { reprocessStartedAt (seconds) | null, reprocessMode, stage, captionStatus, objectivesStatus, languages: [], durationMs }
// -> { running, failed, stalled, percent, steps: [{ label, state: "done"|"active"|"todo"|"failed", detail }] }
export function reprocessSteps(progress, nowSeconds = Date.now() / 1000) {
  const p = progress || {};
  if (!p.reprocessStartedAt) return { running: false, failed: false, stalled: false, steps: [] };
  const stage = p.stage || "";
  const steps = [];
  if (p.reprocessMode === "captions") {
    const captionsFailed = p.captionStatus === "FAILED";
    const transcribed = AFTER_TRANSCRIBING.includes(stage) || (p.languages || []).length > 0;
    steps.push({ label: "Transcribing", state: captionsFailed && !transcribed ? "failed" : transcribed ? "done" : "active",
                 detail: captionsFailed && !transcribed ? "Transcribe couldn't finish" : "" });
    const translated = AFTER_TRANSLATING.includes(stage);
    steps.push({ label: "Translating", state: captionsFailed && transcribed ? "failed" : translated ? "done" : transcribed ? "active" : "todo",
                 detail: (p.languages || []).length ? `${p.languages.length} language${p.languages.length === 1 ? "" : "s"} ready: ${p.languages.join(", ")}` : "" });
  }
  const draftFailed = p.objectivesStatus === "FAILED";
  steps.push({ label: "ClipSensei drafting", state: draftFailed ? "failed" : stage === "DRAFTING" ? "active" : "todo",
               detail: draftFailed ? "ClipSensei couldn't draft - try again" : "" });
  const failed = steps.some((s) => s.state === "failed");
  const stalled = !failed && nowSeconds - p.reprocessStartedAt > STALL_MINUTES * 60;
  // The first step not yet done counts as active for the estimate (a redraft's drafting starts as soon as it's queued)
  return { running: !failed && !stalled, failed, stalled, steps, percent: estimatePercent(p, steps, nowSeconds) };
}
