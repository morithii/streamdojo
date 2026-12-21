// =============================================================================
// Live Dojo (step 12): questions during a live class.
//
//   #/live                  join with a code (everyone) · start a session (instructors)
//   #/live/<CODE>           a learner's screen: wait, answer the question, see your own feedback
//   #/live/host/<CODE>      the instructor's screen: listen along, draft questions, ask, see results, build the quiz
//   #/live/quiz/<id>        a class quiz, practised after the class (marked by ClipSensei)
//
// Screens poll the API every 2.5 s (no WebSockets: plenty fast for a class of 10-20).
// Live answers never touch dojo points, belts or reviews. Learners only ever see their own marks.
// =============================================================================
import { confirmDialog, el, sensei } from "./dom.js";
import { api } from "./api.js";
import { currentUser, isInstructor } from "./auth.js";
import { starRow } from "./dojo.js";
import { POLL_MS, clock, clockOffset, secondsLeft, tidyCode } from "./live-time.js";
import { listenCard, stopListening, suggestionsCard } from "./live-listen.js";

const enc = encodeURIComponent;
const VERDICTS = { covered: ["✓", "Recalled"], partial: ["◐", "Partly there"], missing: ["✗", "Not yet"], uncertain: ["?", "Unclear"] };
let pollTimer = null;
let tickTimer = null;

function stopTimers() {
  clearInterval(pollTimer);
  clearInterval(tickTimer);
  stopListening();                                  // leaving the instructor's page stops listening too
}

// Recent sessions this instructor started, so a closed tab isn't a lost session (this browser only)
function rememberSession(code, title) {
  try {
    const list = JSON.parse(localStorage.getItem("liveSessions") || "[]").filter((s) => s.code !== code);
    localStorage.setItem("liveSessions", JSON.stringify([{ code, title, at: Date.now() }, ...list].slice(0, 5)));
  } catch { /* storage may be blocked: fine */ }
}
function recentSessions() {
  try {
    return JSON.parse(localStorage.getItem("liveSessions") || "[]").filter((s) => Date.now() - s.at < 3 * 86400_000);
  } catch {
    return [];
  }
}

export async function renderLive(app, first, second) {
  stopTimers();
  if (first === "host" && second) return renderHost(app, tidyCode(second));
  if (first === "quiz" && second) return renderQuiz(app, String(second).replace(/[^a-z0-9]/gi, ""));
  if (first) return renderPlay(app, tidyCode(first));
  return renderJoin(app);
}

// ---------------------------------------------------------------------------
// Join (everyone) and start (instructors)
// ---------------------------------------------------------------------------
function renderJoin(app) {
  const user = currentUser();
  const code = el("input", { className: "live-code-input", maxLength: 8, placeholder: "ABC123", ariaLabel: "Join code",
                             autocapitalize: "characters", autocomplete: "off", spellcheck: false });
  const status = el("p", { className: "status", role: "status" });
  const join = (event) => {
    event.preventDefault();
    const value = tidyCode(code.value);
    if (value.length !== 6) { status.textContent = "A join code has 6 letters and numbers."; return; }
    location.hash = `#/live/${value}`;
  };
  const joinCard = el("section", { className: "live-card live-entry-card" },
    el("h2", {}, "Join a live session"),
    el("p", { className: "meta" }, "Type the 6-character code your instructor shows on screen or in the chat."),
    el("form", { className: "live-entry-form", onsubmit: join }, code, el("button", { className: "btn" }, "Join")),
    status);

  const hostCard = isInstructor(user) ? (() => {
    const title = el("input", { maxLength: 120, placeholder: "e.g. Week 3 - CloudFront and S3", ariaLabel: "Session title" });
    const hostStatus = el("p", { className: "status", role: "status" });
    const start = async (event) => {
      event.preventDefault();
      hostStatus.textContent = "Starting…";
      try {
        const made = await api("/live", { method: "POST", body: { title: title.value } });
        rememberSession(made.code, made.title);
        location.hash = `#/live/host/${made.code}`;
      } catch (error) {
        hostStatus.textContent = error.message;
      }
    };
    const recent = recentSessions();
    return el("section", { className: "live-card live-entry-card" },
      el("h2", {}, "Run a Live Dojo"),
      el("p", { className: "meta" }, "Ask questions during your live class. Paste your notes and ClipSensei drafts them; learners answer on their own devices."),
      el("form", { className: "live-entry-form", onsubmit: start }, title, el("button", { className: "btn" }, "Start a session")),
      hostStatus,
      recent.length ? el("div", { className: "live-recent" }, el("span", { className: "meta" }, "Your recent sessions"),
        ...recent.map((s) => el("a", { className: "tag", href: `#/live/host/${s.code}` }, `${s.title} · ${s.code}`))) : null);
  })() : null;

  const quizzes = el("section", { className: "live-card live-quizzes", hidden: true },
    el("h2", {}, "📝 Class quizzes"),
    el("p", { className: "meta" }, "Questions from your live classes, to practise afterwards so you remember them."));
  api("/quizzes").then(({ quizzes: list }) => {
    if (!list.length) return;
    quizzes.append(el("ul", { className: "live-quiz-list" }, ...list.slice(0, 10).map((q) => el("li", {},
      el("a", { href: `#/live/quiz/${q.quizId}` }, q.title),
      el("small", { className: "meta" }, `${q.questionCount} questions · ${q.hostName || "your instructor"}`)))));
    quizzes.hidden = false;
  }).catch(() => {});

  app.replaceChildren(el("section", { className: "live" },
    el("header", { className: "live-head" },
      el("p", { className: "eyebrow" }, "Live Dojo"),
      el("h1", {}, "Questions during a live class"),
      sensei(hostCard
        ? "Join a session with the code on screen - or start your own and I'll draft the questions from your notes."
        : "Your instructor shows a join code on screen. Type it here and I'll bring you the questions as they're asked.")),
    el("div", { className: `live-entry${hostCard ? "" : " single"}` }, joinCard, hostCard),
    quizzes));
  code.focus();
}

