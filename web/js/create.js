// =============================================================================
// Upload page (#/create) - instructors only (the API enforces this). Step 11: part of the Instructor section.
//
// Uploading a video takes two requests:
//   1. POST /videos            -> our API creates the lesson and returns a signed upload form
//   2. POST <S3 url> (form)    -> the browser sends the file STRAIGHT to S3 with that form
// The video never passes through Lambda or API Gateway, and S3 itself enforces the 2 GB limit
// and the file type written into the signed form. EventBridge then starts the pipeline.
// =============================================================================
import { isInstructor } from "./auth.js";
import { el, promptDialog, sensei } from "./dom.js";
import { api } from "./api.js";
import { deleteControl } from "./remove.js";
import { checkVideo, firstVideo, formatBytes, titleFromFilename, videoType } from "./upload-file.js";
import { LANGUAGES as ALL_LANGUAGES, guessLanguage, isLanguageCode, languageName, spokenLanguageOptions } from "./languages.js";
let pollTimer = null;

// ---------------------------------------------------------------------------
// Progress tracker: exactly where a video is in the pipeline, and for how long.
// The pipeline records `stage` plus the time each stage started; MediaConvert reports a live percentage
// every 10 seconds. Each step is "done", "active", "waiting" (on a person), "todo", "skip" or "failed".
// ---------------------------------------------------------------------------
const LANGUAGES = [["en", "EN"], ["fr", "FR"], ["es", "ES"], ["it", "IT"], ["el", "EL"]];
const STALL_MINUTES = 60;                  // nothing in the pipeline should take this long
const PHASES = { PROBING: "Reading the video", TRANSCODING: "Transcoding", UPLOADING: "Saving the files" };

