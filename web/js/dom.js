// =============================================================================
// Small helpers shared by every page.
// Safety: text from the API is always inserted as text (never innerHTML),
// so a lesson title or an answer can't inject script into the page (XSS).
// =============================================================================

// Build an element: el("p", { className: "x" }, "text", childElement)
export function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  for (const child of children) {
    if (child !== null && child !== undefined && child !== false) node.append(child);
  }
  return node;
}

export function formatDuration(ms) {
  if (!ms) return "";
  const minutes = Math.round(ms / 60000);
  return minutes < 1 ? "< 1 min" : `${minutes} min`;
}

// "01:15" -> 75 seconds
export function parseTimestamp(text) {
  const [minutes, seconds] = String(text || "0:00").split(":").map(Number);
  return (minutes || 0) * 60 + (seconds || 0);
}

// "2026-11-21T12:00:00Z" -> "tomorrow" / "in 3 days" / "today"
export function whenFromNow(iso) {
  const days = Math.round((Date.parse(iso) - Date.now()) / 86400000);
  if (days <= 0) return "today";
  if (days === 1) return "tomorrow";
  return `in ${days} days`;
}

// ClipSensei, the StreamDojo mascot, with an optional speech bubble
export function sensei(message, size = "small") {
  const bubble = message ? el("p", { className: "bubble" }, message) : null;
  return el("div", { className: `sensei ${size}` },
    el("img", { src: "/img/clipsensei.svg", alt: "ClipSensei", width: 200, height: 220 }),
    bubble,
  );
}

// ---------------------------------------------------------------------------
// StreamDojo's own dialogs, instead of the browser's grey confirm()/prompt() boxes.
// A native <dialog>: focus stays inside, Escape cancels, screen readers announce it.
// ---------------------------------------------------------------------------
function openDialog(content, onClose) {
  const dialog = el("dialog", { className: "sd-dialog" }, content);
  dialog.addEventListener("close", () => { onClose(dialog.returnValue); dialog.remove(); });
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

// await confirmDialog({ title, message, confirmLabel, danger }) -> true if confirmed
export function confirmDialog({ title, message, confirmLabel = "Continue", cancelLabel = "Cancel", danger = false }) {
  return new Promise((resolve) => {
    const confirmButton = el("button", { value: "yes", className: `btn${danger ? " danger-solid" : ""}` }, confirmLabel);
    const form = el("form", { method: "dialog" },
      el("h2", {}, title),
      ...[].concat(message || []).map((line) => el("p", {}, line)),
      el("div", { className: "sd-dialog-actions" },
        el("button", { value: "no", className: "btn ghost" }, cancelLabel), confirmButton));
    openDialog(form, (value) => resolve(value === "yes"));
    confirmButton.focus();
  });
}

// await promptDialog({ title, message, placeholder, validate }) -> the text, or null if cancelled
export function promptDialog({ title, message, placeholder = "", confirmLabel = "OK", validate = () => "" }) {
  return new Promise((resolve) => {
    const input = el("input", { placeholder, ariaLabel: title });
    const error = el("p", { className: "status", role: "status" });
    const form = el("form", { method: "dialog" },
      el("h2", {}, title), message ? el("p", {}, message) : null, input, error,
      el("div", { className: "sd-dialog-actions" },
        el("button", { value: "no", className: "btn ghost", formNoValidate: true }, "Cancel"),
        el("button", { value: "yes", className: "btn" }, confirmLabel)));
    form.addEventListener("submit", (event) => {
      if (event.submitter?.value !== "yes") return;
      const problem = validate(input.value.trim());
      if (problem) { event.preventDefault(); error.textContent = problem; input.focus(); }
    });
    openDialog(form, (value) => resolve(value === "yes" ? input.value.trim() : null));
    input.focus();
  });
}