// ---------------------------------------------------------------------------
// Marked answer (shared by the learner's own result)
// ---------------------------------------------------------------------------
function markedAnswer(mine) {
  if (mine.status === "PENDING") {
    return el("div", { className: "live-result" }, sensei("Got it - I'm marking your answer…"), el("div", { className: "live-wait" }));
  }
  if (mine.status === "UNMARKED") {
    return el("div", { className: "live-result" },
      sensei("Your answer is saved. I couldn't mark it this time - your instructor can go through it with you."),
      el("details", { open: true }, el("summary", {}, "Your answer"), el("p", {}, mine.answer)));
  }
  return el("div", { className: "live-result" },
    starRow(mine.stars),
    el("p", { className: "live-points" }, mine.points ? `+${mine.points} live points` : "No live points this time - read the model answer."),
    mine.feedback ? sensei(mine.feedback) : null,
    el("ul", { className: "points" }, ...mine.pointResults.map((p) => {
      const [icon, label] = VERDICTS[p.verdict] || VERDICTS.uncertain;
      return el("li", { className: `point ${p.verdict}` }, el("span", { className: "icon", ariaHidden: "true" }, icon),
        el("div", {}, el("p", { className: "point-text" }, p.point), el("p", { className: "verdict" }, label),
          p.evidence ? el("blockquote", {}, p.evidence) : null));
    })),
    mine.modelAnswer ? el("details", { className: "live-model" }, el("summary", {}, "Model answer"), el("p", {}, mine.modelAnswer))
      : mine.modelAnswerLater ? el("p", { className: "meta" }, "The model answer appears when your instructor closes the question.") : null,
    el("details", {}, el("summary", {}, "Your answer"), el("p", {}, mine.answer)));
}

function leaderboard(rows, highlight) {
  if (!rows || !rows.length) return null;
  return el("section", { className: "live-card" }, el("h2", {}, "🏆 Live leaderboard"),
    el("ol", { className: "live-board" }, ...rows.slice(0, 20).map((r) =>
      el("li", { className: r.name === highlight ? "me" : "" }, el("span", {}, r.name), el("strong", {}, String(r.score))))));
}

