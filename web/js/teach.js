// =============================================================================
// Instructor dashboard (instructors only - the API enforces this, the UI just hides the link).
//
//   #/teach                    drafts waiting for review + published lessons
//   #/teach/review/<id>        WATCH the lesson, edit ClipSensei's objectives, publish or reject
//   #/teach/insights/<id>      what's sticking, what isn't, who needs help (+ ClipSensei's note)
//   #/teach/leaderboard/<topic> the class for one course, ranked by dojo points (see leaderboard.js)
//   #/teach/vocabulary         words Transcribe should recognise (names, places, specialist terms)
//
// The educator sees the answer keys here; learners never can (separate table, separate IAM).
// =============================================================================
import { confirmDialog, el, sensei } from "./dom.js";
import { api } from "./api.js";
import { lessonPlayer } from "./player.js";
import { deleteControl } from "./remove.js";
import { changedCues, cueAt, mmss, parseCues } from "./vtt.js";
import { spokenLanguageOptions } from "./languages.js";
import { reprocessSteps } from "./progress.js";

const MAX_OBJECTIVES = 5;
const enc = encodeURIComponent;
const percent = (rate) => (rate === null || rate === undefined ? "–" : `${Math.round(rate * 100)}%`);

// ---------------------------------------------------------------------------
// Dashboard
// ---------------------------------------------------------------------------
let dashboardTimer = null;

export async function renderTeach(app) {
  clearTimeout(dashboardTimer);
  const [{ lessons: drafts }, { rows }] = await Promise.all([api("/lessons"), api("/catalogue")]);
  const published = rows.flatMap((row) => row.lessons.map((lesson) => ({ ...lesson, topicName: row.topicName })));

  app.replaceChildren(
    el("section", { className: "teach" },
      el("div", { className: "teach-head" },
        el("div", {},
          el("p", { className: "eyebrow" }, "Instructor"),
          el("h1", {}, "Your dojo"),
          el("a", { className: "btn", href: "#/create" }, "⬆ Upload a lesson"),
          " ",
          el("a", { className: "btn ghost", href: "#/live" }, "🎙 Live Dojo"),
          " ",
          el("a", { className: "btn ghost", href: "#/teach/leaderboard" }, "🏆 Leaderboard"),
          " ",
          el("a", { className: "btn ghost", href: "#/teach/vocabulary" }, "📖 Vocabulary"),
          " ",
          el("a", { className: "btn ghost", href: "#/teach/plans" }, "📝 Lesson plan examples"),
        ),
        sensei(drafts.length
          ? `${drafts.length} lesson${drafts.length === 1 ? "" : "s"} waiting for your review. I drafted the questions - you have the final say.`
          : "Nothing waiting for review. Check how your published lessons are sticking."),
      ),
      el("h2", {}, "Drafts to review"),
      drafts.length
        ? el("div", { className: "teach-list" }, ...drafts.map((d) =>
            el("article", { className: "teach-item" },
              el("div", {},
                el("h3", {}, d.title || "Untitled lesson", " ", safetyTag(d.moderationStatus),
                  d.draftWarning ? el("span", { className: "tag warn" }, "transcript unclear") : null),
                el("p", { className: "meta" }, `${d.objectiveCount || 0} objective(s) drafted by ClipSensei · subtitles: ${(d.captionStatus || "").toLowerCase() || "–"}`),
                (() => {                                  // a redraft / re-transcribe in progress
                  const view = reprocessSteps(d.progress);
                  if (!view.steps.length) return null;
                  return el("div", { className: "dash-progress" },
                    el("span", { className: `tag ${view.failed ? "bad" : view.stalled ? "warn" : "busy"}` },
                      view.failed ? "re-processing stopped" : view.stalled ? "may have stalled"
                        : `${d.progress.reprocessMode === "captions" ? "re-transcribing" : "redrafting"} · about ${view.percent}%`),
                    stepList(view));
                })(),
              ),
              el("a", { className: "btn", href: `#/teach/review/${enc(d.videoId)}` }, "Review & publish"),
            )))
        : el("p", { className: "meta" }, "No drafts right now. New uploads appear here once ClipSensei has drafted their objectives."),
      el("h2", {}, "Published lessons"),
      published.length
        ? el("div", { className: "teach-list" }, ...published.map((l) =>
            el("article", { className: "teach-item" },
              l.thumbnailUrl ? el("img", { src: l.thumbnailUrl, alt: "", className: "teach-thumb" }) : null,
              el("div", {},
                el("h3", {}, l.title),
                el("p", { className: "meta" }, l.topicName || ""),
              ),
              el("div", { className: "practice-actions" },
                el("a", { className: "btn ghost", href: `#/teach/review/${enc(l.videoId)}` }, "Edit objectives"),
                el("a", { className: "btn", href: `#/teach/insights/${enc(l.videoId)}` }, "Insights"),
              ),
            )))
        : el("p", { className: "meta" }, "Nothing published yet."),
    ),
  );
  if (drafts.some((d) => reprocessSteps(d.progress).running)) {
    dashboardTimer = setTimeout(() => { if (location.hash === "#/teach") renderTeach(app).catch(() => {}); }, 5000);
  }
}

// ---------------------------------------------------------------------------
// Review: edit, add, remove objectives, then publish
// ---------------------------------------------------------------------------
function field(label, control, help) {
  return el("label", { className: "field" }, el("span", {}, label), control, help ? el("small", {}, help) : null);
}

