// =============================================================================
// Live Dojo listens along (the instructor's screen).
//
//   1. The instructor shares their Google Meet tab WITH its audio (Chrome or Edge on a computer).
//      Meet doesn't play your own voice back to you, so your microphone is mixed in too.
//   2. The audio goes straight from this tab to Amazon Transcribe over a signed WebSocket - never through
//      our servers, and it isn't recorded. Finished lines are sent to the session every 10 seconds.
//   3. Every 5 minutes (or on "Suggest now") ClipSensei suggests questions from what was just said,
//      including questions learners asked aloud. They appear in the instructor's suggestions list.
// =============================================================================
import { el } from "./dom.js";
import { api } from "./api.js";
import { audioEvent, decodeMessage, readTranscript } from "./event-stream.js";

const enc = encodeURIComponent;
// English for now (the accent helps Transcribe); more languages can be added later
export const LANGUAGES = [["en-GB", "English (UK)"], ["en-US", "English (US)"], ["en-AU", "English (Australia)"]];
const FLUSH_MS = 10_000;
const SUGGEST_MS = 5 * 60_000;
const MAX_RETRIES = 5;

let active = null;                                   // one listener per page: leaving the page stops it
export function stopListening() {
  if (active) active.stop();
}

class Listener {
  constructor(code, { language, withMic, onStatus, onCaption }) {
    Object.assign(this, { code, language, withMic, onStatus, onCaption });
    this.finals = [];
    this.words = 0;
    this.running = false;
    this.failures = 0;
  }

  async start() {
    if (!navigator.mediaDevices?.getDisplayMedia || !window.AudioWorkletNode) {
      throw new Error("Listening along needs Chrome or Edge on a computer.");
    }
    // The tab picker: choose the Meet tab and tick "Also share tab audio"
    this.display = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true, preferCurrentTab: false,
      selfBrowserSurface: "exclude", systemAudio: "include", surfaceSwitching: "include" });
    if (!this.display.getAudioTracks().length) {
      this.display.getTracks().forEach((t) => t.stop());
      throw new Error("No sound was shared. Choose the Meet TAB (not a window) and switch on \"Also share tab audio\".");
    }
    this.display.getTracks().forEach((t) => t.addEventListener("ended", () => this.stop()));   // "Stop sharing"
    if (this.withMic) {
      try {
        this.mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      } catch {
        this.mic = null;                                // carry on with the call's audio only
        this.onStatus("Listening to the call only - the microphone wasn't allowed.");
      }
    }
    this.context = new AudioContext({ sampleRate: 16000 });   // the browser resamples the call's audio for us
    await this.context.audioWorklet.addModule(new URL("./pcm-worklet.js", import.meta.url));
    this.node = new AudioWorkletNode(this.context, "pcm-worklet", { channelCount: 1, channelCountMode: "explicit" });
    this.context.createMediaStreamSource(new MediaStream(this.display.getAudioTracks())).connect(this.node);
    if (this.mic) this.context.createMediaStreamSource(this.mic).connect(this.node);
    this.node.connect(this.context.destination);       // it outputs silence: connected only so the browser runs it
    this.node.port.onmessage = (e) => { if (this.socket?.readyState === 1) this.socket.send(audioEvent(e.data)); };
    this.running = true;
    this.startedAt = Date.now();
    active = this;
    window.addEventListener("beforeunload", this.warn);
    await this.connect();
    this.flushTimer = setInterval(() => this.flush(), FLUSH_MS);
  }

  warn = (event) => { event.preventDefault(); event.returnValue = ""; };   // "Leave site? Listening will stop"

  async connect() {
    if (!this.running) return;
    let address;
    try {
      address = await api(`/live/${enc(this.code)}/listen/url`, { method: "POST", body: { language: this.language } });
    } catch (error) {
      return this.retry(error.message);
    }
    const socket = new WebSocket(address.url);
    socket.binaryType = "arraybuffer";
    this.socket = socket;
    socket.onopen = () => this.onStatus("listening");
    socket.onmessage = (e) => {
      let heard;
      try { heard = readTranscript(decodeMessage(e.data)); } catch { return; }
      if (heard.error) { this.onStatus(`Transcribe: ${heard.error}`); return; }
      this.failures = 0;
      for (const line of heard.finals) {
        this.finals.push(line);
        this.words += line.split(/\s+/).length;
      }
      if (heard.finals.length) this.onStatus("listening");   // the word count moves as lines finish
      this.onCaption(heard.partial ?? heard.finals.at(-1) ?? null);
    };
    socket.onclose = () => { if (this.socket === socket && this.running) this.retry("Reconnecting…"); };
  }

  // A dropped connection, or Transcribe's 4-hour limit: a fresh signed address, a few times
  retry(reason) {
    this.failures += 1;
    if (this.failures > MAX_RETRIES) {
      this.onStatus(`Stopped listening: ${reason}`);
      this.stop();
      return;
    }
    this.onStatus(reason);
    setTimeout(() => this.connect(), 1000 * this.failures);
  }

  async flush() {
    if (!this.finals.length) return;
    const lines = this.finals.splice(0, 60);
    try {
      await api(`/live/${enc(this.code)}/listen/transcript`, { method: "POST", body: { lines } });
    } catch {
      this.finals.unshift(...lines);                     // try again in 10 seconds
    }
  }

  stop() {
    const wasRunning = this.running;                   // also called when starting failed half way: release everything
    this.running = false;
    clearInterval(this.flushTimer);
    window.removeEventListener("beforeunload", this.warn);
    const socket = this.socket;
    try { if (socket?.readyState === 1) socket.send(audioEvent()); } catch { /* closing anyway */ }
    setTimeout(() => socket?.close(), 1500);            // let Transcribe send the last words back first
    this.display?.getTracks().forEach((t) => t.stop());
    this.mic?.getTracks().forEach((t) => t.stop());
    this.context?.close().catch(() => {});
    setTimeout(() => this.flush(), 1600);
    if (active === this) active = null;
    if (wasRunning) this.onStatus("stopped");
  }
}