// ---------------------------------------------------------------------------
// The learner's screen
// ---------------------------------------------------------------------------
async function renderPlay(app, code) {
  try {
    await api(`/live/${enc(code)}/join`, { method: "POST", body: {} });
  } catch (error) {
    app.replaceChildren(el("section", { className: "live" }, el("h1", {}, "Live Dojo"),
      el("p", { className: "error" }, error.message), el("a", { className: "btn ghost", href: "#/live" }, "Try another code")));
    return;
  }
  const me = currentUser()?.name;
  const root = el("section", { className: "live" });
  app.replaceChildren(root);
  const boxes = {};                                 // one answer box per round: polling never wipes what you typed
  const draftKey = (round) => `liveDraft:${code}:${round}`;
  const loadDraft = (round) => { try { return localStorage.getItem(draftKey(round)) || ""; } catch { return ""; } };
  const saveDraft = (round, text) => { try { text ? localStorage.setItem(draftKey(round), text) : localStorage.removeItem(draftKey(round)); } catch { /* storage blocked: fine */ } };
  const timer = el("span", { className: "live-timer", ariaLive: "off" });
  // Typing a question: the fallback for anyone who'd rather not ask on the call. Only the instructor sees it.
  const askText = el("textarea", { rows: 2, maxLength: 300, ariaLabel: "Your question",
                                   placeholder: "e.g. What's the difference between OAC and OAI?" });
  const askStatus = el("p", { className: "status", role: "status" });
  const askBox = el("details", { className: "live-card live-ask" },
    el("summary", {}, "✋ Ask your instructor a question"),
    el("p", { className: "meta" }, "Rather not ask out loud? Type it here - only your instructor sees it, and it may end up in the class quiz."),
    askText,
    el("div", { className: "row-input" }, el("button", { className: "btn ghost small", onclick: async () => {
      askStatus.textContent = "Sending…";
      try {
        const sent = await api(`/live/${enc(code)}/ask`, { method: "POST", body: { text: askText.value } });
        askText.value = "";
        askStatus.textContent = sent.message;
      } catch (error) {
        askStatus.textContent = error.message;
      }
    } }, "Send question")),
    askStatus);
  let view = null;
  let offset = 0;
  let lastKey = "";
  let sending = false;

  const box = (index, round) => {
    if (!boxes[round]) {
      const text = el("textarea", { rows: 6, maxLength: 2000, ariaLabel: "Your answer", value: loadDraft(round),
                                    placeholder: "Answer in your own words - a few sentences.",
                                    oninput: () => saveDraft(round, text.value) });   // a refresh or lost signal keeps it
      const send = el("button", { className: "btn big" }, "Send answer");
      const status = el("p", { className: "status", role: "status" });
      send.onclick = async () => {
        if (!text.value.trim()) { status.textContent = "Write an answer first."; return; }
        sending = true;
        send.disabled = true;
        text.disabled = true;
        status.textContent = "ClipSensei is marking…";
        try {
          await api(`/live/${enc(code)}/answer`, { method: "POST", body: { index, answer: text.value } });
          saveDraft(round, "");
          lastKey = "";                            // show the result straight away
          await poll();
        } catch (error) {
          status.textContent = error.message;
          send.disabled = false;
          text.disabled = false;
        } finally {
          sending = false;
        }
      };
      boxes[round] = { text, send, status };
    }
    return boxes[round];
  };

  const draw = () => {
    const parts = [el("p", { className: "eyebrow" }, `Live Dojo · ${view.code}`), el("h1", {}, view.title),
                   el("p", { className: "meta" }, `with ${view.hostName || "your instructor"} · ★ ${view.myScore} live points`)];
    if (view.status === "ENDED") {
      parts.push(sensei(view.quizId ? "That's the end of the session. Your class quiz is ready - practise it to make it stick!"
        : "That's the end of the session - thank you for taking part! Your instructor may publish a class quiz to practise."));
      if (view.quizId) parts.push(el("a", { className: "btn big", href: `#/live/quiz/${view.quizId}` }, "📝 Take the class quiz"));
    } else if (!view.question) {
      parts.push(sensei(`You're in! Waiting for ${view.hostName || "your instructor"} to ask a question…`), el("div", { className: "live-wait" }));
    } else if (view.mine) {
      parts.push(el("section", { className: "live-card" }, el("p", { className: "eyebrow" }, `Question ${view.question.index}`),
        el("h2", {}, view.question.text), markedAnswer(view.mine)),
        el("p", { className: "meta" }, "Waiting for the next question…"));
    } else if (view.status === "QUESTION") {
      const b = box(view.question.index, view.round);
      parts.push(el("section", { className: "live-card" },
        el("div", { className: "live-qhead" }, el("p", { className: "eyebrow" }, `Question ${view.question.index}`), timer),
        el("h2", {}, view.question.text), b.text, el("div", { className: "row-input" }, b.send), b.status));
    } else {
      parts.push(el("section", { className: "live-card" }, el("p", { className: "eyebrow" }, `Question ${view.question.index}`),
        el("h2", {}, view.question.text), el("p", {}, "This question has closed. Waiting for the next one…")));
    }
    if (view.status !== "ENDED") parts.push(askBox);
    parts.push(leaderboard(view.leaderboard, me));
    root.replaceChildren(...parts.filter(Boolean));
  };

  const tick = () => {
    if (!view || view.status !== "QUESTION" || view.mine) return;
    const left = secondsLeft(view.endsAt, offset);
    timer.textContent = left ? `⏱ ${clock(left)}` : "Time's up";
    timer.classList.toggle("low", left <= 10);
    const b = boxes[view.round];
    if (b && !left && !sending) { b.send.disabled = true; b.text.disabled = true; b.status.textContent = "Time's up for this question."; }
  };

  let polling = false;
  async function poll() {
    if (!location.hash.toUpperCase().startsWith(`#/LIVE/${code}`)) return stopTimers();   // left the page
    if (polling || (document.hidden && view && view.status !== "QUESTION")) return;      // never overlap; rest when hidden
    polling = true;
    try {
      view = await api(`/live/${enc(code)}`);
    } catch {
      return;                                       // a missed poll is fine
    } finally {
      polling = false;
    }
    offset = clockOffset(view.serverNow);
    // While you're typing, others scoring doesn't redraw the page (it would take your cursor away)
    const typing = view.status === "QUESTION" && !view.mine;
    const key = [view.status, view.round, view.mine ? view.mine.status + view.mine.modelAnswer.length : 0, view.myScore, view.quizId,
                 typing ? "" : JSON.stringify(view.leaderboard || [])].join("|");
    if (key !== lastKey && !sending) {
      lastKey = key;
      draw();
    }
    tick();
    if (view.status === "ENDED" && view.quizId) stopTimers();   // after the end, keep an ear out for the class quiz
  }
  await poll();
  pollTimer = setInterval(poll, POLL_MS);
  tickTimer = setInterval(tick, 1000);
}