function objectiveForm(lesson, objective, onDone, seek) {
  const isNew = !objective.objectiveId;
  const status = el("p", { className: "status", role: "status" });
  const inputs = {
    objective: el("input", { value: objective.objective || "", placeholder: "Explain why …" }),
    timestamp: el("input", { value: objective.timestamp || "", placeholder: "mm:ss", className: "short" }),
    modelAnswer: el("textarea", { value: objective.modelAnswer || "", rows: 3 }),
    hint: el("input", { value: objective.hint || "" }),
  };
  const pointList = el("div", { className: "stack" });
  const addPoint = (text = "") => {
    const row = el("div", { className: "row-input" },
      el("input", { value: text, placeholder: "One complete idea a good answer must contain" }),
      el("button", { type: "button", className: "btn ghost small", ariaLabel: "Remove point",
                     onclick: () => { if (pointList.children.length > 2) row.remove(); } }, "✕"),
    );
    pointList.append(row);
  };
  const points = (objective.essentialPoints || []).map((p) => (typeof p === "string" ? p : p.text));
  (points.length ? points : ["", ""]).forEach(addPoint);
  const prompts = [0, 1, 2].map((i) => el("input", { value: (objective.prompts || [])[i] || "",
                                                      placeholder: ["Why …?", "What would happen if …?", "Explain to a colleague …"][i] }));

  async function save() {
    const body = {
      objective: inputs.objective.value, timestamp: inputs.timestamp.value.trim(),
      modelAnswer: inputs.modelAnswer.value, hint: inputs.hint.value,
      essentialPoints: [...pointList.querySelectorAll("input")].map((i) => i.value).filter((v) => v.trim()),
      prompts: prompts.map((i) => i.value),
    };
    status.textContent = "Saving…";
    try {
      if (isNew) {
        await api(`/lessons/${enc(lesson.videoId)}/objectives`, { method: "POST", body });
      } else {
        await api(`/lessons/${enc(lesson.videoId)}/objectives/${enc(objective.objectiveId)}`, { method: "PUT", body });
      }
      status.textContent = "Saved.";
      if (isNew) onDone();
    } catch (error) {
      status.textContent = error.message;
    }
  }

  async function remove() {
    if (!(await confirmDialog({ title: "Remove this objective?", message: "Its key ideas, model answer and questions go too.",
                                confirmLabel: "Remove", danger: true }))) return;
    try {
      await api(`/lessons/${enc(lesson.videoId)}/objectives/${enc(objective.objectiveId)}`, { method: "DELETE" });
      onDone();
    } catch (error) {
      status.textContent = error.message;
    }
  }

  return el("article", { className: `objective-card ${isNew ? "new" : ""}` },
    el("div", { className: "objective-head" },
      el("h3", {}, isNew ? "New objective" : `Objective ${objective.objectiveId.replace("obj", "")}`),
      isNew ? el("span", { className: "tag" }, "written by you") : el("span", { className: "tag" }, objective.status === "PUBLISHED" ? "live" : "draft"),
    ),
    field("Objective", inputs.objective, "What the learner should be able to do, starting with a verb."),
    field("Taught at",
      el("div", { className: "row-input" }, inputs.timestamp,
        seek ? el("button", { type: "button", className: "btn ghost small", onclick: () => seek(inputs.timestamp.value) }, "▶ Play from here") : null),
      "Where in the video - check it really is taught there. Learners get a \"Rewatch from\" button."),
    el("fieldset", { className: "field" },
      el("legend", {}, "Key ideas a good answer must contain (2–4, each a different idea)"),
      pointList,
      el("button", { type: "button", className: "btn ghost small",
                     onclick: () => { if (pointList.children.length < 4) addPoint(); } }, "+ Add key idea"),
    ),
    field("Model answer", inputs.modelAnswer, "Shown after marking. Should contain every key idea."),
    field("Hint", inputs.hint, "Nudges without giving the answer away."),
    el("fieldset", { className: "field" },
      el("legend", {}, "Three ways to ask it (first: practice; the others rotate in spaced reviews)"),
      ...prompts,
    ),
    el("div", { className: "practice-actions" },
      el("button", { className: "btn", onclick: save }, isNew ? "Add objective" : "Save changes"),
      !isNew && lesson.objectivesStatus === "DRAFT_READY" && lesson.objectives.length > 1
        ? el("button", { className: "btn ghost", onclick: remove }, "Remove")
        : null,
      isNew ? el("button", { className: "btn ghost", onclick: onDone }, "Cancel") : null,
    ),
    status,
  );
}

// ---------------------------------------------------------------------------
// Safety check (Amazon Rekognition): the AI flags, the educator decides
// ---------------------------------------------------------------------------
function safetyTag(status) {
  if (status === "FLAGGED") return el("span", { className: "tag bad" }, "⚠ flagged");
  if (status === "UNCHECKED") return el("span", { className: "tag warn" }, "not checked");
  if (status === "CLEAN") return el("span", { className: "tag good" }, "✓ safety check");
  return null;                                   // lessons uploaded before the safety check existed
}

function safetyPanel(lesson, seek) {
  const status = lesson.moderationStatus;
  if (!status) return null;
  if (status === "CLEAN") {
    return el("p", { className: "safety clean", role: "status" }, "✓ Safety check passed: ", lesson.moderationNote || "nothing unsafe found.");
  }
  if (status === "UNCHECKED") {
    return el("section", { className: "safety unchecked", role: "status" },
      el("h2", {}, "Safety check didn't run"),
      el("p", {}, lesson.moderationNote || "Please watch the whole video before publishing."));
  }
  const flags = lesson.moderationFlags || [];
  return el("section", { className: "safety flagged", role: "alert" },
    el("h2", {}, `⚠ Safety check flagged ${flags.length} moment${flags.length === 1 ? "" : "s"}`),
    el("p", {}, "Amazon Rekognition found content that may be unsuitable. It can be wrong, so watch each moment and decide. ",
      "You'll be asked to confirm before publishing."),
    el("ul", { className: "flags" }, ...flags.map((f) =>
      el("li", {},
        el("span", { className: "flag-label" }, f.parent ? `${f.parent} › ${f.label}` : f.label),
        el("span", { className: "meta" }, `${f.at}–${f.until} · ${f.confidence}% sure`),
        seek ? el("button", { type: "button", className: "btn ghost small", onclick: () => seek(f.at) }, "▶ Play from here") : null,
      ))),
  );
}

// ---------------------------------------------------------------------------
// ClipSensei's extras: unusable-transcript warning, teacher notes, reflection questions
// ---------------------------------------------------------------------------
// ClipSensei declined to draft: say why, and that a person has to write the objectives
function draftWarningPanel(lesson) {
  if (!lesson.draftWarning) return null;
  return el("section", { className: "safety unchecked", role: "alert" },
    el("h2", {}, "ClipSensei couldn't draft from this transcript"),
    el("p", {}, lesson.draftWarning),
    el("p", { className: "meta" }, "Check the subtitles below. Fix the audio and re-upload, or add the objectives yourself - ",
      "a lesson needs at least one before it can be published."));
}

// Notes for the teacher only - learners never receive these. Drafted by ClipSensei, edited by the educator.
function teacherNotesPanel(lesson, seek, videoId) {
  const notes = lesson.teacherNotes || {};
  const about = el("textarea", { rows: 3, maxLength: 1500, value: lesson.about || "", ariaLabel: "About this film",
    placeholder: "Background ClipSensei may use - who, where, why it matters. Redraft to apply it." });
  const age = el("input", { value: notes.suggestedAge || "", maxLength: 120, placeholder: "e.g. Ages 11+ (KS3 and above)" });
  const context = el("textarea", { rows: 3, maxLength: 1500, value: notes.context || "", ariaLabel: "Context" });
  const moments = el("ul", { className: "flags moments-edit" });
  const status = el("span", { className: "status", role: "status" });

  const momentRow = (m = {}) => {
    const time = el("input", { value: m.timestamp || "", placeholder: "mm:ss", className: "short", ariaLabel: "Time" });
    const topic = el("input", { value: m.topic || "", maxLength: 60, placeholder: "Topic, e.g. Alcohol", ariaLabel: "Topic" });
    const note = el("input", { value: m.note || "", maxLength: 300, placeholder: "What is said or shown", ariaLabel: "Note" });
    const row = el("li", {}, time, topic, note,
      seek ? el("button", { type: "button", className: "btn ghost small", title: "Play from here", onclick: () => seek(time.value) }, "▶") : null,
      el("button", { type: "button", className: "btn ghost small", title: "Remove this moment", onclick: () => row.remove() }, "✕"));
    row.read = () => ({ timestamp: time.value.trim(), topic: topic.value.trim(), note: note.value.trim() });
    return row;
  };
  moments.append(...(notes.sensitiveMoments || []).map(momentRow));

  const save = async () => {
    const list = [...moments.children].map((row) => row.read()).filter((m) => m.timestamp || m.topic || m.note);
    status.textContent = "Saving…";
    try {
      await api(`/lessons/${enc(videoId)}`, { method: "PUT", body: {
        about: about.value, teacherNotes: { suggestedAge: age.value, context: context.value, sensitiveMoments: list } } });
      status.textContent = "Saved.";
    } catch (error) {
      status.textContent = error.message;
    }
  };

  return el("section", { className: "teacher-notes" },
    el("h2", {}, "Teacher notes"),
    el("p", { className: "meta" }, "Drafted by ClipSensei from what is said in the video and the background below - it can't see the picture, ",
      "so watch it too and edit anything. Only educators see these."),
    el("label", { className: "field" }, el("span", {}, "About this film (from the creator)"), about),
    el("label", { className: "field" }, el("span", {}, "Suggested age"), age),
    el("label", { className: "field" }, el("span", {}, "Context"), context),
    el("h3", {}, "Sensitive moments"),
    moments,
    el("button", { type: "button", className: "btn ghost small", onclick: () => moments.append(momentRow()) }, "+ Add a moment"),
    el("div", { className: "row-input" }, el("button", { className: "btn ghost", onclick: save }, "Save teacher notes"), status),
  );
}

