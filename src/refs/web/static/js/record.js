// Editing a paper's record, and the clicks of the details panel.

import { act, identify, rereadPdfs } from "./actions.js";
import { follow } from "./add.js";
import { $, copyText, esc, post, say } from "./api.js";
import { attachAppendix, detachAppendix, pullMarks } from "./appendices.js";
import { batchAct, primaryPath } from "./batch.js";
import { setCiteStyle } from "./cite.js";
import { openSettings } from "./settings.js";
import { collect, cpick, createCollection, openCollectionPicker } from "./collections.js";
import { renderDetail, showTab } from "./detail.js";
import { openAppendixPicker, openMergePicker, openReadingLog, saveQueueNote } from "./detail_extras.js";
import { openDialog } from "./dialog.js";
import { takeDownloads } from "./downloads.js";
import { openPicker, pickerChoose, pickerInside } from "./folders.js";
import { takeInbox } from "./inbox.js";
import { renderList, search, sortItems } from "./list.js";
import { setRead } from "./menus.js";
import { noteSaved, saveNote } from "./notes.js";
import { workLink } from "./router.js";
import { loadSidebar, markSidebar } from "./sidebar.js";
import { state } from "./state.js";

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
    changeWork("doi", { doi }, "Replaced the record from the registry", work.id);
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const fields = Object.fromEntries([...new FormData(form)].map(([name, value]) => [name, String(value).trim()]));
    fields.authors = parseAuthors(fields.authors);
    if (!fields.authors.length) delete fields.authors;
    if (fields.kind === "paper") fields.type = fields.venue ? "journal-article" : "posted-content";
    el.close("saved");
    changeWork("edit", { fields }, "Saved your corrections", work.id);
  });
}

function parseAuthors(text) {
  // "Given Family; Given Family" or "Family, Given; Family, Given"
  return text.split(";").map((part) => part.trim()).filter(Boolean).map((part) => {
    if (part.includes(",")) {
      const [family, given] = part.split(",").map((x) => x.trim());
      return { given: given ?? "", family };
    }
    const words = part.split(/\s+/);
    return { given: words.slice(0, -1).join(" "), family: words[words.length - 1] };
  });
}

export async function changeWork(path, body, message, id = state.currentWork.id) {
  const response = await fetch(`/api/work/${id}/${path}`, {
    method: "POST", headers: { "Content-Type": "application/json", "X-Refs": "1" },
    body: JSON.stringify(body ?? {}),
  });
  if (!response.ok) { say((await response.json()).detail ?? "that did not work"); return; }
  say(message);
  loadSidebar();
  await search(id);
}

$("detail").addEventListener("submit", (event) => {
  event.preventDefault();
  if (event.target.id === "newcoll") createCollection(event.target);
});

