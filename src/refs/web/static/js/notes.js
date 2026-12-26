// The reading note: a Markdown file, saved as you type.

import { $, esc, get, sayBad } from "./api.js";
import { NOT_ANSWERING } from "./ask.js";
import { backlinksHtml } from "./detail_extras.js";

// --- reading notes --------------------------------------------------------------------
// The note is a Markdown file in a folder of yours (notes.py), so any editor,
// Obsidian included, has it too. The box saves a moment after you stop
// typing, when you leave it, and on ⌘S. Every save names the version of the
// file it started from; if the file changed in another program meanwhile, the server
// refuses and the box keeps your text until you choose what to do.

export const noteSaved = {};               // work id → { version, body } last read or written
export const noteConflict = new Set();     // work ids whose last save was refused (changed elsewhere)
let noteQueue = Promise.resolve();  // one save at a time, so versions follow in order
let noteTimer = null;

export function noteHtml(work, data, backlinks = []) {
  if (!data.available) {
    const why = data.file ? `${data.problem}. Is it on a disk that is not connected, or did it move?`
      : "Notes are off. They are Markdown files in a folder of yours, one per paper.";
    return `<p>${esc(why[0].toUpperCase() + why.slice(1))}</p>
      <div class="buttons"><button class="btn" data-note-setup="1">Choose a folder…</button></div>`;
  }
  return `<div class="notebox"><textarea id="note" class="field note" data-work="${esc(work.id)}" spellcheck="true" aria-label="Note"
      placeholder="Notes on this paper, in Markdown">${esc(data.body)}</textarea>
    <div class="notebar"><span id="notestate" class="dim" role="status">Saved as you type</span>
      ${data.uri ? `<a class="btn" href="${esc(data.uri)}">Open in Obsidian</a>`
        : `<button class="btn" id="noteopen" data-note-open="${esc(data.open)}"${data.exists ? "" : " hidden"}>Open file</button>`}
      <button class="btn" data-note-done="1">Done <kbd>esc</kbd></button></div></div>
    <section><h3 class="heading">File</h3><p class="mono" title="${esc(data.file)}">${esc(data.file.split("/").slice(-2).join("/"))}</p>
      ${data.exists ? `<p class="links"><button class="link" data-note-sync="1" title="Writes the title, authors and tags again in the lines at the top of the file. Your own lines stay">Refresh its properties</button></p>` : ""}</section>
    ${backlinksHtml(backlinks)}`;
}

function noteState(text) { const el = $("notestate"); if (el) el.innerHTML = text; }

export function saveNote() {
  const box = $("note");
  clearTimeout(noteTimer);
  if (!box) return noteQueue;
  // Read the text now: by the time the save runs, the box may show another paper.
  const workId = box.dataset.work, body = box.value;
  noteQueue = noteQueue.then(() => sendNote(workId, body), () => sendNote(workId, body));
  return noteQueue;
}

async function sendNote(workId, body) {
  const saved = noteSaved[workId];
  // After a refusal, retrying cannot succeed: leave the message (and its
  // button) in place until the note is read again.
  if (!saved || saved.body === body || noteConflict.has(workId)) return;
  const here = () => $("note")?.dataset.work === workId;
  if (here()) noteState("Saving…");
  let response, data;
  try {
    response = await fetch(`/api/work/${workId}/note`, {
      method: "POST", headers: { "Content-Type": "application/json", "X-Refs": "1" },
      body: JSON.stringify({ body, version: saved.version }),
    });
    data = await response.json().catch(() => ({}));
  } catch {
    if (here()) noteState("Not saved");
    sayBad(NOT_ANSWERING);
    return;
  }
  if (!response.ok) {
    if (response.status === 409) {
      noteConflict.add(workId);
      if (here()) noteState(`Changed in another program, so not saved. <button class="link" data-act="note-reload">Load that one, dropping mine</button>`);
    } else {
      if (here()) noteState("Not saved");
      sayBad(data.detail ?? "The note was not saved.");
    }
    return;
  }
  noteSaved[workId] = { version: data.note.version, body };
  if (here()) {
    noteState("Saved");
    if ($("noteopen")) $("noteopen").hidden = !data.note.exists;
  }
}

// Save while typing (after a pause), and when leaving the box.
$("detail").addEventListener("input", (event) => {
  if (event.target.id !== "note" || noteConflict.has(event.target.dataset.work)) return;
  noteState("Editing…");
  clearTimeout(noteTimer);
  noteTimer = setTimeout(saveNote, 1200);
});
$("detail").addEventListener("focusout", (event) => { if (event.target.id === "note") saveNote(); });

// Coming back from another editor: show what was written there, unless the box has
// unsaved text of its own.
window.addEventListener("focus", async () => {
  const box = $("note");
  if (!box || document.activeElement === box) return;
  const workId = box.dataset.work;
  if (box.value !== noteSaved[workId]?.body) return;
  let data;
  try { data = await get(`/api/work/${workId}`); }
  catch { return; }
  if (!data?.note || $("note") !== box || box.value !== noteSaved[workId]?.body) return;
  if (data.note.version !== noteSaved[workId].version) {
    box.value = data.note.body;
    noteSaved[workId] = { version: data.note.version, body: data.note.body };
    noteState("Updated from the file");
  }
});