// ---------------------------------------------------------------------------
// Lesson plan: ClipSensei's ready-to-teach session (starter, watch, discuss, close) - educators only
// ---------------------------------------------------------------------------
const lines = (value) => value.split("\n").map((line) => line.trim()).filter(Boolean);

function lessonPlanPanel(lesson, videoId) {
  const plan = lesson.lessonPlan || { overview: "", steps: [], glossary: [], adaptations: [] };
  const overview = el("textarea", { rows: 2, maxLength: 600, value: plan.overview || "", ariaLabel: "Overview" });
  const steps = el("ol", { className: "plan-steps" });
  const glossary = el("ul", { className: "plan-glossary" });
  const tips = el("textarea", { rows: 3, value: (plan.adaptations || []).join("\n"), ariaLabel: "Tips",
                                placeholder: "One tip per line, e.g. Younger pupils (KS1): watch once with subtitles off first." });
  const total = el("strong", {});
  const status = el("span", { className: "status", role: "status" });
  const updateTotal = () => {
    const sum = [...steps.children].reduce((n, row) => n + (Number(row.read().minutes) || 0), 0);
    total.textContent = `${sum} minutes`;
  };

  const stepRow = (s = {}) => {
    const title = el("input", { value: s.title || "", maxLength: 120, placeholder: "Step, e.g. What does a marine biologist do?", ariaLabel: "Step title" });
    const minutes = el("input", { type: "number", min: 1, max: 60, value: s.minutes || 5, className: "short", ariaLabel: "Minutes",
                                  oninput: updateTotal });
    const activity = el("textarea", { rows: 2, maxLength: 1500, value: s.activity || "", ariaLabel: "Activity",
                                      placeholder: "What you and the learners do" });
    const questions = el("textarea", { rows: 3, value: (s.questions || []).join("\n"), ariaLabel: "Questions",
                                       placeholder: "Questions for this step, one per line (optional)" });
    const row = el("li", {},
      el("div", { className: "row-input" }, title, minutes, el("span", { className: "meta" }, "min"),
        el("button", { type: "button", className: "btn ghost small", title: "Remove this step",
                       onclick: () => { row.remove(); updateTotal(); } }, "✕")),
      activity, questions);
    row.read = () => ({ title: title.value.trim(), minutes: Number(minutes.value), activity: activity.value.trim(),
                        questions: lines(questions.value) });
    return row;
  };
  const wordRow = (g = {}) => {
    const term = el("input", { value: g.term || "", maxLength: 80, placeholder: "Word, e.g. marine biologist", ariaLabel: "Word" });
    const meaning = el("input", { value: g.meaning || "", maxLength: 300, placeholder: "What it means, for a child", ariaLabel: "Meaning" });
    const row = el("li", {}, term, meaning,
      el("button", { type: "button", className: "btn ghost small", title: "Remove this word", onclick: () => row.remove() }, "✕"));
    row.read = () => ({ term: term.value.trim(), meaning: meaning.value.trim() });
    return row;
  };
  steps.append(...(plan.steps || []).map(stepRow));
  glossary.append(...(plan.glossary || []).map(wordRow));
  updateTotal();

  const save = async () => {
    status.textContent = "Saving…";
    try {
      const saved = await api(`/lessons/${enc(videoId)}`, { method: "PUT", body: { lessonPlan: {
        overview: overview.value.trim(), steps: [...steps.children].map((row) => row.read()),
        glossary: [...glossary.children].map((row) => row.read()), adaptations: lines(tips.value) } } });
      status.textContent = `Saved - ${saved.lessonPlan.totalMinutes} minutes.`;
    } catch (error) {
      status.textContent = error.message;
    }
  };

  return el("section", { className: "lesson-plan" },
    el("div", { className: "row-input" }, el("h2", {}, "Lesson plan"),
      el("a", { className: "btn ghost small", href: `#/teach/plan/${enc(videoId)}`, target: "_blank", rel: "noopener" },
        "🖨 Print view")),
    el("p", { className: "meta" }, lesson.lessonPlan
      ? "Drafted by ClipSensei around the objectives below - a starter, the film with focus questions, a discussion and a close. Edit it to fit your class. Only educators see it."
      : "ClipSensei drafts a lesson plan the next time this lesson is drafted or redrafted. You can also write one here."),
    el("label", { className: "field" }, el("span", {}, "Overview"), overview),
    el("h3", {}, "Steps - ", total),
    steps,
    el("button", { type: "button", className: "btn ghost small", onclick: () => { steps.append(stepRow()); updateTotal(); } }, "+ Add a step"),
    el("h3", {}, "Glossary"),
    glossary,
    el("button", { type: "button", className: "btn ghost small", onclick: () => glossary.append(wordRow()) }, "+ Add a word"),
    el("label", { className: "field" }, el("span", {}, "Tips for different classes"), tips),
    el("div", { className: "row-input" }, el("button", { className: "btn ghost", onclick: save }, "Save lesson plan"), status),
  );
}

// Open "what do you think?" questions shown under the video - never marked, never scored
function reflectionEditor(lesson, videoId) {
  const MAX = 3;
  const existing = lesson.reflectionQuestions || [];
  const inputs = Array.from({ length: MAX }, (_, i) =>
    el("input", { value: existing[i] || "", maxLength: 300, ariaLabel: `Reflection question ${i + 1}`,
                  placeholder: i === 0 ? "e.g. Is this a job you would consider? Why or why not?" : "Optional" }));
  const status = el("span", { className: "status", role: "status" });
  const save = async () => {
    const questions = inputs.map((input) => input.value.trim()).filter(Boolean);
    status.textContent = "Saving…";
    try {
      await api(`/lessons/${enc(videoId)}`, { method: "PUT", body: { reflectionQuestions: questions } });
      status.textContent = "Saved.";
    } catch (error) {
      status.textContent = error.message;
    }
  };
  return el("section", { className: "reflect-edit" },
    el("h2", {}, "Reflection questions"),
    el("p", { className: "meta" }, "Shown to learners under the video to think about or discuss. Not marked, no points. Leave all three empty to show none."),
    el("div", { className: "stack" }, ...inputs),
    el("div", { className: "row-input" }, el("button", { className: "btn ghost", onclick: save }, "Save questions"), status),
  );
}

