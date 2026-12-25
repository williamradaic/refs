// Questions with a yes or a no, and one-line answers: they replace the
// browser's own confirm() and prompt(), and wait for the answer the same way.
//
//   if (!await ask({ title: "Remove this paper?", body: "…", ok: "Remove", danger: true })) return;
//   const name = await askText({ title: "Rename bets", label: "New name", value: "bets" });

import { esc } from "./api.js";
import { button, cancelButton, openDialog } from "./dialog.js";

const paragraphs = (body) => [body].flat().filter(Boolean).map((text) => `<p>${esc(text)}</p>`).join("");

// `subject` ({ title, sub }) names the paper asked about; `files` lists paths.
// The main button of a dangerous question has no Enter hint, and Enter
// presses Cancel instead: a stray key never removes anything.
export async function ask({ title, body = "", ok = "OK", cancel = "Cancel", danger = false, subject = null,
                            files = [], width = subject ? 420 : 380 }) {
  const dialog = openDialog({
    title, width, name: "ask",
    body: (subject ? `<p class="subject"><b>${esc(subject.title)}</b><span class="dim">${esc(subject.sub ?? "")}</span></p>` : "")
      + paragraphs(body)
      + (files.length ? `<ul class="files">${files.map((f) => `<li>${esc(f)}</li>`).join("")}</ul>` : ""),
    foot: button(esc(cancel), { key: "esc", attrs: danger ? "data-close autofocus" : "data-close" })
      + button(esc(ok), danger ? { danger } : { main: true, key: "⏎" }),
    onSubmit: (form, it) => it.close(true),
  });
  return await dialog.closed === true;
}

// One line of text, or null when cancelled. `save(value)` may refuse it by
// returning what is wrong: that is shown and the window stays open.
export async function askText({ title, label, value = "", hint = "", ok = "Save", save = null, mono = true }) {
  const dialog = openDialog({
    title, width: 380, name: "ask",
    body: `<label class="stack"><span>${esc(label)}</span>
      <input type="text" name="value" class="field${mono ? " mono" : ""}" value="${esc(value)}" autofocus autocomplete="off" spellcheck="false">
      ${hint ? `<span class="hint">${esc(hint)}</span>` : ""}</label>`,
    foot: cancelButton() + button(esc(ok), { main: true, key: "⏎" }),
    onSubmit: async (form, it) => {
      const typed = form.elements.value.value.trim();
      if (!typed) { it.fail("Type a name first."); return; }
      if (typed === value) { it.close(); return; }
      it.busy(true);
      const wrong = await Promise.resolve(save?.(typed)).catch(() => "refs is not answering. Nothing was changed.");
      it.busy(false);
      if (wrong) it.fail(wrong); else it.close(typed);
    },
  });
  dialog.find("input").select();
  return dialog.closed;
}
