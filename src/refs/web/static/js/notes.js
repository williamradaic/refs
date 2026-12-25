// The reading note: a Markdown file, saved as you type.

import { $, esc, get, say } from "./api.js";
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
      : "Notes are off. They can be Markdown files in any folder, one per paper.";
    return `<div class="label">Notes</div><p class="where">${esc(why[0].toUpperCase() + why.slice(1))}
      <button class="act" data-note-setup="1">choose a folder in settings</button></p>`;
  }
  return `<div class="label">Notes</div>
    <textarea id="note" class="note" data-work="${esc(work.id)}" spellcheck="true"
      placeholder="Notes on this paper (Markdown). Saved as ${esc(data.file)}">${esc(data.body)}</textarea>
    <div class="acts note-bar">
      ${data.uri ? `<a class="act" href="${esc(data.uri)}">open in obsidian</a>`
        : `<button class="act" id="noteopen" data-note-open="${esc(data.open)}"${data.exists ? "" : " hidden"}>open file</button>`}
      <button class="act" data-note-sync="1" title="refresh refs-managed YAML properties (the lines at the top of the file) without touching your own">sync properties</button>
      <span id="notestate" class="badge">${data.exists ? esc(data.file) : ""}</span>
    </div>${backlinksHtml(backlinks)}`;
}

function noteState(text) { const el = $("notestate"); if (el) el.innerHTML = text; }

export function saveNote() {
  const box = $("note");
  clearTimeout(noteTimer);
  if (!box) return noteQueue;
  // Read the text now: by the time the save runs, the box may show another paper.
  const workId = box.dataset.work, body = box.value;
  noteQueue = noteQueue.then(() => sendNote(workId, body)).catch(() => {});
  return noteQueue;
}

async function sendNote(workId, body) {
  const saved = noteSaved[workId];
  // After a refusal, retrying cannot succeed: leave the message (and its
  // button) in place until the note is read again.
  if (!saved || saved.body === body || noteConflict.has(workId)) return;
  const here = () => $("note")?.dataset.work === workId;
  if (here()) noteState("saving …");
  const response = await fetch(`/api/work/${workId}/note`, {
    method: "POST", headers: { "Content-Type": "application/json", "X-Refs": "1" },
    body: JSON.stringify({ body, version: saved.version }),
  });
  const data = await response.json();
  if (!response.ok) {
    if (response.status === 409) {
      noteConflict.add(workId);
      if (here()) noteState(`changed in another program, not saved. <button class="act" data-act="note-reload">discard mine, load that one</button>`);
    } else say(data.detail ?? "the note was not saved", 8000);
    return;
  }
  noteSaved[workId] = { version: data.note.version, body };
  if (here()) {
    noteState(`saved · ${esc(data.note.file)}`);
    if ($("noteopen")) $("noteopen").hidden = !data.note.exists;
  }
}

// Save while typing (after a pause), and when leaving the box.
$("detail").addEventListener("input", (event) => {
  if (event.target.id !== "note" || noteConflict.has(event.target.dataset.work)) return;
  noteState("editing");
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
  const data = await get(`/api/work/${workId}`);
  if ($("note") !== box || box.value !== noteSaved[workId]?.body) return;
  if (data.note.version !== noteSaved[workId].version) {
    box.value = data.note.body;
    noteSaved[workId] = { version: data.note.version, body: data.note.body };
    noteState(`updated from the file · ${esc(data.note.file)}`);
  }
});