// ---------------------------------------------------------------------------
// Subtitle editor: fix the lines Transcribe got wrong, while watching
// ---------------------------------------------------------------------------
// Scroll ONLY the subtitle list so a line is visible - never the page. (scrollIntoView scrolls every scrollable
// parent, including the page: while the video played, the page kept jumping down to the subtitles.)
function scrollWithin(box, row) {
  if (!box || !row) return;
  const boxRect = box.getBoundingClientRect();
  const rowRect = row.getBoundingClientRect();
  if (rowRect.top >= boxRect.top && rowRect.bottom <= boxRect.bottom) return;      // already visible: leave it
  const offset = rowRect.top - boxRect.top - (box.clientHeight - rowRect.height) / 2;
  box.scrollTo({ top: box.scrollTop + offset, behavior: "smooth" });
}

function subtitleEditor(lesson, videoId, player, reload) {
  const subs = lesson.subtitles || [];
  if (!subs.length || !player) return null;
  const source = lesson.sourceLanguage || "en";
  const picker = el("select", { ariaLabel: "Language to edit" },
    ...subs.map((sub) => el("option", { value: sub.lang, selected: sub.lang === source },
      sub.lang === source ? `${sub.label} (original)` : sub.label)));
  const search = el("input", { type: "search", placeholder: "Find a word…", ariaLabel: "Find a word in the subtitles" });
  const follow = el("input", { type: "checkbox", checked: true, id: "follow-video" });
  const list = el("ol", { className: "cue-list" });
  const checkPanel = el("div");
  let toCheck = [...(lesson.linesToCheck || [])];

  // A line's text with the words Transcribe was unsure of highlighted (as text nodes - never innerHTML)
  const highlighted = (text, words) => {
    if (!words?.length) return [text];
    const escape = (word) => word.replace(/[.*+?^$()|[\]\\{}]/g, "\\$&");   // treat each word literally
    const pattern = new RegExp("(" + words.map(escape).join("|") + ")", "gi");
    return text.split(pattern).map((part, i) => (i % 2 ? el("mark", {}, part) : part));
  };

  // "Lines to check": the few lines most likely to be misheard - listen, fix or confirm
  const drawCheckPanel = () => {
    rows.forEach((row) => row.classList.remove("flagged"));
    if (picker.value !== source || !toCheck.length) return void checkPanel.replaceChildren();
    toCheck.forEach((line) => rows[line.index]?.classList.add("flagged"));
    checkPanel.replaceChildren(el("section", { className: "lines-to-check" },
      el("h3", {}, `Lines to check (${toCheck.length})`),
      el("p", { className: "meta" }, "ClipSensei can't hear the film, so it points you at the lines most likely to be wrong. ",
        "Listen to each one, then fix it or confirm it's right."),
      el("ul", {}, ...toCheck.map((line) => el("li", {},
        el("button", { type: "button", className: "btn ghost small", title: "Play this line",
                       onclick: () => { const cue = cues[line.index]; if (cue) { player.video.currentTime = cue.start; player.video.play().catch(() => {}); } } },
          `▶ ${line.start}`),
        el("div", { className: "check-body" },
          el("p", { className: "check-text" }, ...highlighted(line.text, line.words)),
          el("p", { className: "meta" }, line.reason),
          line.suggestion ? el("p", { className: "check-suggestion" }, "Suggested: ", el("strong", {}, line.suggestion)) : null),
        el("div", { className: "check-actions" },
          line.suggestion ? el("button", { type: "button", className: "btn ghost small", onclick: () => {
            const box = rows[line.index]?.querySelector("textarea");
            if (!box) return;
            box.value = line.suggestion;
            box.dispatchEvent(new Event("input"));
            rows[line.index].scrollIntoView({ block: "center", behavior: "smooth" });
            status.textContent = "Suggestion added - listen, adjust if needed, then Save subtitle changes.";
          } }, "Use suggestion") : null,
          el("button", { type: "button", className: "btn ghost small", onclick: async () => {
            try {
              await api(`/lessons/${enc(videoId)}`, { method: "PUT", body: { checkedLines: [line.index] } });
              toCheck = toCheck.filter((l) => l.index !== line.index);
              drawCheckPanel();
            } catch (error) {
              status.textContent = error.message;
            }
          } }, "✓ It's right")))))));
  };
  const note = el("p", { className: "meta" });
  const status = el("span", { className: "status", role: "status" });
  let cues = [];
  let edits = {};
  let rows = [];

  const describe = () => {
    note.textContent = picker.value === source
      ? "This is the language spoken in the video. Saving rebuilds the other subtitle languages from your corrected lines."
      : "Saving changes only this language - fix the original instead if the mistake is in what was heard.";
  };

  const load = async () => {
    status.textContent = "Loading…";
    describe();
    const sub = subs.find((s) => s.lang === picker.value);
    try {
      const text = await (await fetch(sub.url, { cache: "no-store" })).text();
      cues = parseCues(text);
      edits = {};
      rows = cues.map((cue) => {
        const box = el("textarea", { rows: 2, value: cue.text, ariaLabel: `Line ${cue.index + 1}, ${mmss(cue.start)}` });
        const row = el("li", { className: "cue" },
          el("button", { type: "button", className: "btn ghost small", title: "Play this line",
                         onclick: () => { player.video.currentTime = cue.start; player.video.play().catch(() => {}); } },
            `▶ ${mmss(cue.start)}`),
          box);
        box.addEventListener("input", () => {
          edits[cue.index] = box.value;
          row.classList.toggle("edited", box.value.trim() !== cue.text.trim());
        });
        return row;
      });
      list.replaceChildren(...rows);
      drawCheckPanel();
      status.textContent = `${cues.length} lines`;
      filter();
    } catch (error) {
      status.textContent = "Couldn't load these subtitles.";
    }
  };

  const filter = () => {
    const word = search.value.trim().toLowerCase();
    rows.forEach((row, i) => { row.hidden = Boolean(word) && !cues[i].text.toLowerCase().includes(word); });
  };
  search.addEventListener("input", filter);
  let current = picker.value;
  picker.addEventListener("change", async () => {
    if (changedCues(cues, edits).length && !(await confirmDialog({
      title: "Discard your subtitle changes?", message: "You have edits in this language that aren't saved yet.",
      confirmLabel: "Discard changes", danger: true }))) {
      picker.value = current;                      // stay on the language with the unsaved edits
      return;
    }
    current = picker.value;
    load();
  });

  // Highlight the line being spoken, and keep it in view while the video plays
  let shown = -1;
  player.video.addEventListener("timeupdate", () => {
    const now = cueAt(cues, player.video.currentTime);
    if (now === shown) return;
    rows[shown]?.classList.remove("now");
    rows[now]?.classList.add("now");
    shown = now;
    if (now >= 0 && follow.checked && !search.value) scrollWithin(list, rows[now]);
  });

  const save = async () => {
    const changes = changedCues(cues, edits);
    if (!changes.length) return void (status.textContent = "Nothing has changed yet.");
    status.textContent = `Saving ${changes.length} line${changes.length === 1 ? "" : "s"}…`;
    try {
      const result = await api(`/lessons/${enc(videoId)}/subtitles/${enc(picker.value)}`,
        { method: "PUT", body: { version: lesson.subtitleVersion || 0, cues: changes } });
      status.textContent = result.message;
      setTimeout(reload, result.retranslating?.length ? 4000 : 1500);   // reload with the new version's files
    } catch (error) {
      status.textContent = error.message;
    }
  };

  load();
  return el("section", { className: "subtitle-editor" },
    el("h2", {}, "Edit subtitles"),
    el("div", { className: "row-input" }, el("label", {}, "Language ", picker), search,
      el("label", { className: "follow", htmlFor: "follow-video" }, follow, " Follow the video")),
    note,
    checkPanel,
    list,
    el("div", { className: "row-input" }, el("button", { className: "btn", onclick: save }, "Save subtitle changes"), status),
  );
}