$("detail").addEventListener("keydown", async (event) => {
  if (event.target.id === "utag-in" && event.key === "Enter" && state.currentWork) {
    event.preventDefault();
    const val = event.target.value.trim();
    if (!val) return;
    const res = await post(`/api/work/${state.currentWork.id}/tags`, { add_user: [val] });
    if (res.detail) { say(res.detail, 8000); return; }
    const item = state.items[state.selected];
    if (item) { item.tags = res.tags; item.user_tags = res.user_tags; }
    say(`tagged "${val}"`);
    renderDetail();
  } else if (event.target.id === "appendix-link" && event.key === "Enter" && state.currentWork) {
    event.preventDefault();
    const link = event.target.value.trim();
    if (!/^https?:\/\//i.test(link)) { say("paste a direct link to the appendix's PDF"); return; }
    say("adding the appendix …", 0);
    follow(post("/api/add", { thing: link, appendix_of: state.currentWork.id }), "the appendix", { keepId: state.currentWork.id });
  } else if (event.target.id === "qnote" && event.key === "Enter" && state.currentWork) {
    event.preventDefault();
    event.target.blur();
  }
});

$("detail").addEventListener("focusout", async (event) => {
  if (event.target.id === "qnote" && state.currentWork) {
    const item = state.items[state.selected];
    const val = event.target.value;
    if (val === (item?.queue_note ?? "")) return;
    const done = await saveQueueNote(state.currentWork.id, val);
    if (done && item) { Object.assign(item, done); renderList(); }
  }
});

// Another paper of the library is the same work: fold it into the open one.
async function mergeInto(otherId) {
  const work = state.currentWork;
  if (!confirm(`Merge the selected duplicate work INTO @${work.citekey}?\n\nIts files, collections, tags and reading history move here; its old citekey becomes an alias.`)) return;
  const res = await post(`/api/work/${work.id}/merge`, { other_id: otherId });
  if (res.detail) { say(res.detail, 9000); return; }
  say(`Merged ${res.dropped_citekey} into ${work.citekey}`, 9000);
  loadSidebar(); search(work.id);
}

$("detail").addEventListener("click", async (event) => {
  // What was clicked: the nearest thing that does something (a button may hold an icon or a key).
  const el = event.target.closest("button, a, label, .choice [data-inside], .choice, .opt, [data-tag], [data-coll-show]") ?? event.target;
  if (el.dataset.identify) identify(el.dataset.identify);
  else if (el.dataset.open) post("/api/open", { path: el.dataset.open });
  else if (el.dataset.reveal) post("/api/open", { path: el.dataset.reveal, reveal: true });
  else if (el.dataset.fileto) openPicker([el.dataset.fileto], "move");
  else if (el.dataset.copyto) openPicker([el.dataset.copyto], "copy");
  else if (el.dataset.batch) batchAct(el.dataset.batch);
  else if (el.dataset.setread && state.items[state.selected]) {
    setRead(state.items[state.selected], el.dataset.setread);
  }
  else if (event.target.dataset.qpin && state.currentWork) {
    const item = state.items[state.selected];
    const next = item?.queue_priority === "next" ? "" : "next";
    const done = await post(`/api/work/${state.currentWork.id}/queue`, { on: null, priority: next });
    if (!done.detail && item) {
      Object.assign(item, done);
      say(next ? "pinned to Up next" : "unpinned from Up next");
      sortItems(); renderList(); renderDetail();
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
    const res = await post(`/api/work/${state.currentWork.id}/tags`, { remove_user: [el.dataset.utagDel] });
    const item = state.items[state.selected];
    if (!res.detail && item) { item.tags = res.tags; item.user_tags = res.user_tags; renderDetail(); }
  }
  else if (el.dataset.atagHide && state.currentWork) {
    const res = await post(`/api/work/${state.currentWork.id}/tags`, { hide_auto: [el.dataset.atagHide] });
    const item = state.items[state.selected];
    if (!res.detail && item) { item.tags = res.tags; renderDetail(); }
  }
  else if (el.dataset.atagRestore && state.currentWork) {
    const res = await post(`/api/work/${state.currentWork.id}/tags`, { restore_auto: true });
    const item = state.items[state.selected];
    if (!res.detail && item) { item.tags = res.tags; say("restored hidden auto tags"); renderDetail(); }
  }
  else if (el.dataset.hlPull && state.currentWork) {
    await saveNote();
    const version = noteSaved[state.currentWork.id]?.version ?? "";
    const res = await post(`/api/work/${state.currentWork.id}/highlights/pull`, { version });
    if (res.detail) { say(res.detail, 9000); return; }
    say(`pulled ${res.count} highlights into ${res.note.file}`, 7000);
    const item = state.items[state.selected];
    if (item) item.has_note = true;
    renderList(); renderDetail();
  }
  else if (el.dataset.noteOpen) {
    await saveNote();
    const res = await post("/api/notes/open", { file: el.dataset.noteOpen });
    if (res.detail) say(res.detail, 9000);
  }
  else if (el.dataset.noteSetup) openSettings("notes");
  else if (el.dataset.noteSync && state.currentWork) {
    await saveNote();
    const res = await post(`/api/work/${state.currentWork.id}/note/sync`, {});
    if (res.detail) { say(res.detail, 9000); return; }
    say(`synced properties on ${res.note.file}`);
    renderDetail();
  }
  else if (el.dataset.appendBib && state.currentWork) {
    const res = await post("/api/collections/append-bib", { name: el.dataset.appendBib, work_ids: [state.currentWork.id] });
    if (res.detail) { say(res.detail, 9000); return; }
    say(res.added?.length ? `appended @${res.added[0]} to ${res.bib_file}`
      : `already in ${res.bib_file} as @${res.present?.[0]?.key ?? state.currentWork.citekey}`, 8000);
    renderDetail();
  }
  else if (el.dataset.appendixTo && state.currentWork) attachAppendix(el.dataset.appendixTo, { other_id: state.currentWork.id });
  else if (el.dataset.appendixOff && state.currentWork) detachAppendix(el.dataset.appendixOff);
  else if (el.dataset.appendixAdd) { const f = $("appendix-form"); f.hidden = !f.hidden; if (!f.hidden) $("appendix-link").focus(); }
  else if (el.dataset.appendixChoose) $("appendix-file").click();
  else if (el.closest(".choice")) {
    const choice = el.closest(".choice");
    if (event.target.dataset.inside) pickerInside(choice.dataset.folder);
    else pickerChoose(choice.dataset.folder, choice.dataset.create === "1");
  }
  else if (el.dataset.dl) takeDownloads(el.dataset.dl);
  else if (el.dataset.inbox) takeInbox();
  else if (el.dataset.pull) pullMarks(el.dataset.pull);
  else if (el.dataset.collAdd) openCollectionPicker([state.items[state.selected]?.work_id].filter(Boolean), $("collpicker"));
  else if (el.dataset.collOut) collect([state.items[state.selected]?.work_id].filter(Boolean), el.dataset.collOut, false);
  else if (el.dataset.collShow) {
    state.collection = el.dataset.collShow; state.collectionFilter = "all"; state.context = null; state.tag = null; state.view = "all";
    markSidebar(); search();
  }
  else if (el.closest(".opt")) collect(cpick.ids, el.closest(".opt").dataset.coll);
  else if (el.dataset.act === "cancel-new") renderDetail();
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
  else if (el.dataset.act === "notices-seen") changeWork("notices/seen", {}, "marked as seen; the paper stays flagged");
  else if (el.dataset.act === "confirm") changeWork("confirm", {}, "accepted as is");
  else if (el.dataset.act === "revert") changeWork("edit", { fields: {} }, "back to the automatic record");
  else if (el.dataset.citeStyle) setCiteStyle(el.dataset.citeStyle);
  else if (el.dataset.act === "copy-link" && state.currentWork) {
    copyText(workLink(state.currentWork.id, state.collection), "copied direct link to this paper");
  }
  else if (el.dataset.act === "merge" && state.currentWork) openMergePicker(state.currentWork, mergeInto);
  else if (el.dataset.act === "appendix-of" && state.currentWork) openAppendixPicker({ workId: state.currentWork.id }, attachAppendix);
  else if (el.dataset.act === "remove" && state.currentWork) {
    const hasFiles = (state.items[state.selected]?.locations?.length ?? 0) + state.currentExtras.length > 0;
    const msg = hasFiles
      ? `Remove @${state.currentWork.citekey} from refs and move its PDF${state.currentExtras.length ? " and appendices" : ""} to the macOS Trash?\n\nTo undo, drag the PDF back from the Trash: its notes and collections return with it.`
      : `Delete this stub (@${state.currentWork.citekey}) from refs?`;
    if (!confirm(msg)) return;
    const res = await post(`/api/work/${state.currentWork.id}/remove`, { trash_files: hasFiles });
    if (res.detail) { say(res.detail, 9000); return; }
    say(res.skipped.length
      ? `@${res.citekey} stays listed: ${res.skipped[0].path} was left in place (${res.skipped[0].why})`
      : `removed @${res.citekey}`, res.skipped.length ? 9000 : 7000);
    loadSidebar(); search();
  }
  else if (el.dataset.act) act(el.dataset.act);
  else if (el.dataset.tag) {
    state.tag = el.dataset.tag; state.context = null; state.collection = null; state.view = "all";
    markSidebar(); search();
  }
});