// The "Listen along" card. onSuggested: re-poll the session so new suggestions appear.
export function listenCard(code, { onSuggested }) {
  const language = el("select", { ariaLabel: "Language spoken in class" },
    ...LANGUAGES.map(([value, label]) => el("option", { value }, label)));
  const withMic = el("input", { type: "checkbox", checked: true });
  const auto = el("input", { type: "checkbox", checked: true });
  const status = el("p", { className: "status", role: "status" });
  const caption = el("p", { className: "live-caption", ariaLive: "off" });
  const startBtn = el("button", { className: "btn" }, "🎧 Start listening");
  const stopBtn = el("button", { className: "btn ghost", hidden: true }, "■ Stop listening");
  const suggestBtn = el("button", { className: "btn ghost" }, "✨ Suggest now");
  let listener = null;
  let autoTimer = null;
  let clockTimer = null;

  const running = (on) => {
    startBtn.hidden = on;
    stopBtn.hidden = !on;
    language.disabled = on;
    withMic.disabled = on;
  };
  const show = (text) => {
    if (text === "listening") {
      const minutes = Math.floor((Date.now() - listener.startedAt) / 60000);
      status.textContent = `● Listening · ${minutes} min · ${listener.words.toLocaleString()} words heard`;
      status.classList.add("on");
    } else if (text === "stopped") {
      status.textContent = listener && listener.words ? `Stopped · ${listener.words.toLocaleString()} words heard` : "Stopped.";
      status.classList.remove("on");
      caption.textContent = "";
      running(false);
      clearInterval(autoTimer);
      clearInterval(clockTimer);
    } else {
      status.textContent = text;
    }
  };
  const suggest = async (quiet) => {
    suggestBtn.disabled = true;
    if (!quiet) status.textContent = "ClipSensei is reading what was said…";
    try {
      if (listener) await listener.flush();
      const made = await api(`/live/${enc(code)}/listen/suggest`, { method: "POST", body: {} });
      if (!quiet || made.count) status.textContent = made.message;
      onSuggested();
    } catch (error) {
      if (!quiet) status.textContent = error.message;
    } finally {
      suggestBtn.disabled = false;
    }
  };
  startBtn.onclick = async () => {
    listener = new Listener(code, { language: language.value, withMic: withMic.checked, onStatus: show,
                                    onCaption: (text) => { if (text) caption.textContent = text; } });
    status.textContent = "Choose your Meet tab and switch on \"Also share tab audio\"…";
    try {
      await listener.start();
      running(true);
      clockTimer = setInterval(() => { if (status.classList.contains("on")) show("listening"); }, 15_000);
      if (auto.checked) autoTimer = setInterval(() => suggest(true), SUGGEST_MS);
    } catch (error) {
      listener.stop();
      status.textContent = error.name === "NotAllowedError" ? "Sharing was cancelled." : error.message;
      running(false);
    }
  };
  stopBtn.onclick = () => listener?.stop();
  suggestBtn.onclick = () => suggest(false);
  auto.onchange = () => {
    clearInterval(autoTimer);
    if (auto.checked && listener?.running) autoTimer = setInterval(() => suggest(true), SUGGEST_MS);
  };

  return el("section", { className: "live-card live-listen" },
    el("h2", {}, "🎧 Listen along"),
    el("p", { className: "meta" }, "Share your Google Meet (or Zoom / Teams) tab with its audio. ClipSensei suggests questions from what's said - ",
      "including questions learners ask out loud. Nothing is recorded; the words are kept with this session for 3 days."),
    el("div", { className: "row-input" }, language, startBtn, stopBtn, suggestBtn),
    el("div", { className: "row-input" },
      el("label", { className: "check" }, withMic, " Include my microphone (Meet doesn't play your own voice back to you)"),
      el("label", { className: "check" }, auto, " Suggest questions every 5 minutes")),
    status, caption);
}