// A published lesson: move it back to draft (only while no learner has practised it) to redraft it
function unpublishPanel(lesson, videoId) {
  const status = el("p", { className: "status", role: "status" });
  return el("section", { className: "reprocess" },
    el("h2", {}, "Redraft this lesson"),
    el("p", { className: "meta" }, "It's live, so its questions can't be redrafted while learners might be using them. ",
      "If nobody has practised it yet, move it back to draft: it leaves the catalogue, the redraft tools come back, ",
      "and you publish again when you're happy."),
    el("button", { className: "btn ghost", onclick: async () => {
      if (!(await confirmDialog({ title: "Move back to draft?",
        message: ["Learners won't see this lesson until you publish it again.",
                  "This only works if no learner has practised it yet."], confirmLabel: "Move to draft" }))) return;
      status.textContent = "Moving back to draft…";
      try {
        await api(`/lessons/${enc(videoId)}/unpublish`, { method: "POST", body: {} });
        renderReview(document.getElementById("app"), videoId);
      } catch (error) {
        status.textContent = error.message;
      }
    } }, "↩ Move back to draft"),
    status);
}

// Re-process a draft with ONE button. It redrafts from the current subtitles (fast, keeps subtitle edits) -
// unless the educator picks a different spoken language or ticks "listen again", then it re-transcribes first.
function reprocessPanel(lesson, videoId, app) {
  if (lesson.objectivesStatus === "PUBLISHED") return unpublishPanel(lesson, videoId);   // live: move to draft first
  const tracker = progressTracker(lesson, app, videoId);
  const running = tracker && reprocessSteps(lesson.progress).running;
  const status = el("p", { className: "status", role: "status" });
  const current = lesson.spokenLanguage || "";
  const spoken = el("select", { ariaLabel: "Language spoken in the film" },
    ...spokenLanguageOptions(current).map((o) => el("option", { value: o.value, selected: o.selected }, o.label)));
  const again = el("input", { type: "checkbox" });
  const button = el("button", { className: "btn" });
  const languageName = () => spoken.options[spoken.selectedIndex].text;
  const retranscribe = () => again.checked || spoken.value !== current;
  const explain = el("p", { className: "meta" });
  const update = () => {
    button.textContent = retranscribe() ? `↻ Re-transcribe${spoken.value ? ` in ${languageName()}` : ""} and redraft` : "↻ Redraft lesson";
    explain.textContent = retranscribe()
      ? "Transcribe listens to the film again, every subtitle language is rebuilt, then ClipSensei redrafts. Takes a few minutes. Your subtitle edits are replaced."
      : "ClipSensei redrafts the questions, teacher notes and lesson plan from the current subtitles, including your saved edits. About 2-3 minutes.";
  };
  spoken.onchange = update;
  again.onchange = update;
  update();
  button.onclick = async () => {
    const captions = retranscribe();
    if (!(await confirmDialog(captions
      ? { title: "Re-transcribe this film?", danger: true, confirmLabel: "Re-transcribe",
          message: [`Transcribe listens again (${spoken.value ? languageName() : "detecting the language"}), every subtitle language is rebuilt, then ClipSensei redrafts.`,
                    "Your subtitle edits and every objective on this page will be replaced."] }
      : { title: "Redraft this lesson?", confirmLabel: "Redraft",
          message: ["ClipSensei writes a new draft from the current subtitles - including your saved subtitle edits.",
                    "It replaces every objective on this page, including ones you added or edited."] }))) return;
    button.disabled = true;
    status.textContent = "Starting…";
    try {
      await api(`/lessons/${enc(videoId)}/reprocess`, { method: "POST",
        body: captions ? { mode: "captions", spokenLanguage: spoken.value } : { mode: "draft" } });
      renderReview(app, videoId);                     // redraw: the progress bar appears right here
    } catch (error) {
      status.textContent = error.message;
      button.disabled = false;
    }
  };
  return el("section", { className: "reprocess" },
    el("h2", {}, "Redraft this lesson"),
    el("p", { className: "meta" }, "Use this after fixing subtitles, adding vocabulary or background. ClipSensei's new draft replaces ",
      "every objective on this page - including ones you added or edited. The video and its safety check are kept."),
    lesson.languageWarning ? el("p", { className: "safety unchecked", role: "alert" }, "⚠ ", lesson.languageWarning) : null,
    tracker,
    running ? null : el("div", { className: "stack" },
      el("label", { className: "field" }, el("span", {}, "Language spoken in the film"), spoken),
      el("label", { className: "check" }, again, " Listen to the film again even though the language is the same (e.g. after adding vocabulary)"),
      explain,
      el("div", { className: "row-input" }, button),
      status),
  );
}

// One step list (the same look as the Creator page's tracker)
function stepList(view) {
  const icon = { done: "✓", failed: "!", active: "", todo: "" };
  return el("ol", { className: "steps compact" }, ...view.steps.map((step, i) =>
    el("li", { className: `step ${step.state}` },
      el("span", { className: "dot", ariaHidden: "true" }, icon[step.state] || String(i + 1)),
      el("strong", {}, step.label), el("small", {}, step.detail || ""))));
}

// Live tracker while a redraft / re-transcribe runs: a bar with an estimated %, the steps, and a reload when done.
// It sits in the re-process panel, next to the buttons that started it.
let progressTimer = null;
let tickTimer = null;

function progressBar() {
  const fill = el("div", { className: "progress-fill" });
  const bar = el("div", { className: "progress-bar" }, fill);
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-valuemin", "0");
  bar.setAttribute("aria-valuemax", "100");
  bar.set = (percent) => { fill.style.width = `${percent}%`; bar.setAttribute("aria-valuenow", String(percent)); };
  return bar;
}

function progressTracker(lesson, app, videoId) {
  clearInterval(progressTimer);
  clearInterval(tickTimer);
  if (!reprocessSteps(lesson.progress).steps.length) return null;
  const list = el("div");
  const heading = el("p", { className: "pipeline-now", role: "status" });
  const bar = progressBar();
  const draw = () => {
    const v = reprocessSteps(lesson.progress);
    const what = lesson.progress.reprocessMode === "captions" ? "Re-transcribing, translating, then ClipSensei redrafts"
      : "ClipSensei is redrafting the questions and lesson plan";
    heading.textContent = v.failed ? "Re-processing stopped - see below, then try again."
      : v.stalled ? "This is taking much longer than usual - it may have stalled. You can start it again."
      : `${what} - about ${v.percent}%`;
    bar.set(v.failed || v.stalled ? 100 : v.percent);
    bar.classList.toggle("bad", v.failed || v.stalled);
    list.replaceChildren(stepList(v));
    return v;
  };
  if (draw().running) {
    tickTimer = setInterval(() => {                     // the estimate moves every second between polls
      if (!location.hash.includes(videoId)) return clearInterval(tickTimer);
      if (!draw().running) clearInterval(tickTimer);
    }, 1000);
    progressTimer = setInterval(async () => {
      if (!location.hash.includes(videoId)) return clearInterval(progressTimer);   // the educator moved on
      try {
        const fresh = await api(`/lessons/${enc(videoId)}/objectives`);
        if (!reprocessSteps(fresh.progress).steps.length) {   // finished: show the new draft
          clearInterval(progressTimer);
          clearInterval(tickTimer);
          renderReview(app, videoId);
          return;
        }
        lesson.progress = fresh.progress;
        if (!draw().running) { clearInterval(progressTimer); clearInterval(tickTimer); }
      } catch {
        /* a missed poll is fine - try again in 5 s */
      }
    }, 5000);
  }
  return el("div", { className: "reprocess-progress" }, heading, bar, list,
    el("p", { className: "meta" }, "You can leave this page - the dashboard shows progress too. The page refreshes when it's done."));
}

