// =============================================================================
// Re-process progress for the educator's review page: which step a redraft / re-transcribe is on.
// Built from what the pipeline records on the lesson (stage, captionStatus, subtitle languages...).
// No DOM here - tested with Node: node --test tests/web/progress.test.mjs
// =============================================================================
export const STALL_MINUTES = 30;            // the API also allows a new re-process after this long
const AFTER_TRANSCRIBING = ["TRANSLATING", "SAFETY_CHECK", "DRAFTING", "DRAFT_READY"];
const AFTER_TRANSLATING = ["SAFETY_CHECK", "DRAFTING", "DRAFT_READY"];

// progress: { reprocessStartedAt (seconds) | null, reprocessMode, stage, captionStatus, objectivesStatus, languages: [] }
// -> { running, failed, stalled, steps: [{ label, state: "done"|"active"|"todo"|"failed", detail }] }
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
  return { running: !failed && !stalled, failed, stalled, steps };
}
