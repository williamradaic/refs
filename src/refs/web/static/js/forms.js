// Forms in a dialog: the shell of dialog.js with a form in it, whose main button and
// Enter do the same thing, and lists you move through with the arrow keys while you type.

import { esc } from "./api.js";
import { openDialog } from "./dialog.js";

let count = 0;

// A button of a dialog's bottom row. The main or dangerous one submits the form.
export function button(label, { main = false, danger = false, key = "", attrs = "" } = {}) {
  const submits = main || danger;
  return `<button class="btn${main ? " main" : ""}${danger ? " danger" : ""}" type="${submits ? "submit" : "button"}" ${
    submits ? "data-submit" : ""} ${attrs}>${esc(label)}${key ? `<kbd aria-hidden="true">${key}</kbd>` : ""}</button>`;
}

export const cancelButton = button("Cancel", { key: "esc", attrs: `data-close=""` });

// Opens a form. `lead` goes to the left of the buttons, `foot` to the right. `onSubmit(it)`
// runs for Enter and for the main button. Returns `it`: { el, form, find, fail, busy, close,
// closed }, where `closed` is a promise of what `close(value)` was given, null if cancelled.
export function openForm({ onSubmit = null, className = "", ...first }) {
  const id = `form-${++count}`;
  let done, value = null;
  const closed = new Promise((resolve) => { done = resolve; });
  const el = openDialog({
    title: first.title, width: first.width ?? 440, className: `asking ${className}`.trim(),
    body: `<form id="${id}" novalidate></form>`, foot: " ", onClose: () => done(value),
  });
  const form = el.querySelector("form"), foot = el.querySelector(".dialog-foot");
  const it = {
    el, form, closed,
    find: (selector) => el.querySelector(selector),
    // What the window holds; again for its next step.
    fill({ title, body = "", lead = "", foot: buttons = "", width = null }) {
      el.querySelector(".dialog-title").textContent = title;
      el.setAttribute("aria-label", title);
      if (width) el.style.setProperty("--dialog-w", `${width}px`);
      form.innerHTML = `${body}<p class="form-bad" role="alert" hidden></p>`;
      foot.innerHTML = `${lead}<span class="space"></span>${buttons}`.replaceAll("data-submit", `form="${id}"`);
      el.querySelector("[autofocus]")?.focus();
    },
    // What went wrong, said in the window itself, which stays open.
    fail(text) {
      const bad = form.querySelector(".form-bad");
      bad.textContent = text ?? "";
      bad.hidden = !text;
      if (text) bad.scrollIntoView({ block: "nearest" });
    },
    // While the server works, the main button waits, so nothing is sent twice.
    busy(on) {
      el.classList.toggle("waiting", on);
      for (const b of el.querySelectorAll("button[type=submit]")) b.disabled = on;
    },
    close(given = null) { value = given; el.close(); },
  };
  it.fill(first);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (el.classList.contains("waiting")) return;
    it.fail("");
    await onSubmit?.(it);
  });
  return it;
}

// --- a list to choose from, moved through with the arrow keys while you type ----------

// `input` filters, `box` shows. `rows()` returns [{ html, value }] for what is
// typed; the arrows move, a click or Enter calls `onPick(value)`.
export function chooser({ input, box, rows, onPick, onMove = null, empty = "Nothing matches." }) {
  let at = 0, shown = [];
  const id = box.id || (box.id = `choices-${++count}`);
  box.setAttribute("role", "listbox");
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-controls", id);
  input.setAttribute("aria-expanded", "true");
  function draw() {
    shown = rows(input.value);
    at = Math.max(0, Math.min(at, shown.length - 1));
    box.innerHTML = shown.map((row, n) => `<div class="choice${n === at ? " at" : ""}${row.kind ? ` ${row.kind}` : ""}"
      role="option" id="${id}-${n}" aria-selected="${n === at}" data-n="${n}">${row.html}</div>`).join("")
      || `<p class="dim none">${esc(typeof empty === "function" ? empty(input.value) : empty)}</p>`;
    input.setAttribute("aria-activedescendant", shown.length ? `${id}-${at}` : "");
    box.children[at]?.scrollIntoView({ block: "nearest" });
    onMove?.(shown[at]?.value ?? null);
  }
  input.addEventListener("input", () => { at = 0; draw(); });
  input.addEventListener("keydown", (event) => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    at += step;
    draw();
  });
  // Pressing a row must not take the focus from the field.
  box.addEventListener("mousedown", (event) => event.preventDefault());
  box.addEventListener("click", (event) => {
    const row = event.target.closest(".choice");
    if (!row) return;
    at = Number(row.dataset.n);
    draw();
    onPick?.(shown[at].value);
  });
  return { draw, value: () => shown[at]?.value ?? null, top: () => { at = 0; draw(); } };
}