export async function renderReview(app, videoId) {
  const lesson = await api(`/lessons/${enc(videoId)}/objectives`);
  const reload = () => renderReview(app, videoId);

  // Watch before you approve: the same stream and subtitles the learner will get
  const player = lesson.hlsUrl ? lessonPlayer(lesson) : null;
  const seek = player ? (mmss) => {
    const match = /^(\d{1,3}):(\d{2})$/.exec((mmss || "").trim());
    if (!match) return;
    player.video.currentTime = Number(match[1]) * 60 + Number(match[2]);
    player.video.play().catch(() => {});        // browsers may block autoplay - the position is still set
    player.video.scrollIntoView({ behavior: "smooth", block: "center" });
  } : null;
  const watch = player
    ? el("section", { className: "review-watch" },
        el("div", { className: "player frame" }, player.video),
        el("div", { className: "watch-actions" }, el("label", {}, "Subtitles ", player.picker),
          el("span", { className: "meta" }, "Watch it through, then check each objective below against what is actually taught.")))
    : el("p", { className: "meta" }, "The video is still processing - refresh in a minute to watch it.");

  const list = el("div", { className: "stack" }, ...lesson.objectives.map((o) => objectiveForm(lesson, o, reload, seek)));
  const isDraft = lesson.objectivesStatus === "DRAFT_READY";

  const addButton = el("button", {
    className: "btn ghost",
    disabled: lesson.objectives.length >= MAX_OBJECTIVES,
    onclick: () => { addButton.remove(); list.append(objectiveForm(lesson, {}, reload, seek)); },
  }, lesson.objectives.length >= MAX_OBJECTIVES ? `Maximum ${MAX_OBJECTIVES} objectives` : "+ Add an objective ClipSensei missed");

  const topic = el("input", { placeholder: "Topic row on the home page, e.g. Cloud Career Skills",
                             value: lesson.previousTopic || "" });   // moved back to draft: suggest the course it was in
  const publishStatus = el("p", { className: "status", role: "status" });
  // Reject: the creator is told why (the reason is required) and uploads a fixed video
  const reason = el("textarea", { rows: 3, maxLength: 500, placeholder: "e.g. The audio is too quiet after 02:10 - please re-record that part." });
  const rejectStatus = el("p", { className: "status", role: "status" });
  const rejectPanel = isDraft
    ? el("section", { className: "publish reject" },
        el("h2", {}, "Or send it back"),
        el("p", { className: "meta" }, "The creator gets a notification with your reason and can upload a fixed version."),
        el("label", { className: "field" }, el("span", {}, "Reason for the creator"), reason),
        el("button", {
          className: "btn ghost danger",
          onclick: async () => {
            if (reason.value.trim().length < 5) return void (rejectStatus.textContent = "Tell the creator why (at least 5 characters).");
            rejectStatus.textContent = "Sending back…";
            try {
              await api(`/lessons/${enc(videoId)}/reject`, { method: "POST", body: { reason: reason.value } });
              location.hash = "#/teach";
            } catch (error) {
              rejectStatus.textContent = error.message;
            }
          },
        }, "Reject and notify the creator"),
        rejectStatus,
      )
    : null;

  const flagged = lesson.moderationStatus === "FLAGGED";
  const confirmSafety = el("input", { type: "checkbox", id: "confirm-safety" });
  const publishPanel = isDraft
    ? el("section", { className: "publish" },
        el("h2", {}, "Publish"),
        el("p", { className: "meta" }, "Learners see this lesson only after you publish. Save each objective first."),
        field("Topic", topic),
        flagged
          ? el("label", { className: "confirm-safety", htmlFor: "confirm-safety" }, confirmSafety,
              el("span", {}, "I've watched the flagged moments and this lesson is suitable for learners."))
          : null,
        el("button", {
          className: "btn big",
          onclick: async () => {
            if (flagged && !confirmSafety.checked) {
              publishStatus.textContent = "Tick the box to confirm you've watched the flagged moments.";
              confirmSafety.focus();
              return;
            }
            publishStatus.textContent = "Publishing…";
            try {
              await api(`/lessons/${enc(videoId)}/publish`, { method: "POST", body: { topic: topic.value, confirmSafetyReview: flagged && confirmSafety.checked } });
              location.hash = "#/teach";
            } catch (error) {
              publishStatus.textContent = error.message;
            }
          },
        }, "Publish lesson"),
        publishStatus,
      )
    : null;

  // Lesson title: the uploader's title may not match what the video teaches
  const titleInput = el("input", { value: lesson.title || "", className: "title-input", ariaLabel: "Lesson title" });
  const titleStatus = el("span", { className: "status", role: "status" });
  // Place in the course: blank = in the order lessons were published
  const positionInput = el("input", { type: "number", min: 1, max: 999, className: "short", placeholder: "auto",
                                      value: lesson.position ?? "", ariaLabel: "Lesson number in the course" });
  const saveTitle = async () => {
    titleStatus.textContent = "Saving…";
    const body = { title: titleInput.value };
    if (positionInput.value) body.position = Number(positionInput.value);
    try {
      await api(`/lessons/${enc(videoId)}`, { method: "PUT", body });
      titleStatus.textContent = "Saved.";
    } catch (error) {
      titleStatus.textContent = error.message;
    }
  };
  const suggestion = lesson.suggestedTitle && lesson.suggestedTitle !== lesson.title
    ? el("p", { className: "meta" }, "ClipSensei suggests: ", el("strong", {}, lesson.suggestedTitle), " ",
        el("button", { className: "btn ghost small", onclick: () => { titleInput.value = lesson.suggestedTitle; saveTitle(); } }, "Use this"))
    : null;

  app.replaceChildren(
    el("section", { className: "teach" },
      el("a", { className: "back", href: "#/teach" }, "← Instructor dashboard"),
      el("p", { className: "eyebrow" }, isDraft ? "Review ClipSensei's draft" : "Edit live objectives"),
      el("div", { className: "row-input" }, titleInput,
        el("button", { className: "btn ghost", onclick: saveTitle }, "Save")),
      el("label", { className: "field position-field" },
        el("span", {}, `Lesson number in ${lesson.topicName ? `"${lesson.topicName}"` : "its course"}`),
        positionInput,
        el("small", {}, "Leave blank to keep the order lessons were published in. Lower numbers come first.")),
      titleStatus,
      suggestion,
      lesson.progress && reprocessSteps(lesson.progress).running
        ? el("p", { className: "pipeline-now" }, el("a", { href: "#", onclick: (e) => { e.preventDefault();
            document.querySelector(".reprocess")?.scrollIntoView({ behavior: "smooth" }); } }, "↓ Re-processing - see progress"))
        : null,
      draftWarningPanel(lesson),
      lesson.languageWarning ? el("p", { className: "safety unchecked", role: "alert" }, "⚠ ", lesson.languageWarning) : null,
      safetyPanel(lesson, seek),
      watch,
      subtitleEditor(lesson, videoId, player, reload),
      teacherNotesPanel(lesson, seek, videoId),
      lessonPlanPanel(lesson, videoId),
      sensei(isDraft
        ? "I drafted these from the transcript. Check each key idea is a different idea - that's what makes the marking fair."
        : "These are live. Edits apply to the next attempt; learners' schedules are kept."),
      list,
      addButton,
      reflectionEditor(lesson, videoId),
      reprocessPanel(lesson, videoId, app),
      el("div", { className: "decision" }, publishPanel, rejectPanel),
      el("section", { className: "danger-zone" },
        el("h2", {}, "Remove this lesson"),
        el("p", { className: "meta" }, "For duplicates, wrong uploads or unsuitable content. Learners lose access straight away."),
        deleteControl(videoId, lesson.title, { askReason: true, onDone: () => { location.hash = "#/teach"; } })),
    ),
  );
  if (player) player.start();                   // attach the stream once the <video> is on the page
}

