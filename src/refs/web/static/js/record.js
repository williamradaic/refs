// Editing a paper's record, and the clicks of the details panel.

import { act, identify, rereadPdfs } from "./actions.js";
import { follow } from "./adding.js";
import { $, copyText, esc, post, say, sayBad } from "./api.js";
import { attachAppendix, detachAppendix, pullMarks } from "./appendices.js";
import { batchAct, primaryPath } from "./batch.js";
import { leaveSaved } from "./searches.js";
import { openSettings } from "./settings.js";
import { renderDetail, showTab } from "./detail.js";
import { openAppendixPicker, openMergePicker, openReadingLog, saveQueueNote } from "./detail_extras.js";
import { openDialog } from "./dialog.js";
import { takeDownloads } from "./downloads.js";
import { chooseImportFolder } from "./folder_import.js";
import { openIdentify, parseAuthors } from "./identifying.js";
import { takeInbox } from "./inbox.js";
import { renderList, search, sortItems } from "./list.js";
import { noteSaved, saveNote } from "./notes.js";
import { collect, openAddTo } from "./pickers.js";
import { mergePapers, removePapers } from "./questions.js";
import { workLink } from "./router.js";
import { loadSidebar, markSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { tagPapers, untag } from "./tags.js";
import { undoableChange } from "./undo.js";
import { count, sentence } from "./words.js";

state.currentWork = null;
state.currentExtras = [];             // its appendices on disk (appendices.py)

// The window that edits a paper's record by hand.
export function showEditor() {
  const work = state.currentWork, meta = work?.meta;
  if (!meta) return;
  const authors = (meta.authors ?? []).map((a) => [a.given, a.family].filter(Boolean).join(" ")).join("; ");
  const field = (name, label, value, hint = "", cls = "") => `<label for="ed-${name}">${label}</label>
    <input class="field ${cls}" id="ed-${name}" name="${name}" value="${esc(value ?? "")}" placeholder="${esc(hint)}" autocomplete="off" spellcheck="false">`;
  const el = openDialog({ title: "Edit the record", width: 560, body: `<form class="form" id="editform">
      ${field("title", "Title", meta.title, "", "text")}${field("authors", "Authors", authors, "Given Family; Given Family", "text")}
      ${field("year", "Year", meta.year)}${field("venue", "Published in", meta.venue, "journal, book title or series", "text")}
      <label for="ed-kind">Kind</label><select class="field" id="ed-kind" name="kind">${["paper", "book", "chapter"].map((k) =>
        `<option value="${k}"${k === meta.kind ? " selected" : ""}>${k[0].toUpperCase() + k.slice(1)}</option>`).join("")}</select>
      ${field("volume", "Volume", meta.volume)}${field("issue", "Issue", meta.issue)}${field("pages", "Pages", meta.pages)}
      <label for="ed-doi">DOI</label><span class="inline"><input class="field" id="ed-doi" name="doi" value="${esc(meta.doi ?? "")}" placeholder="10.…" autocomplete="off" spellcheck="false">
        <button class="btn" type="button" data-fetch="1" title="Replaces the record with the one the registry has for this DOI">Fetch</button></span>
    </form><p class="dim">Your corrections win over what the registries say, and “Undo my edits” takes them back.</p>`,
    foot: `<span class="space"></span><button class="btn" data-close="">Cancel</button><button class="btn main" form="editform">Save</button>` });
  const form = el.querySelector("form");
  form.title.focus();
  form.querySelector("[data-fetch]").addEventListener("click", () => {
    const doi = form.doi.value.trim();
    if (!doi) { form.doi.focus(); return; }
    el.close("fetch");
    changeWork("doi", { doi }, "Replaced the record from the registry", `replacing the record of ${work.citekey}`, work.id);
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const fields = Object.fromEntries([...new FormData(form)].map(([name, value]) => [name, String(value).trim()]));
    fields.authors = parseAuthors(fields.authors);
    if (!fields.authors.length) delete fields.authors;
    if (fields.kind === "paper") fields.type = fields.venue ? "journal-article" : "posted-content";
    el.close("saved");
    changeWork("edit", { fields }, "Saved your corrections", `editing ${work.citekey}`, work.id);
  });
}

// `what`: the change, as in "Undo editing berry1995".
export async function changeWork(path, body, message, what, id = state.currentWork.id) {
  const response = await fetch(`/api/work/${id}/${path}`, {
    method: "POST", headers: { "Content-Type": "application/json", "X-Refs": "1" },
    body: JSON.stringify(body ?? {}),
  });
  if (!response.ok) { sayBad((await response.json()).detail ?? "That did not work."); return; }
  const done = await response.json();
  say(sentence(message), 4000, { actions: undoableChange(what, done.undo, { details: true }) });
  loadSidebar();
  await search(id);
}

$("detail").addEventListener("keydown", async (event) => {
  if (event.target.id === "utag-in" && event.key === "Enter" && state.currentWork) {
    event.preventDefault();
    const val = event.target.value.trim();
    if (!val) return;
    const wrong = await tagPapers([state.currentWork.id], val);
    if (wrong) sayBad(wrong);
  } else if (event.target.id === "appendix-link" && event.key === "Enter" && state.currentWork) {
    event.preventDefault();
    const link = event.target.value.trim();
    if (!/^https?:\/\//i.test(link)) { say("Paste a direct link to the appendix’s PDF."); return; }
    say("Adding the appendix …", 0);
    follow(post("/api/add", { thing: link, appendix_of: state.currentWork.id }), "the appendix", { keepId: state.currentWork.id });
  } else if (event.target.id === "qnote" && event.key === "Enter" && state.currentWork) {
    event.preventDefault();
    event.target.blur();
  }
});

$("detail").addEventListener("focusout", async (event) => {
  if (event.target.id === "qnote" && state.currentWork) {
    const workId = state.currentWork.id;
    const item = state.items.find((i) => i.work_id === workId);
    const val = event.target.value;
    if (val === (item?.queue_note ?? "")) return;
    const done = await saveQueueNote(workId, val, item ? `changing why ${item.citekey} is on the queue` : null);
    if (done) {
      const target = state.items.find((i) => i.work_id === workId);
      if (target) { Object.assign(target, done); renderList(); }
    }
  }
});

$("detail").addEventListener("click", async (event) => {
  // What was clicked: the nearest thing that does something (a button may hold an icon or a key).
  const el = event.target.closest("button, a, label, [data-tag], [data-coll-show]") ?? event.target;
  if (el.dataset.identify) identify(el.dataset.identify);
  else if (el.dataset.identifyAs) openIdentify(el.dataset.identifyAs);
  else if (el.dataset.open) post("/api/open", { path: el.dataset.open });
  else if (el.dataset.reveal) post("/api/open", { path: el.dataset.reveal, reveal: true });
  else if (el.dataset.batch) batchAct(el.dataset.batch);
  else if (event.target.dataset.qpin && state.currentWork) {
    const workId = state.currentWork.id;
    const item = state.items.find((i) => i.work_id === workId);
    const next = item?.queue_priority === "next" ? "" : "next";
    const done = await post(`/api/work/${workId}/queue`, { on: null, priority: next });
    const target = state.items.find((i) => i.work_id === workId);
    if (!done.detail && target) {
      Object.assign(target, done);
      say(next ? "Pinned to Up next." : "Unpinned from Up next.", 4000, { actions:
        undoableChange(next ? `pinning ${target.citekey} to Up next` : `unpinning ${target.citekey} from Up next`, done.undo) });
      sortItems(); renderList(); if (state.currentWork?.id === workId) renderDetail();
    }
  }
  else if (el.dataset.rereadOpen && state.currentWork) {
    openReadingLog(state.currentWork, state.items[state.selected]).addEventListener("logged", () => {
      loadSidebar(); renderList(); renderDetail();
    });
  }
  else if (el.dataset.tagAdd) { $("utag-in").hidden = false; $("utag-in").focus(); }
  else if (el.dataset.noteDone) { $("note").blur(); showTab(1); }
  else if (el.dataset.utagDel && state.currentWork) {
    untag([state.currentWork.id], el.dataset.utagDel);
  }
  else if (el.dataset.atagHide && state.currentWork) {
    const workId = state.currentWork.id, tag = el.dataset.atagHide;
    const res = await post(`/api/work/${workId}/tags`, { hide_auto: [tag] });
    const item = state.items.find((i) => i.work_id === workId);
    if (!res.detail && item) {
      item.tags = res.tags;
      say(`Hid the tag “${tag}”.`, 4000, { actions: undoableChange(`hiding the tag “${tag}”`, res.undo) });
      if (state.currentWork?.id === workId) renderDetail();
    }
  }
  else if (el.dataset.atagRestore && state.currentWork) {
    const workId = state.currentWork.id;
    const res = await post(`/api/work/${workId}/tags`, { restore_auto: true });
    const item = state.items.find((i) => i.work_id === workId);
    if (!res.detail && item) {
      item.tags = res.tags;
      say("Brought back the tags you had hidden.", 4000, { actions: undoableChange("bringing back hidden tags", res.undo) });
      if (state.currentWork?.id === workId) renderDetail();
    }
  }
  else if (el.dataset.hlPull && state.currentWork) {
    const workId = state.currentWork.id;
    await saveNote();
    const version = noteSaved[workId]?.version ?? "";
    const res = await post(`/api/work/${workId}/highlights/pull`, { version });
    if (res.detail) { sayBad(res.detail); return; }
    say(`Put ${count(res.count, "highlight")} in ${res.note.file}.`, 7000);
    const item = state.items.find((i) => i.work_id === workId);
    if (item) item.has_note = true;
    renderList();
    if (state.currentWork?.id === workId) renderDetail();
  }
  else if (el.dataset.noteOpen) {
    await saveNote();
    const res = await post("/api/notes/open", { file: el.dataset.noteOpen });
    if (res.detail) sayBad(res.detail);
  }
  else if (el.dataset.noteSetup) openSettings("notes");
  else if (el.dataset.noteSync && state.currentWork) {
    await saveNote();
    const res = await post(`/api/work/${state.currentWork.id}/note/sync`, {});
    if (res.detail) { sayBad(res.detail); return; }
    say(`Updated the properties of ${res.note.file}.`);
    renderDetail();
  }
  else if (el.dataset.appendBib && state.currentWork) {
    const res = await post("/api/collections/append-bib", { name: el.dataset.appendBib, work_ids: [state.currentWork.id] });
    if (res.detail) { sayBad(res.detail); return; }
    say(res.added?.length ? `Added ${res.added[0]} to ${res.bib_file}.`
      : `Already in ${res.bib_file}, as ${res.present?.[0]?.key ?? state.currentWork.citekey}.`, 8000);
    renderDetail();
  }
  else if (el.dataset.appendixTo && state.currentWork) attachAppendix(el.dataset.appendixTo, { other_id: state.currentWork.id });
  else if (el.dataset.appendixOff && state.currentWork) detachAppendix(el.dataset.appendixOff);
  else if (el.dataset.appendixAdd) { const f = $("appendix-form"); f.hidden = !f.hidden; if (!f.hidden) $("appendix-link").focus(); }
  else if (el.dataset.appendixChoose) $("appendix-file").click();
  else if (el.dataset.dl) takeDownloads();
  else if (el.dataset.inbox) takeInbox();
  else if (el.dataset.folderDo) chooseImportFolder();
  else if (el.dataset.pull) pullMarks(el.dataset.pull);
  else if (el.dataset.collAdd) openAddTo([state.items[state.selected]?.work_id].filter(Boolean));
  else if (el.dataset.collOut) collect([state.items[state.selected]?.work_id].filter(Boolean), el.dataset.collOut, false);
  else if (el.dataset.collShow) {
    leaveSaved();
    state.collection = el.dataset.collShow; state.collectionFilter = "all"; state.context = null; state.tag = null; state.view = "all";
    markSidebar(); search();
  }
  else if (el.dataset.act === "edit") showEditor();
  else if (el.dataset.act === "reread") {
    const item = state.items[state.selected];
    if (state.currentWork) {
      const hasOverrides = Boolean(state.currentWork.user?.overrides && Object.keys(state.currentWork.user.overrides).length);
      rereadPdfs({
        workIds: [state.currentWork.id],
        hasOverrides,
        label: item?.citekey ?? state.currentWork.citekey,
        keepId: item?.id ?? null,
      });
    } else if (item?.locations?.length) {
      const p = primaryPath(item) ?? item.locations[0].path;
      rereadPdfs({ paths: [p], label: p.split("/").pop(), keepId: item.id });
    }
  }
  else if (el.dataset.act === "note-reload") renderDetail();
  else if (el.dataset.act === "notices-seen") changeWork("notices/seen", {}, "marked as seen; the paper stays flagged", "marking a notice as seen");
  else if (el.dataset.act === "confirm") changeWork("confirm", {}, "accepted as is", `accepting the record of ${state.currentWork.citekey}`);
  else if (el.dataset.act === "revert") changeWork("edit", { fields: {} }, "back to the automatic record", `taking back your edits to ${state.currentWork.citekey}`);
  else if (el.dataset.act === "copy-link" && state.currentWork) {
    copyText(workLink(state.currentWork.id, state.collection), "Copied the link to this paper.");
  }
  else if (el.dataset.act === "merge" && state.currentWork) openMergePicker(state.currentWork, (otherId) => mergePapers(state.currentWork, otherId));
  else if (el.dataset.act === "appendix-of" && state.currentWork) openAppendixPicker({ workId: state.currentWork.id }, attachAppendix);
  else if (el.dataset.act === "remove" && state.currentWork) removePapers([state.currentWork.id]);
  else if (el.dataset.act) act(el.dataset.act);
  else if (el.dataset.tag) {
    leaveSaved();
    state.tag = el.dataset.tag; state.context = null; state.collection = null; state.view = "all";
    markSidebar(); search();
  }
});