// 45 -> "45s", 125 -> "2m 05s", 3720 -> "1h 02m"
export function duration(seconds) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(s / 3600)}h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}m`;
}
const between = (from, to) => (from && to ? duration((Date.parse(to) - Date.parse(from)) / 1000) : "");
function since(from) {                     // a live "2m 05s" counter, refreshed every second below
  if (!from) return "";
  const node = el("span", { className: "since" }, duration((Date.now() - Date.parse(from)) / 1000));
  node.setAttribute("data-since", from);
  return node;
}
const took = (from, to) => (from && to ? ` · took ${between(from, to)}` : "");

function languageChips(v) {
  const have = new Set(v.subtitleLanguages || []);
  return el("span", { className: "langs" }, ...LANGUAGES.map(([code, label]) =>
    el("span", { className: `lang ${have.has(code) ? "have" : ""}`, title: have.has(code) ? `${label} ready` : `${label} in progress` },
      have.has(code) ? `${label} ✓` : label)));
}

export function steps(v) {
  const uploaded = v.processingStatus !== "UPLOADING";
  const transcoded = v.processingStatus === "READY";
  const captionsDone = ["READY", "PARTIAL"].includes(v.captionStatus);
  const questionsDone = ["DRAFT_READY", "PUBLISHED", "REJECTED"].includes(v.objectivesStatus);
  const checked = Boolean(v.moderationStatus);
  const safetyRunning = captionsDone && !checked && !questionsDone && v.objectivesStatus !== "FAILED" && v.stage === "SAFETY_CHECK";
  const translating = v.stage === "TRANSLATING" || (v.subtitleLanguages || []).length > 1;

  // 1. Upload
  const upload = { label: "Upload", state: uploaded ? "done" : "active", detail: uploaded ? "Received" : ["Waiting for the file ", since(v.createdAt)] };

  // 2. HD video (MediaConvert) - live percentage
  const percent = v.transcodePercent;
  const video = v.processingStatus === "FAILED" ? { label: "HD video", state: "failed", detail: "Transcoding failed" }
    : transcoded ? { label: "HD video", state: "done", detail: `360p · 720p · 1080p${took(v.processingStartedAt, v.processedAt)}` }
    : uploaded ? { label: "HD video", state: "active", percent,
                   detail: [percent != null ? `${PHASES[v.transcodePhase] || "Transcoding"} · ${percent}% · ` : "Starting MediaConvert · ", since(v.processingStartedAt)] }
    : { label: "HD video", state: "todo", detail: "" };

  // 3. Subtitles (Transcribe, then Translate x4 in parallel)
  const subtitles = v.captionStatus === "FAILED" ? { label: "Subtitles", state: "failed", detail: "Transcription failed" }
    : captionsDone ? { label: "Subtitles", state: "done", detail: [languageChips(v), v.safetyCheckAt ? ` took ${between(v.processedAt, v.safetyCheckAt)}` : ""] }
    : transcoded ? { label: "Subtitles", state: "active",
                     detail: translating ? [languageChips(v), " Translating · ", since(v.translatingAt || v.processedAt)]
                                         : ["Transcribing (language detected automatically) · ", since(v.processedAt)] }
    : { label: "Subtitles", state: "todo", detail: "" };

  // 4. Safety check (Rekognition) - started at upload, collected here
  const result = { CLEAN: "Passed", FLAGGED: "Flagged - an educator will review it", UNCHECKED: "Couldn't run - an educator will watch it" };
  const safety = checked ? { label: "Safety check", state: v.moderationStatus === "CLEAN" ? "done" : "waiting",
                             detail: `${result[v.moderationStatus] || v.moderationStatus}${took(v.safetyCheckAt, v.draftingAt)}` }
    : safetyRunning ? { label: "Safety check", state: "active", detail: ["Rekognition is checking · ", since(v.safetyCheckAt)] }
    : questionsDone || v.captionStatus === "FAILED" ? { label: "Safety check", state: "skip", detail: "Not run for this upload" }
    : { label: "Safety check", state: "todo", detail: "" };

  // 5. Questions (ClipSensei on Bedrock)
  const questions = v.objectivesStatus === "FAILED" ? { label: "Questions", state: "failed", detail: "ClipSensei couldn't draft questions" }
    : questionsDone ? { label: "Questions", state: "done", detail: `${v.objectiveCount} drafted by ClipSensei${took(v.draftingAt, v.draftReadyAt)}` }
    : captionsDone && !safetyRunning ? { label: "Questions", state: "active", detail: ["ClipSensei is drafting · ", since(v.draftingAt || v.safetyCheckAt)] }
    : { label: "Questions", state: "todo", detail: "" };

  // 6. A person decides
  const decision = v.objectivesStatus === "REJECTED"
    ? { label: "Not approved", state: "failed", detail: v.rejectionReason || "Sent back by an educator" }
    : { label: "Published", state: v.objectivesStatus === "PUBLISHED" ? "done" : questionsDone ? "waiting" : "todo",
        detail: v.objectivesStatus === "PUBLISHED" ? "Live for learners" : questionsDone ? "Waiting for an educator" : "" };

  const list = [upload, video, subtitles, safety, questions, decision];
  // Anything still "active" an hour after upload has stalled - say so instead of spinning forever
  const minutes = (Date.now() - Date.parse(v.createdAt)) / 60000;
  const current = list.find((step) => step.state === "active");
  if (current && minutes > STALL_MINUTES) {
    current.state = "failed";
    current.detail = "Stalled - try uploading again";
  }
  return list;
}

const isBusy = (v) => steps(v).some((step) => step.state === "active");

// One line above the steps: what's happening right now, and the total so far (or the total it took)
function summary(v) {
  const current = steps(v).find((step) => step.state === "active");
  if (current && v.processingStartedAt) {
    return el("p", { className: "pipeline-now", role: "status" }, el("strong", {}, `Now: ${current.label}`), " · processing for ", since(v.processingStartedAt));
  }
  if (v.draftReadyAt && v.processingStartedAt) {
    return el("p", { className: "pipeline-now done" }, `Processed in ${between(v.processingStartedAt, v.draftReadyAt)}`);
  }
  return null;
}

function progressBar(percent) {
  const bar = el("span", { className: "bar" }, el("span", { style: `width:${percent}%` }));
  bar.setAttribute("role", "progressbar");
  for (const [name, value] of [["aria-valuenow", percent], ["aria-valuemin", 0], ["aria-valuemax", 100], ["aria-label", "Transcoding progress"]]) {
    bar.setAttribute(name, String(value));
  }
  return bar;
}

function tracker(v) {
  const icon = { done: "✓", failed: "!", waiting: "…", active: "", todo: "", skip: "–" };
  return el("ol", { className: "steps", ariaLabel: `Progress for ${v.title}` },
    ...steps(v).map((step, i) =>
      el("li", { className: `step ${step.state}` },
        el("span", { className: "dot", ariaHidden: "true" }, step.state === "active" ? "" : icon[step.state] || String(i + 1)),
        el("strong", {}, step.label),
        el("small", {}, ...[].concat(step.detail)),
        step.state === "active" && step.percent != null ? progressBar(step.percent) : null,
      )));
}

// Live timers: every second, refresh each "since" counter on the page (no extra API calls)
setInterval(() => {
  for (const node of document.querySelectorAll(".since[data-since]")) {
    node.textContent = duration((Date.now() - Date.parse(node.dataset.since)) / 1000);
  }
}, 1000);

// S3 upload with a progress bar. XMLHttpRequest (not fetch) because only XHR reports upload progress.
function uploadToS3(upload, file, onProgress) {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    for (const [name, value] of Object.entries(upload.fields)) form.append(name, value);
    form.append("file", file);                          // S3 requires the file to be the LAST field
    const xhr = new XMLHttpRequest();
    xhr.open("POST", upload.url);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    xhr.onload = () => (xhr.status === 204 || xhr.status === 201 ? resolve() : reject(new Error(`Upload failed (${xhr.status})`)));
    xhr.onerror = () => reject(new Error("Upload failed - check your connection and try again."));
    xhr.send(form);
  });
}

async function renderUploads(list, isEducator) {
  const { videos } = await api("/videos");
  list.replaceChildren(...(videos.length ? videos.map((v) =>
    el("article", { className: "upload-item" },
      el("div", { className: "upload-head" },
        el("div", {},
          el("h3", {}, v.title),
          el("p", { className: "meta" }, `Uploaded ${new Date(v.createdAt).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })}`),
        ),
        isEducator && v.objectivesStatus === "DRAFT_READY"
          ? el("a", { className: "btn", href: `#/teach/review/${encodeURIComponent(v.videoId)}` }, "Review & publish")
          : null,
      ),
      summary(v),
      tracker(v),
      deleteControl(v.videoId, v.title, {
        onDone: () => renderUploads(list, isEducator).catch(() => {}),
        disabledReason: isBusy(v) ? "You can delete it once processing has finished" : "",
      }),
    )) : [el("p", { className: "meta" }, "No uploads yet.")]));
  // Keep checking every 5 seconds while anything is still moving through the pipeline
  clearTimeout(pollTimer);
  if (videos.some(isBusy) && location.hash.startsWith("#/create")) {
    pollTimer = setTimeout(() => renderUploads(list, isEducator).catch(() => {}), 5000);
  }
}