// ---------------------------------------------------------------------------
// Insights
// ---------------------------------------------------------------------------
// ClipSensei's note comes as "- **Bold:** text" lines: render the bold safely, as text nodes
function noteLine(line) {
  const parts = line.replace(/^-\s*/, "").split("**");
  return el("li", {}, ...parts.map((part, i) => (i % 2 ? el("strong", {}, part) : part)));
}

export async function renderInsights(app, videoId) {
  const data = await api(`/insights/lessons/${enc(videoId)}`);
  const noteLines = (data.summary || "").split("\n").map((l) => l.trim()).filter(Boolean);

  app.replaceChildren(
    el("section", { className: "teach" },
      el("a", { className: "back", href: "#/teach" }, "← Instructor dashboard"),
      el("p", { className: "eyebrow" }, `Insights · ${data.topicName || ""}`),
      el("h1", {}, data.title),
      el("div", { className: "note" },
        el("img", { src: "/img/clipsensei.svg", alt: "", className: "score-sensei" }),
        el("div", {},
          el("strong", {}, "ClipSensei's note for you"),
          noteLines.length ? el("ul", {}, ...noteLines.map(noteLine)) : el("p", { className: "meta" }, "No summary available right now - the numbers below are still up to date."),
        ),
      ),
      el("h2", {}, "What's sticking"),
      ...data.objectives.map((o) =>
        el("article", { className: "objective-card" },
          el("div", { className: "objective-head" },
            el("h3", {}, o.objective),
            el("span", { className: "tag" }, `taught at ${o.timestamp}`),
          ),
          el("div", { className: "stats" },
            el("div", {}, el("strong", {}, percent(o.unaidedRecallRate)), el("span", {}, "recalled unaided")),
            el("div", {}, el("strong", {}, String(o.attempts)), el("span", {}, "counted attempts")),
            el("div", {}, el("strong", {}, String(o.hintsUsed)), el("span", {}, "hints used")),
            el("div", {}, el("strong", {}, String(o.dontRemember)), el("span", {}, "\"I don't remember\"")),
          ),
          o.thinEvidence ? el("p", { className: "meta" }, "Fewer than 5 attempts so far - treat these percentages as early signals.") : null,
          el("ul", { className: "miss-list" }, ...o.points.map((p) =>
            el("li", {},
              el("div", { className: "miss-label" }, el("span", {}, p.text), el("strong", {}, `${percent(p.missRate)} missed`)),
              el("div", { className: "bar" }, el("span", { style: `width: ${Math.round((p.missRate || 0) * 100)}%` })),
            ))),
        )),
      el("h2", {}, "Who needs help"),
      data.learners.length
        ? el("table", { className: "learners" },
            el("thead", {}, el("tr", {}, ...["Learner", "Ideas practised", "Overdue", "Still practising", "Longest interval", ""].map((h) => el("th", {}, h)))),
            el("tbody", {}, ...data.learners.map((l) =>
              el("tr", {},
                el("td", {}, l.displayName),
                el("td", {}, String(l.practised)),
                el("td", {}, String(l.overdue)),
                el("td", {}, String(l.needsPractice)),
                el("td", {}, `${l.longestIntervalDays} day${l.longestIntervalDays === 1 ? "" : "s"}`),
                el("td", {}, l.needsHelp ? el("span", { className: "tag warn" }, "needs help") : el("span", { className: "tag" }, "on track")),
              ))),
          )
        : el("p", { className: "meta" }, "No learner has practised this lesson yet."),
    ),
  );
}

// ---------------------------------------------------------------------------
// Custom vocabulary: words Amazon Transcribe should recognise in each language
// ---------------------------------------------------------------------------
const VOCAB_STATE = {
  READY: ["good", "✓ in use"],
  PENDING: ["busy", "being prepared - a few minutes"],
  FAILED: ["bad", "couldn't be used"],
  NONE: ["", "no words yet"],
};

// "toma seca => Tomaseca" lines <-> [{ from, to }]
export function parseCorrections(text) {
  return String(text || "").split("\n").map((line) => line.split(/=>|→/)).filter((parts) => parts.length === 2)
    .map(([wrong, right]) => ({ from: wrong.trim(), to: right.trim() })).filter((fix) => fix.from && fix.to);
}
const formatCorrections = (fixes) => (fixes || []).map((fix) => `${fix.from} => ${fix.to}`).join("\n");

function vocabularyCard(language, reload) {
  const box = el("textarea", { rows: 6, value: (language.terms || []).join("\n"),
                               ariaLabel: `${language.label} words`, placeholder: "One word or phrase per line" });
  const fixes = el("textarea", { rows: 4, value: formatCorrections(language.corrections),
                                 ariaLabel: `${language.label} corrections`, placeholder: "toma seca => Tomaseca" });
  const keepBox = el("textarea", { rows: 3, value: (language.keep || []).join("\n"),
                                   ariaLabel: `${language.label} names never to translate`, placeholder: "Tomaseca\nBuenaventura" });
  const status = el("span", { className: "status", role: "status" });
  const save = async () => {
    status.textContent = "Saving…";
    const terms = box.value.split("\n").map((t) => t.trim()).filter(Boolean);
    const corrections = parseCorrections(fixes.value);
    const keep = keepBox.value.split("\n").map((t) => t.trim()).filter(Boolean);
    const unreadable = fixes.value.split("\n").filter((line) => line.trim() && !/=>|→/.test(line));
    if (unreadable.length) return void (status.textContent = `Write each fix as "wrong => right" (check: ${unreadable[0].trim()})`);
    try {
      const result = await api(`/vocabulary/${enc(language.lang)}`, { method: "PUT", body: { terms, corrections, keep } });
      status.textContent = result.message;
      setTimeout(reload, 1500);
    } catch (error) {
      status.textContent = error.message;
    }
  };
  return el("article", { className: "vocab-card" },
    el("h2", {}, language.label, " ",
      ...language.vocabularies.map((v) => {
        const [tone, text] = VOCAB_STATE[v.state] || ["", v.state.toLowerCase()];
        return el("span", { className: `tag ${tone}`, title: v.reason || "" }, `${v.dialect}: ${text}`);
      })),
    ...language.vocabularies.filter((v) => v.state === "FAILED" && v.reason)
      .map((v) => el("p", { className: "meta" }, `${v.dialect}: ${v.reason}`)),
    el("label", { className: "field" }, el("span", {}, "Words Transcribe should listen for"), box),
    el("label", { className: "field" }, el("span", {}, "Always fix in the subtitles (wrong => right)"), fixes,
      el("small", {}, "Applied after Transcribe, before translating - guaranteed. For words it still mishears.")),
    el("label", { className: "field" }, el("span", {}, "Never translate (names, places)"), keepBox,
      el("small", {}, "Kept exactly as written in every subtitle language - e.g. Tomaseca, not \"Dry Tom\".")),
    el("div", { className: "row-input" }, el("button", { className: "btn ghost", onclick: save }, "Save"), status),
  );
}