// ---------------------------------------------------------------------------
// The instructor's screen
// ---------------------------------------------------------------------------
const lines = (text) => text.split("\n").map((l) => l.trim()).filter(Boolean);

function questionCard(q = {}, list, quiz = false) {
  const text = el("textarea", { rows: 2, maxLength: 500, value: q.question || "", ariaLabel: "Question",
                                placeholder: "e.g. Why does CloudFront make a website faster for users far away?" });
  const seconds = el("select", { ariaLabel: "Time to answer" },
    ...[60, 90, 120].map((s) => el("option", { value: s, selected: (q.seconds || 90) === s }, `${s} seconds`)));
  const ideas = el("textarea", { rows: 3, ariaLabel: "Key ideas",
    value: (q.essentialPoints || []).map((p) => p.text || p).join("\n"), placeholder: "Key ideas a good answer contains, one per line (1-4)" });
  const model = el("textarea", { rows: 2, maxLength: 1500, value: q.modelAnswer || "", ariaLabel: "Model answer",
                                 placeholder: "Model answer - learners see it after answering" });
  const card = el("li", { className: "live-qcard" },
    quiz && (q.source === "student" || q.checkWithInstructor) ? el("div", { className: "live-answer-head" },
      q.source === "student" ? el("span", { className: "tag student" }, "a learner's question") : null,
      q.checkWithInstructor ? el("span", { className: "tag warn" }, "not answered in class - check the model answer") : null) : null,
    el("div", { className: "row-input" }, text, quiz ? null : seconds,
      el("button", { type: "button", className: "btn ghost small", title: "Remove", onclick: () => card.remove() }, "✕")),
    ideas, model);
  card.read = () => ({ question: text.value.trim(), seconds: quiz ? 90 : Number(seconds.value), essentialPoints: lines(ideas.value),
                       modelAnswer: model.value.trim(), ...(quiz ? { source: q.source || "topic" } : {}) });
  return card;
}