// Suggestions from listening + questions learners typed, with one-tap actions
const KIND = { topic: "Key topic", asked: "Asked in class" };
export function suggestionsCard(view, act, asking) {
  const live = view.suggestions.filter((s) => s.status === "NEW" || s.status === "SAVED");
  const typed = view.typedQuestions.filter((q) => q.status !== "SKIPPED");
  if (!live.length && !typed.length) return null;
  const tag = (text, extra = "") => el("span", { className: `tag ${extra}` }, text);
  return el("section", { className: "live-card live-suggestions" },
    el("h2", {}, "💡 Suggested questions"),
    live.length ? el("ul", { className: "live-suggest-list" }, ...live.map((s) => el("li", { className: s.status.toLowerCase() },
      el("div", { className: "live-answer-head" }, tag(KIND[s.kind] || "Key topic", s.kind === "asked" ? "student" : ""),
        s.answeredInClass ? null : tag("answer not from the class - check it", "warn"),
        s.status === "SAVED" ? tag("saved for the quiz", "ok") : null),
      el("p", { className: "live-suggest-q" }, s.question),
      el("details", {}, el("summary", {}, "Key ideas and model answer"),
        el("ul", {}, ...s.essentialPoints.map((p) => el("li", {}, p.text || p))), el("p", { className: "meta" }, s.modelAnswer)),
      el("div", { className: "row-input" },
        el("button", { className: "btn small", disabled: asking, title: asking ? "Close the current question first" : "",
                       onclick: () => act(s.id, "ask") }, "▶ Ask now"),
        s.status === "SAVED" ? el("button", { className: "btn ghost small", onclick: () => act(s.id, "restore") }, "Unsave")
          : el("button", { className: "btn ghost small", onclick: () => act(s.id, "save") }, "Save for quiz"),
        el("button", { className: "btn ghost small", onclick: () => act(s.id, "skip") }, "Skip"))))) : null,
    typed.length ? el("h3", {}, "Typed by learners") : null,
    typed.length ? el("ul", { className: "live-suggest-list" }, ...typed.map((q) => el("li", { className: q.status.toLowerCase() },
      el("div", { className: "live-answer-head" }, el("strong", {}, q.name), q.status === "SAVED" ? tag("saved for the quiz", "ok") : null),
      el("p", { className: "live-suggest-q" }, q.text),
      el("div", { className: "row-input" },
        q.status === "SAVED" ? el("button", { className: "btn ghost small", onclick: () => act(q.id, "restore") }, "Unsave")
          : el("button", { className: "btn ghost small", onclick: () => act(q.id, "save") }, "Save for quiz"),
        el("button", { className: "btn ghost small", onclick: () => act(q.id, "skip") }, "Skip"))))) : null,
    el("p", { className: "meta" }, "Learners' questions - asked aloud or typed - go into the class quiz unless you skip them."));
}