// ---------------------------------------------------------------------------
// Drop zone: a big target to drag a video onto, or click / press Enter to browse.
// Returns { node, getFile, reset, progress(fraction, loaded, total) }.
// ---------------------------------------------------------------------------
function dropZone({ onFile }) {
  const input = el("input", { type: "file", accept: "video/mp4,video/quicktime,.mp4,.m4v,.mov", className: "visually-hidden", tabIndex: -1 });
  const heading = el("strong", { className: "drop-title" }, "Drag your video here");
  const detail = el("span", { className: "drop-detail" }, "or click to choose a file · MP4 or MOV · up to 2 GB");
  const bar = el("div", { className: "bar drop-bar", hidden: true }, el("span", { style: "width: 0%" }));   // a block, so it has a height
  const zone = el("div", { className: "drop-zone", tabIndex: 0, role: "button",
                           ariaLabel: "Choose a video to upload, or drag one here" },
    el("span", { className: "drop-icon", ariaHidden: "true" }, "🎬"), heading, detail, bar);
  let chosen = null;

  const choose = (file) => {
    if (!file) return;
    chosen = file;
    const problem = checkVideo(file);
    zone.classList.toggle("has-file", !problem);
    zone.classList.toggle("bad-file", Boolean(problem));
    heading.textContent = problem ? "That file can't be uploaded" : file.name;
    detail.textContent = problem || `${formatBytes(file.size)} · ${videoType(file) === "video/quicktime" ? "MOV" : "MP4"} · click to choose a different file`;
    onFile(file, problem);
  };

  zone.addEventListener("click", () => { if (!zone.classList.contains("busy")) input.click(); });
  zone.addEventListener("keydown", (e) => {
    if ((e.key === "Enter" || e.key === " ") && !zone.classList.contains("busy")) { e.preventDefault(); input.click(); }
  });
  input.addEventListener("change", () => choose(input.files[0]));
  // Drag events: highlight while a file is over the zone. dragleave fires for child elements too,
  // so a counter tracks whether the pointer has really left.
  let depth = 0;
  zone.addEventListener("dragenter", (e) => { e.preventDefault(); depth += 1; zone.classList.add("dragging"); });
  zone.addEventListener("dragover", (e) => { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; });
  zone.addEventListener("dragleave", () => { depth = Math.max(0, depth - 1); if (!depth) zone.classList.remove("dragging"); });
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    depth = 0;
    zone.classList.remove("dragging");
    if (!zone.classList.contains("busy")) choose(firstVideo(e.dataTransfer.files));
  });

  return {
    node: el("div", {}, zone, input),
    getFile: () => chosen,
    progress(fraction, loaded, total) {          // null = finished: hide the bar
      zone.classList.toggle("busy", fraction !== null);
      bar.hidden = fraction === null;
      if (fraction === null) return;
      bar.firstChild.style.width = `${Math.round(fraction * 100)}%`;
      detail.textContent = `Uploading… ${Math.round(fraction * 100)}% · ${formatBytes(loaded)} of ${formatBytes(total)}`;
    },
    reset() {
      chosen = null;
      input.value = "";
      zone.classList.remove("has-file", "bad-file", "busy");
      heading.textContent = "Drag your video here";
      detail.textContent = "or click to choose a file · MP4 or MOV · up to 2 GB";
      bar.hidden = true;
      bar.firstChild.style.width = "0%";
    },
  };
}