async function renderHost(app, code) {
  let view;
  try {
    view = await api(`/live/${enc(code)}`);
  } catch (error) {
    app.replaceChildren(el("section", { className: "live" }, el("p", { className: "error" }, error.message),
      el("a", { className: "btn ghost", href: "#/live" }, "Back")));
    return;
  }
  if (!view.isHost) { location.hash = `#/live/${code}`; return; }
  rememberSession(code, view.title);
  const joinUrl = `${location.origin}${location.pathname}#/live`;
  let offset = clockOffset(view.serverNow);
  let showAnswers = false;

  // --- question editor (drawn once, and again after drafting or saving - never by polling)
  const notes = el("textarea", { rows: 6, maxLength: 40000, ariaLabel: "Session notes",
    placeholder: "Paste your notes, slides text or a transcript of this session - ClipSensei drafts questions from it." });
  const count = el("select", { ariaLabel: "How many questions" }, ...[3, 5, 6, 8, 10].map((n) =>
    el("option", { value: n, selected: n === 6 }, `${n} questions`)));
  const cards = el("ol", { className: "live-qlist" });
  const editStatus = el("p", { className: "status", role: "status" });
  const fill = (questions) => cards.replaceChildren(...questions.map((q) => questionCard(q, cards)));
  fill(view.questions);
  const draft = async () => {
    if (cards.children.length && !(await confirmDialog({ title: "Replace these questions?", confirmLabel: "Draft new ones",
      message: ["ClipSensei's new questions replace the ones below."] }))) return;
    editStatus.textContent = "ClipSensei is reading your notes…";
    try {
      const made = await api(`/live/${enc(code)}/draft`, { method: "POST", body: { notes: notes.value, count: Number(count.value) } });
      fill(made.questions);
      editStatus.textContent = made.message;
      await poll();
    } catch (error) {
      editStatus.textContent = error.message;
    }
  };
  const save = async () => {
    editStatus.textContent = "Saving…";
    try {
      const saved = await api(`/live/${enc(code)}/questions`, { method: "PUT",
        body: { questions: [...cards.children].map((c) => c.read()) } });
      fill(saved.questions);
      editStatus.textContent = saved.message;
      await poll();
    } catch (error) {
      editStatus.textContent = error.message;
    }
  };
  const editor = el("details", { className: "live-card", open: !view.questions.length },
    el("summary", {}, el("strong", {}, "Questions"), " - draft, edit and save before asking"),
    el("label", { className: "field" }, el("span", {}, "Session notes or transcript"), notes),
    el("div", { className: "row-input" }, count, el("button", { className: "btn ghost", onclick: draft }, "✨ Draft with ClipSensei")),
    cards,
    el("div", { className: "row-input" },
      el("button", { type: "button", className: "btn ghost small", onclick: () => cards.append(questionCard({}, cards)) }, "+ Add a question"),
      el("button", { className: "btn", onclick: save }, "Save questions")),
    editStatus);

  // --- listening along (drawn once: it holds the audio connection)
  const listening = listenCard(code, { onSuggested: () => { lastKey = ""; poll(); } });

  // --- the class quiz: ClipSensei builds it from the whole class, the instructor edits and publishes
  const quizTitle = el("input", { maxLength: 120, ariaLabel: "Quiz title", placeholder: "Quiz title",
                                  value: view.quizDraft?.title || "" });
  const quizCount = el("select", { ariaLabel: "How many quiz questions" }, ...[5, 8, 10].map((n) =>
    el("option", { value: n, selected: n === 8 }, `${n} questions`)));
  const quizCards = el("ol", { className: "live-qlist" });
  const quizStatus = el("p", { className: "status", role: "status" });
  const quizBody = el("div");
  const fillQuiz = (questions) => quizCards.replaceChildren(...questions.map((q) => questionCard(q, quizCards, true)));
  if (view.quizDraft) fillQuiz(view.quizDraft.questions);
  const buildQuiz = async () => {
    if (quizCards.children.length && !(await confirmDialog({ title: "Build the quiz again?", confirmLabel: "Build again",
      message: ["ClipSensei's new quiz replaces the questions below."] }))) return;
    quizStatus.textContent = "ClipSensei is going through the whole class… (up to 30 seconds)";
    try {
      const made = await api(`/live/${enc(code)}/quiz/curate`, { method: "POST", body: { count: Number(quizCount.value) } });
      quizTitle.value = made.title;
      fillQuiz(made.questions);
      quizStatus.textContent = made.message;
    } catch (error) {
      quizStatus.textContent = error.message;
    }
  };
  const publishQuiz = async () => {
    quizStatus.textContent = "Publishing…";
    try {
      const done = await api(`/live/${enc(code)}/quiz`, { method: "PUT",
        body: { title: quizTitle.value, questions: [...quizCards.children].map((c) => c.read()) } });
      drawQuiz(done.quizId, done.message);
    } catch (error) {
      quizStatus.textContent = error.message;
    }
  };
  function drawQuiz(quizId, message) {
    quizBody.replaceChildren(...(quizId ? [
      sensei(message || "The class quiz is published. Learners find it under Live Dojo → Class quizzes."),
      el("a", { className: "btn", href: `#/live/quiz/${quizId}` }, "Open the quiz and see how the class does")] : [
      el("p", { className: "meta" }, "When the class is over (or any time), ClipSensei builds a quiz from the whole class: ",
        "the questions you saved, learners' questions and the key topics. Check it, then publish - learners practise it afterwards."),
      el("div", { className: "row-input" }, quizCount, el("button", { className: "btn ghost", onclick: buildQuiz }, "✨ Build the class quiz")),
      el("label", { className: "field" }, el("span", {}, "Title"), quizTitle),
      quizCards,
      el("div", { className: "row-input" },
        el("button", { type: "button", className: "btn ghost small", onclick: () => quizCards.append(questionCard({}, quizCards, true)) }, "+ Add a question"),
        el("button", { className: "btn", onclick: publishQuiz }, "Publish the quiz")),
      quizStatus]));
  }
  drawQuiz(view.quizId);
  const quizCard = el("section", { className: "live-card live-quizbuilder" }, el("h2", {}, "📝 Class quiz"), quizBody);

  // --- the live panel (redrawn on every poll)
  const timer = el("span", { className: "live-timer big" });
  const panel = el("div");
  const control = async (body) => {
    try {
      await api(`/live/${enc(code)}/control`, { method: "POST", body });
      await poll();
    } catch (error) {
      panel.prepend(el("p", { className: "error" }, error.message));
    }
  };
  // One learner's answer, with each key idea's verdict as a one-click correction (the score follows)
  const VERDICT_LABEL = { covered: "✓ got it", partial: "◐ partly", missing: "✗ missed", uncertain: "? unclear" };
  const answerRow = (a) => el("li", { className: `live-answer ${a.status.toLowerCase()}` },
    el("div", { className: "live-answer-head" }, el("strong", {}, a.name),
      a.status === "MARKED" ? el("span", {}, "★".repeat(a.stars) + "☆".repeat(3 - a.stars)) : el("span", { className: "tag" }, a.status === "PENDING" ? "marking…" : "not marked"),
      a.overridden ? el("span", { className: "tag" }, "corrected") : a.needsReview ? el("span", { className: "tag warn" }, "needs a look") : null),
    el("p", {}, a.answer),
    a.status === "PENDING" ? null : el("div", { className: "live-verdicts" }, ...(a.pointResults.length ? a.pointResults
      : (view.questions.find((x) => x.index === view.current)?.essentialPoints || []).map((p) => ({ pointId: p.pointId, point: p.text, verdict: "missing" })))
      .map((r) => el("label", { className: "live-verdict" }, el("span", {}, r.point),
        el("select", { ariaLabel: `Verdict for ${r.point}`, onchange: (e) => control({ action: "override", learner: a.learner,
                                                                                         pointId: r.pointId, verdict: e.target.value }) },
          ...["covered", "partial", "missing"].map((v) => el("option", { value: v, selected: r.verdict === v }, VERDICT_LABEL[v])),
          r.verdict === "uncertain" ? el("option", { value: "", selected: true, disabled: true }, VERDICT_LABEL.uncertain) : null)))));

  const draw = () => {
    const q = view.questions.find((x) => x.index === view.current);
    const asking = view.status === "QUESTION";
    const parts = [];
    parts.push(el("div", { className: "live-join-banner" },
      el("div", {}, el("p", { className: "meta" }, "Join at"), el("strong", {}, joinUrl)),
      el("div", {}, el("p", { className: "meta" }, "Code"), el("span", { className: "live-code" }, code)),
      el("div", {}, el("p", { className: "meta" }, "Joined"), el("strong", {}, String(view.players.length)))));
    if (view.players.length) parts.push(el("p", { className: "live-players" }, ...view.players.map((n) => el("span", { className: "tag" }, n))));
    if (view.status === "ENDED") {
      parts.push(sensei("Session ended. Learners now see the final leaderboard."));
    } else if (q) {
      const section = el("section", { className: "live-card live-now" },
        el("div", { className: "live-qhead" }, el("p", { className: "eyebrow" }, `Question ${q.index} of ${view.questions.length}`),
          asking ? timer : el("span", { className: "tag" }, "closed")),
        el("h2", {}, q.question),
        el("p", { className: "live-answered" }, `${view.answered} of ${view.players.length} answered`,
          view.marking ? el("span", { className: "tag busy" }, `${view.marking} marking…`) : null,
          view.unmarked ? el("span", { className: "tag warn" }, `${view.unmarked} not marked`) : null,
          view.needsReview ? el("span", { className: "tag warn" }, `${view.needsReview} need a look`) : null),
        asking ? el("div", { className: "row-input" },
          el("button", { className: "btn", onclick: () => control({ action: "close" }) }, "■ Close question"),
          el("button", { className: "btn ghost small", onclick: () => control({ action: "extend", seconds: 30 }) }, "+30 s"),
          el("button", { className: "btn ghost small", onclick: () => control({ action: "extend", seconds: 60 }) }, "+60 s"))
          : q.index < view.questions.length
            ? el("button", { className: "btn big", onclick: () => control({ action: "start", index: q.index + 1 }) }, `Next question ▶`)
            : null);
      if (view.marked) {
        section.append(el("h3", {}, `How many got each key idea (of ${view.marked} marked)`),
          el("ul", { className: "live-bars" }, ...view.pointCounts.map((p) => {
            const share = Math.round(((p.covered + p.partial / 2) / view.marked) * 100);
            return el("li", {}, el("span", {}, p.text),
              el("div", { className: "progress-bar" }, Object.assign(el("div", { className: "progress-fill" }), { style: `width:${share}%` })),
              el("small", {}, `${p.covered} got it · ${p.partial} partly`));
          })),
          el("label", { className: "check" }, el("input", { type: "checkbox", checked: showAnswers,
            onchange: (e) => { showAnswers = e.target.checked; draw(); } }), " Show answers (keep off when this screen is projected)"),
          showAnswers ? el("ul", { className: "live-answers" }, ...view.answers.map(answerRow)) : null);
      }
      parts.push(section);
    } else {
      parts.push(sensei(view.questions.length
        ? "Learners are joining. Ask the first question when you're ready."
        : "Paste your session notes below and I'll draft the questions - or write your own."));
    }
    if (view.status !== "ENDED") {
      parts.push(suggestionsCard(view, async (id, action) => {
        try {
          await api(`/live/${enc(code)}/listen/suggestion`, { method: "POST", body: { id, action } });
          await poll();
        } catch (error) {
          panel.prepend(el("p", { className: "error" }, error.message));
        }
      }, asking));
    }
    if (view.status !== "ENDED" && view.questions.length) {
      parts.push(el("section", { className: "live-card" }, el("h3", {}, "Ask a question"),
        el("ol", { className: "live-asklist" }, ...view.questions.map((x) =>
          el("li", { className: x.index === view.current ? "current" : "" },
            el("span", {}, x.question), el("small", { className: "meta" }, x.answered ? `${x.answered} answered` : `${x.seconds}s`),
            el("button", { className: "btn ghost small", disabled: asking, onclick: () => control({ action: "start", index: x.index }) },
              x.answered ? "Ask again" : "▶ Ask"))))));
    }
    parts.push(el("div", { className: "row-input" },
      el("label", { className: "check" }, el("input", { type: "checkbox", checked: view.share,
        onchange: (e) => control({ action: "share", share: e.target.checked }) }), " Share the leaderboard with learners"),
      el("label", { className: "check" }, el("input", { type: "checkbox", checked: view.speedBonus,
        onchange: (e) => control({ action: "speed", on: e.target.checked }) }), " Speed bonus (rewards quick answers)"),
      view.status !== "ENDED" ? el("button", { className: "btn ghost", onclick: async () => {
        if (await confirmDialog({ title: "End this session?", confirmLabel: "End session", danger: true,
          message: ["Learners can't answer any more. They see the final leaderboard."] })) control({ action: "end" });
      } }, "End session") : null));
    parts.push(leaderboard(view.leaderboard));
    panel.replaceChildren(...parts.filter(Boolean));
    tick();
  };
  const tick = () => {
    if (view.status !== "QUESTION") return;
    const left = secondsLeft(view.endsAt, offset);
    timer.textContent = left ? `⏱ ${clock(left)}` : "Time's up";
    timer.classList.toggle("low", left <= 10);
  };
  let lastKey = "";
  let polling = false;
  async function poll() {
    if (!location.hash.toUpperCase().startsWith(`#/LIVE/HOST/${code}`)) return stopTimers();
    if (polling) return;                              // never two polls at once on a slow connection
    polling = true;
    try {
      view = await api(`/live/${enc(code)}`);
    } catch {
      return;
    } finally {
      polling = false;
    }
    offset = clockOffset(view.serverNow);
    const key = JSON.stringify([view.status, view.round, view.endsAt, view.players, view.share, view.speedBonus, view.leaderboard,
                                view.answers.map((a) => [a.learner, a.status, a.stars, a.overridden]),
                                view.questions.map((q) => [q.index, q.answered, q.question]),
                                view.suggestions.map((s) => [s.id, s.status]), view.typedQuestions.map((q) => [q.id, q.status])]);
    if (key !== lastKey) { lastKey = key; draw(); }
    // Questions added while listening ("Ask now") must reach the editor, or saving it would drop them
    const editorKey = JSON.stringify(view.questions.map((q) => q.question));
    if (editorKey !== shownQuestions) {
      shownQuestions = editorKey;
      const have = new Set([...cards.children].map((c) => c.read().question));
      if (!editor.open) fill(view.questions);
      else view.questions.filter((q) => !have.has(q.question)).forEach((q) => cards.append(questionCard(q, cards)));
    }
    if (view.quizId && view.quizId !== shownQuiz) { shownQuiz = view.quizId; drawQuiz(view.quizId); }
  }
  let shownQuestions = JSON.stringify(view.questions.map((q) => q.question));
  let shownQuiz = view.quizId;

  app.replaceChildren(el("section", { className: "live host" },
    el("a", { className: "back", href: "#/live" }, "← Live Dojo"),
    el("p", { className: "eyebrow" }, "Live Dojo · instructor"),
    el("h1", {}, view.title),
    listening,
    panel,
    editor,
    quizCard));
  draw();
  lastKey = "";
  pollTimer = setInterval(poll, POLL_MS);
  tickTimer = setInterval(tick, 1000);
}

