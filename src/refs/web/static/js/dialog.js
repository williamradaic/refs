// The one window every question, form and picker opens in: a title, a body and a
// row of buttons, over the dimmed page. A native <dialog>, so the keyboard stays
// inside it, Esc closes it and the focus goes back to where it was.

import { esc } from "./api.js";

// A button. The main one is the form's submit button: Enter presses it.
export function button(label, { main = false, danger = false, key = "", attrs = "", disabled = false } = {}) {
  const kind = [main && "main", danger && "danger"].filter(Boolean).join(" ");
  return `<button class="btn${kind ? ` ${kind}` : ""}" type="${main || danger ? "submit" : "button"}" ${attrs}${
    disabled ? " disabled" : ""}>${label}${key ? `<kbd aria-hidden="true">${key}</kbd>` : ""}</button>`;
}

export const cancelButton = (label = "Cancel") => button(label, { key: "esc", attrs: "data-close" });

let count = 0;

// Opens a dialog. `body` and `foot` are html; `lead` goes to the left of the
// buttons. `onSubmit(form)` runs for Enter and for the main button.
// Returns { el, form, find, fail, busy, close, closed }: `closed` is a promise of
// what `close(value)` was given, or null when it was cancelled.
export function openDialog({ title, body = "", lead = "", foot = "", width = 440, name = "", onSubmit = null,
                             closeOutside = false, heading = null }) {
  const id = `dialog-title-${++count}`;
  const el = document.createElement("dialog");
  el.className = `dialog ${name}`.trim();
  el.setAttribute("aria-labelledby", id);
  el.innerHTML = `<form class="dialog-box" method="dialog" novalidate style="width:${width}px">
    <div class="dialog-body">${heading ?? `<h2 id="${id}">${esc(title)}</h2>`}${body}
      <p class="dialog-bad" role="alert" hidden></p></div>
    ${foot || lead ? `<footer>${lead}<span class="gap"></span>${foot}</footer>` : ""}</form>`;
  if (heading) { el.removeAttribute("aria-labelledby"); el.setAttribute("aria-label", title); }

  let done;
  const closed = new Promise((resolve) => { done = resolve; });
  const form = el.firstElementChild;
  const dialog = {
    el, form, closed,
    find: (selector) => form.querySelector(selector),
    // What went wrong, said in the window itself, which stays open.
    fail(text) {
      const bad = form.querySelector(".dialog-bad");
      bad.textContent = text ?? "";
      bad.hidden = !text;
    },
    // While the server works: the buttons wait, so nothing is sent twice.
    busy(on) {
      el.classList.toggle("busy", on);
      for (const b of form.querySelectorAll("button[type=submit]")) b.disabled = on;
    },
    close(value = null) { done(value); if (el.open) el.close(); },
  };

  // The page's single-key shortcuts must not hear what is typed here.
  el.addEventListener("keydown", (event) => event.stopPropagation());
  el.addEventListener("paste", (event) => event.stopPropagation());
  el.addEventListener("close", () => { done(null); el.remove(); });
  el.addEventListener("click", (event) => {
    if (event.target.closest("[data-close]") || (closeOutside && event.target === el)) dialog.close();
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (el.classList.contains("busy")) return;
    dialog.fail("");
    await onSubmit?.(form, dialog);
  });

  document.body.append(el);
  el.showModal();
  (form.querySelector("[autofocus]") ?? form.querySelector("button[type=submit]"))?.focus();
  return dialog;
}

export const dialogOpen = () => Boolean(document.querySelector("dialog[open]"));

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