// ---------------------------------------------------------------------------
// Subtitles the creator already has (.vtt): with them, StreamDojo skips Transcribe - nothing is misheard.
// Each file gets a language; one is the language spoken in the film (ClipSensei reads that one).
// ---------------------------------------------------------------------------
function subtitlePicker() {
  const files = [];                                   // [{ file, text, lang, row }]
  const list = el("ul", { className: "sub-files" });
  const input = el("input", { type: "file", accept: ".vtt,text/vtt", multiple: true, className: "visually-hidden", tabIndex: -1 });
  const status = el("small", { className: "status" });
  const radioName = "spoken-language";

  const languageSelect = (value) => {
    const select = el("select", { ariaLabel: "Subtitle language" },
      el("option", { value: "" }, "Choose language…"),
      ...ALL_LANGUAGES.map(([code, name]) => el("option", { value: code, selected: code === value }, `${name} (${code})`)),
      el("option", { value: "other" }, "Other – type a code"));
    if (value && !ALL_LANGUAGES.some(([code]) => code === value)) {
      select.append(el("option", { value, selected: true }, `${languageName(value)} (${value})`));
    }
    return select;
  };

  const add = async (picked) => {
    for (const file of picked) {
      if (!/\.vtt$/i.test(file.name)) { status.textContent = `"${file.name}" isn't a .vtt file.`; continue; }
      const text = await file.text();
      if (!text.replace(/^\uFEFF/, "").startsWith("WEBVTT")) { status.textContent = `"${file.name}" isn't a WebVTT file.`; continue; }
      const entry = { file, text, lang: guessLanguage(file.name) };
      const select = languageSelect(entry.lang);
      const spoken = el("input", { type: "radio", name: radioName, checked: files.length === 0 });
      select.addEventListener("change", async () => {
        if (select.value === "other") {
          const code = await promptDialog({
            title: "Which language?", message: "Type its ISO 639 code - e.g. am (Amharic), qu (Quechua), sgn (sign language).",
            placeholder: "e.g. qu", confirmLabel: "Use this language",
            validate: (value) => (isLanguageCode(value) ? "" : "That doesn't look like a language code - 2 or 3 letters, e.g. qu.") });
          if (code) select.append(el("option", { value: code, selected: true }, `${languageName(code)} (${code})`));
          else select.value = entry.lang || "";
        }
        entry.lang = select.value;
      });
      entry.spoken = spoken;
      entry.row = el("li", {}, el("span", { className: "sub-name" }, `${file.name} · ${formatBytes(file.size)}`), select,
        el("label", {}, spoken, " spoken in the film"),
        el("button", { type: "button", className: "btn ghost small", title: "Remove",
                       onclick: () => { files.splice(files.indexOf(entry), 1); entry.row.remove(); } }, "✕"));
      files.push(entry);
      list.append(entry.row);
      status.textContent = "";
    }
  };
  input.addEventListener("change", () => { add([...input.files]); input.value = ""; });

  return {
    node: el("section", { className: "sub-picker" },
      el("strong", {}, "Subtitles you already have (optional)"),
      el("small", {}, "Add .vtt files and StreamDojo uses them instead of transcribing - nothing gets misheard. ",
        "Mark the one in the language spoken in the film; missing languages are translated from it."),
      list,
      el("button", { type: "button", className: "btn ghost small", onclick: () => input.click() }, "+ Add .vtt files"),
      input, status),
    // [{ lang, text, main }] for the API, or an error message
    read() {
      if (!files.length) return { subtitles: [] };
      const missing = files.find((f) => !isLanguageCode(f.lang));
      if (missing) return { error: `Choose a language for "${missing.file.name}".` };
      const langs = files.map((f) => f.lang);
      if (new Set(langs).size !== langs.length) return { error: "Two subtitle files have the same language." };
      return { subtitles: files.map((f) => ({ lang: f.lang, text: f.text, main: f.spoken.checked })) };
    },
    reset() { files.splice(0); list.replaceChildren(); status.textContent = ""; },
  };
}