// ---------------------------------------------------------------------------
// A class quiz: practised after the class. ClipSensei marks each answer key idea by key idea, like practice.
// ---------------------------------------------------------------------------
function quizResult(r) {
  if (r.status === "UNMARKED") {
    return el("div", { className: "live-result" }, sensei("Your answer is saved, but I couldn't mark it this time - try again in a moment."));
  }
  return el("div", { className: "live-result" },
    starRow(r.stars),
    r.feedback ? sensei(r.feedback) : null,
    el("ul", { className: "points" }, ...r.pointResults.map((p) => {
      const [icon, label] = VERDICTS[p.verdict] || VERDICTS.uncertain;
      return el("li", { className: `point ${p.verdict}` }, el("span", { className: "icon", ariaHidden: "true" }, icon),
        el("div", {}, el("p", { className: "point-text" }, p.point), el("p", { className: "verdict" }, label),
          p.evidence ? el("blockquote", {}, p.evidence) : null));
    })),
    r.modelAnswer ? el("details", { className: "live-model" }, el("summary", {}, "Model answer"), el("p", {}, r.modelAnswer)) : null,
    el("details", {}, el("summary", {}, "Your answer"), el("p", {}, r.answer)));
}

async function renderQuiz(app, quizId) {
  let quiz;
  try {
    quiz = await api(`/quizzes/${enc(quizId)}`);
  } catch (error) {
    app.replaceChildren(el("section", { className: "live" }, el("p", { className: "error" }, error.message),
      el("a", { className: "btn ghost", href: "#/live" }, "Back")));
    return;
  }
  const mine = Object.fromEntries(quiz.mine.map((r) => [r.index, r]));
  const questionBlock = (q) => {
    const block = el("section", { className: "live-card" });
    const ask = () => {
      const text = el("textarea", { rows: 5, maxLength: 2000, ariaLabel: "Your answer",
                                    placeholder: "Answer from memory, in your own words - a few sentences." });
      const status = el("p", { className: "status", role: "status" });
      const send = el("button", { className: "btn" }, "Check my answer");
      send.onclick = async () => {
        if (!text.value.trim()) { status.textContent = "Write an answer first."; return; }
        send.disabled = true;
        status.textContent = "ClipSensei is marking…";
        try {
          mine[q.index] = await api(`/quizzes/${enc(quizId)}/answer`, { method: "POST", body: { index: q.index, answer: text.value } });
          show();
          summary();
        } catch (error) {
          status.textContent = error.message;
          send.disabled = false;
        }
      };
      return [text, el("div", { className: "row-input" }, send), status];
    };
    const show = () => block.replaceChildren(
      el("p", { className: "eyebrow" }, `Question ${q.index}`, q.source === "student" ? " · asked by a learner" : ""),
      el("h2", {}, q.question),
      ...(mine[q.index] ? [quizResult(mine[q.index]),
        el("div", { className: "row-input" }, el("button", { className: "btn ghost small", onclick: () => block.replaceChildren(
          el("p", { className: "eyebrow" }, `Question ${q.index}`), el("h2", {}, q.question), ...ask()) }, "Try again"))] : ask()));
    show();
    return block;
  };
  const progress = el("p", { className: "meta" });
  const summary = () => {
    const done = Object.keys(mine).length;
    const stars = Object.values(mine).reduce((s, r) => s + r.stars, 0);
    progress.textContent = `${done} of ${quiz.questions.length} answered · ${stars} of ${quiz.questions.length * 3} stars`;
  };
  summary();
  const classView = quiz.class ? el("section", { className: "live-card" },
    el("h2", {}, "How the class is doing"),
    el("p", { className: "meta" }, `${quiz.class.learners} learner(s) have practised so far.`),
    el("ul", { className: "live-bars" }, ...quiz.class.perQuestion.map((r) => {
      const q = quiz.questions.find((x) => x.index === r.index);
      return el("li", {}, el("span", {}, q ? q.question : `Question ${r.index}`),
        el("small", {}, `${r.answered} answered · ${r.threeStars} with all three stars`));
    }))) : null;
  app.replaceChildren(el("section", { className: "live" },
    el("a", { className: "back", href: "#/live" }, "← Live Dojo"),
    el("p", { className: "eyebrow" }, "Class quiz"),
    el("h1", {}, quiz.title),
    el("p", { className: "meta" }, `From ${quiz.hostName || "your instructor"}'s live class`),
    progress,
    sensei("Answer from memory - that's what makes it stick. I'll mark each key idea and show you the model answer."),
    classView,
    ...quiz.questions.map(questionBlock)));
}