// ---------------------------------------------------------------------------
// Lesson-plan examples: plans you like (for OTHER films) - ClipSensei copies their style, never their content
// ---------------------------------------------------------------------------
export async function renderPlanLibrary(app) {
  const library = await api("/plan-library");
  const { examples: max, exampleChars, platformChars } = library.limits;
  const platform = el("textarea", { rows: 2, maxLength: platformChars, value: library.platformActivities,
    placeholder: "e.g. Every film has 360° spaces learners can explore before or after watching." });
  const cards = Array.from({ length: max }, (_, i) => {
    const example = library.examples[i] || {};
    const title = el("input", { value: example.title || "", maxLength: 120, ariaLabel: `Example ${i + 1} title`,
                                placeholder: i === 0 ? "e.g. Lyfta Time: María, the partera" : "Optional" });
    const text = el("textarea", { rows: 10, maxLength: exampleChars, value: example.text || "", ariaLabel: `Example ${i + 1} plan`,
                                  placeholder: "Paste the whole plan: steps, timings, questions, teacher notes, glossary…" });
    const card = el("section", { className: "plan-example" }, el("h3", {}, `Example ${i + 1}`), title, text);
    card.read = () => ({ title: title.value.trim(), text: text.value.trim() });
    return card;
  });
  const status = el("span", { className: "status", role: "status" });
  const save = async () => {
    status.textContent = "Saving…";
    try {
      const saved = await api("/plan-library", { method: "PUT",
        body: { platformActivities: platform.value, examples: cards.map((c) => c.read()) } });
      status.textContent = saved.message;
    } catch (error) {
      status.textContent = error.message;
    }
  };
  app.replaceChildren(
    el("section", { className: "teach" },
      el("a", { className: "back", href: "#/teach" }, "← Instructor dashboard"),
      el("p", { className: "eyebrow" }, "Instructor"),
      el("h1", {}, "Lesson plan examples"),
      sensei("Show me up to three plans you like, and I'll write every new lesson plan in the same style - how it's worded, how long each part is, how short the close is. I never copy their content: everything in a plan comes from its own film. An example with the same title as a lesson is skipped for that lesson."),
      el("label", { className: "field" }, el("span", {}, "What your platform offers (built into every plan where it fits)"), platform),
      ...cards,
      el("div", { className: "row-input" }, el("button", { className: "btn", onclick: save }, "Save examples"), status),
      el("p", { className: "meta" }, "New plans use these. To apply them to a draft, redraft it."),
    ),
  );
}

// ---------------------------------------------------------------------------
// Printable lesson plan (step 7c): everything a teacher needs on paper - or "Save as PDF" in the print dialog
// ---------------------------------------------------------------------------
export async function renderPlanPrint(app, videoId) {
  const lesson = await api(`/lessons/${enc(videoId)}/objectives`);
  const plan = lesson.lessonPlan;
  const notes = lesson.teacherNotes || {};
  const film = lesson.durationMs ? `${Math.round(lesson.durationMs / 60000)}-minute film` : "film";
  app.replaceChildren(el("article", { className: "plan-print" },
    el("div", { className: "no-print row-input" },
      el("button", { className: "btn", onclick: () => window.print() }, "🖨 Print or save as PDF"),
      el("a", { className: "btn ghost", href: `#/teach/review/${enc(videoId)}` }, "← Back to the lesson")),
    el("p", { className: "eyebrow" }, "StreamDojo lesson plan"),
    el("h1", {}, lesson.title || "Lesson"),
    el("p", { className: "meta" }, [plan ? `${plan.totalMinutes} minutes` : null, film, notes.suggestedAge].filter(Boolean).join(" · ")),
    plan?.overview ? el("p", { className: "lead" }, plan.overview) : null,
    lesson.objectives.length ? el("section", {}, el("h2", {}, "Learning objectives"),
      el("ul", {}, ...lesson.objectives.map((o) => el("li", {}, o.objective)))) : null,
    notes.context ? el("section", {}, el("h2", {}, "Background for the teacher"), el("p", {}, notes.context)) : null,
    plan ? el("section", {}, el("h2", {}, "The lesson"),
      el("ol", { className: "plan-print-steps" }, ...plan.steps.map((s) => el("li", {},
        el("h3", {}, s.title, el("span", { className: "minutes" }, `${s.minutes} min`)),
        s.activity ? el("p", {}, s.activity) : null,
        s.questions.length ? el("ul", {}, ...s.questions.map((q) => el("li", {}, q))) : null))))
      : el("p", {}, "This lesson has no lesson plan yet - redraft it, or write one on the review page."),
    plan?.glossary?.length ? el("section", {}, el("h2", {}, "Glossary"),
      el("dl", { className: "plan-print-glossary" }, ...plan.glossary.flatMap((g) => [el("dt", {}, g.term), el("dd", {}, g.meaning)]))) : null,
    plan?.adaptations?.length ? el("section", {}, el("h2", {}, "Tips for different classes"),
      el("ul", {}, ...plan.adaptations.map((a) => el("li", {}, a)))) : null,
    notes.sensitiveMoments?.length ? el("section", {}, el("h2", {}, "Sensitive moments to know about"),
      el("ul", {}, ...notes.sensitiveMoments.map((m) => el("li", {}, el("strong", {}, `${m.timestamp} ${m.topic}: `), m.note)))) : null,
    lesson.reflectionQuestions?.length ? el("section", {}, el("h2", {}, "Reflection questions (learners see these)"),
      el("ul", {}, ...lesson.reflectionQuestions.map((q) => el("li", {}, q)))) : null,
    el("p", { className: "meta plan-print-foot" }, "Drafted by ClipSensei and reviewed by an educator · StreamDojo")));
}

export async function renderVocabulary(app) {
  const { languages } = await api("/vocabulary");
  const reload = () => renderVocabulary(app);
  app.replaceChildren(
    el("section", { className: "teach" },
      el("a", { className: "back", href: "#/teach" }, "← Instructor dashboard"),
      el("p", { className: "eyebrow" }, "Instructor"),
      el("h1", {}, "Vocabulary"),
      sensei("Add names, places and specialist words my transcriber might mishear - like partería, Tomaseca or Buenaventura. They help every new upload in that language."),
      el("p", { className: "meta" }, "One word or phrase per line. Letters only - spell numbers out (\"twenty twenty\", not 2020). ",
        "Changes take a few minutes and apply to new uploads; use them on older lessons by processing them again."),
      el("div", { className: "vocab-grid" }, ...languages.map((language) => vocabularyCard(language, reload))),
    ),
  );
}