export async function renderCreate(app, user) {
  const isEducator = isInstructor(user);       // step 11: every instructor reviews too
  const title = el("input", { placeholder: "e.g. Why a capstone project gets you hired", maxLength: 120 });
  const about = el("textarea", { rows: 4, maxLength: 1500,
    placeholder: "Who is in it, where it's set, and why it matters - e.g. María is an Afro-Colombian partera (traditional midwife) in Buenaventura, on Colombia's Pacific coast. Colombia has declared las parteras a national heritage practice." });
  const status = el("p", { className: "status", role: "status" });
  const list = el("div", { className: "teach-list" }, el("p", { className: "meta" }, "Loading your uploads…"));
  let titleWasSuggested = false;
  const zone = dropZone({
    onFile: (video, problem) => {
      status.textContent = problem || "";
      // Suggest a title from the file name, but never overwrite one the creator typed
      if (!problem && (!title.value.trim() || titleWasSuggested)) {
        title.value = titleFromFilename(video.name);
        titleWasSuggested = true;
      }
    },
  });
  title.addEventListener("input", () => { titleWasSuggested = false; });
  const picker = subtitlePicker();
  const spoken = el("select", { ariaLabel: "Language spoken in the film" },
    ...spokenLanguageOptions().map((o) => el("option", { value: o.value, selected: o.selected }, o.label)));

  const button = el("button", {
    className: "btn big",
    onclick: async () => {
      const video = zone.getFile();
      const problem = checkVideo(video);
      if (problem) return void (status.textContent = problem);
      if (title.value.trim().length < 3) return void (status.textContent = "Give the lesson a title (at least 3 characters).");
      const subs = picker.read();
      if (subs.error) return void (status.textContent = subs.error);
      button.disabled = true;
      try {
        status.textContent = "Preparing upload…";
        const created = await api("/videos", {
          method: "POST",
          body: { title: title.value.trim(), contentType: videoType(video), fileSizeBytes: video.size, about: about.value.trim(),
                  subtitles: subs.subtitles, spokenLanguage: spoken.value },
        });
        await uploadToS3(created.upload, video, (fraction) => {
          zone.progress(fraction, fraction * video.size, video.size);
          status.textContent = "";
        });
        status.textContent = "Uploaded. Transcoding, subtitles and ClipSensei's questions take about 5 minutes - this list updates by itself.";
        title.value = "";
        about.value = "";
        picker.reset();
        spoken.value = "";
        titleWasSuggested = false;
        zone.reset();
        await renderUploads(list, isEducator);
      } catch (error) {
        zone.progress(null);
        status.textContent = error.message;
      } finally {
        button.disabled = false;
      }
    },
  }, "Upload lesson");

  app.replaceChildren(
    el("section", { className: "teach" },
      el("div", { className: "teach-head" },
        el("div", {},
          el("a", { className: "back", href: "#/teach" }, "← Instructor dashboard"),
          el("p", { className: "eyebrow" }, "Instructor"),
          el("h1", {}, "Upload a lesson"),
        ),
        sensei("Drop in a video. I'll stream it in HD, add subtitles in 5 languages and draft the practice questions."),
      ),
      el("section", { className: "upload" },
        zone.node,
        picker.node,
        el("label", { className: "field" }, el("span", {}, "Language spoken in the film"), spoken,
          el("small", {}, "Choose it if you know it - especially when people switch between languages, which confuses ",
            "automatic detection. Not listed (e.g. Quechua, sign language)? Upload subtitles above instead.")),
        el("label", { className: "field" }, el("span", {}, "Lesson title"), title),
        el("label", { className: "field" }, el("span", {}, "About this film (optional)"), about,
          el("small", {}, "Background for the teacher notes. ClipSensei uses only what you write here and what is said in the video - it never guesses.")),
        el("div", { className: "practice-actions" }, button),
        status,
      ),
      el("h2", {}, "Your uploads"),
      list,
    ),
  );
  await renderUploads(list, isEducator);
}
