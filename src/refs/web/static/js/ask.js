// Questions with a yes or a no, and one-line answers. They replace the browser's
// own confirm() and prompt(), and wait for the answer the same way:
//
//   if (!await ask({ title: "Remove this paper?", body: "…", ok: "Remove", danger: true })) return;
//   const name = await askText({ title: "Rename bets", label: "New name", value: "bets" });

import { esc } from "./api.js";
import { APP } from "./brand.js";
import { button, cancelButton, openForm } from "./forms.js";

export const NOT_ANSWERING = `${APP} is not answering. Nothing was changed.`;

const paragraphs = (body) => [body].flat().filter(Boolean).map((text) => `<p>${esc(text)}</p>`).join("");

// `body`: a text, or a list of them. `subject` ({ title, sub }) names the paper asked
// about; `files` lists paths. A dangerous question starts on Cancel, so that a stray
// Enter never removes anything.
export async function ask({ title, body = "", ok = "OK", cancel = "Cancel", danger = false, subject = null,
                            files = [], width = subject ? 420 : 380 }) {
  const it = openForm({
    title, width, className: "ask",
    body: (subject ? `<p class="subject"><b>${esc(subject.title)}</b><span class="dim">${esc(subject.sub ?? "")}</span></p>` : "")
      + paragraphs(body)
      + (files.length ? `<ul class="files mono">${files.map((f) => `<li>${esc(f)}</li>`).join("")}</ul>` : ""),
    foot: button(cancel, { key: "esc", attrs: `data-close=""${danger ? " autofocus" : ""}` })
      + (danger ? button(ok, { danger }) : button(ok, { main: true, key: "⏎", attrs: "autofocus" })),
    onSubmit: (form) => form.close(true),
  });
  return await it.closed === true;
}

// One line of text, or null when cancelled or left as it was. `save(value)` may refuse
// it by returning what is wrong: that is shown, and the window stays open.
export async function askText({ title, label, value = "", hint = "", ok = "Save", save = null }) {
  const it = openForm({
    title, width: 380, className: "ask",
    body: `<label class="stack"><span>${esc(label)}</span>
      <input type="text" name="value" class="field" value="${esc(value)}" autofocus autocomplete="off" spellcheck="false">
      ${hint ? `<span class="dim">${esc(hint)}</span>` : ""}</label>`,
    foot: cancelButton + button(ok, { main: true, key: "⏎" }),
    onSubmit: async (form) => {
      const typed = form.find("input").value.trim();
      if (!typed) { form.fail("Type a name first."); return; }
      if (typed === value) { form.close(); return; }
      form.busy(true);
      const wrong = await Promise.resolve(save?.(typed)).catch(() => NOT_ANSWERING);
      form.busy(false);
      if (wrong) form.fail(wrong); else form.close(typed);
    },
  });
  it.find("input").select();
  return it.closed;
}
