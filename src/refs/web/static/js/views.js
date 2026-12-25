// The views that are not a list of papers, and the clicks of the Triage pages.

import { trashCopy } from "./actions.js";
import { follow, setAdding } from "./add.js";
import { $, post, say } from "./api.js";
import { batchAct } from "./batch.js";
import { collect, cpick } from "./collections.js";
import { renderDetail } from "./detail.js";
import { dlCount, showDownloads, takeDownloads, trashDownloads } from "./downloads.js";
import { pickerChoose, pickerInside } from "./folders.js";
import { openImportView, showImport } from "./importer.js";
import { showInbox, takeInbox } from "./inbox.js";
import { listToken, renderList, search, sortItems } from "./list.js";
import { openPopup } from "./menus.js";
import { pushHash } from "./router.js";
import { showSettings } from "./settings.js";
import { loadSidebar, markSidebar } from "./sidebar.js";
import { showSidebarPage } from "./sidebar_page.js";
import { state } from "./state.js";
import {
  safeCopies, showTriage, triageAcceptTicked, triageChoose, triageRename, triageRows, triageSkip, undoBatch,
} from "./triage.js";
import { handleUpdatesClick, showUpdates } from "./updates.js";
import { filterCollectionItems, handleWorkspaceAction } from "./workspace.js";

// --- module context (shared with settings.js, updates.js, importer.js, onboarding.js) ---

export const modCtx = {
  state,
  listToken: () => listToken,
  loadSidebar,
  markSidebar,
  search,
  follow,
  setAdding,
  openImport: (col) => openImportView(col, modCtx),
};

export const REVIEW_VIEWS = {
  triage: (token) => showTriage(token, null),
  review: (token) => showTriage(token, "review"),
  renames: (token) => showTriage(token, "rename"),
  copies: (token) => showTriage(token, "copies"),
  downloads: showDownloads,
  inbox: showInbox,
  updates: (token) => showUpdates(token, modCtx),
  import: (token) => showImport(token, modCtx),
  settings: (token) => showSettings(token, modCtx),
  sidebar: showSidebarPage,
};

$("list").addEventListener("change", (event) => {
  const path = event.target.dataset?.path;
  if (!path) return;
  event.target.checked ? state.picked.add(path) : state.picked.delete(path);
  dlCount();
});

$("list").addEventListener("click", (event) => reviewClick(event));
// The triage panel (in the details) has buttons of the list's kinds; they are
// handled here, before the details' own handlers.
$("detail").addEventListener("click", (event) => {
  if (!event.target.closest(".tripanel button, [data-tri-option], [data-tri-skip]")) return;
  event.stopPropagation();
  reviewClick(event);
}, true);
async function reviewClick(event) {
  const el = event.target.closest("button, #batchpicker .choice, #batchpicker .opt");
  if (!el) return;
  if (el.dataset.batch) { batchAct(el.dataset.batch); return; }
  if (el.dataset.popup) { openPopup(el.dataset.popup, el); return; }
  if (el.matches(".opt")) { collect(cpick.ids, el.dataset.coll); return; }
  if (el.matches(".choice")) {
    if (event.target.dataset.inside) pickerInside(el.dataset.folder);
    else pickerChoose(el.dataset.folder, el.dataset.create === "1");
    return;
  }
  if (el.dataset.cfilter) {
    state.collectionFilter = el.dataset.cfilter;
    state.raw = filterCollectionItems(state.collectionAll ?? [], state.collectionFilter);
    sortItems();
    state.selected = 0;
    pushHash(state, state.items[0]?.work_id ?? null);
    renderList(); renderDetail();
    return;
  }
  if (el.dataset.ws) {
    await handleWorkspaceAction(el.dataset.ws, state, modCtx);
    return;
  }
  if (state.view === "updates" && await handleUpdatesClick(el, modCtx)) return;
  const boxes = [...$("list").querySelectorAll("input[data-path]:not(:disabled)")];
  const tick = (filter, on) => boxes.filter(filter).forEach((box) => {
    box.checked = on; on ? state.picked.add(box.dataset.path) : state.picked.delete(box.dataset.path);
  });
  if (el.dataset.pick === "all") tick(() => true, true);
  else if (el.dataset.pick === "none") tick(() => true, false);
  else if (el.dataset.pickFolder) {
    const folder = el.dataset.pickFolder;
    const inFolder = (box) => box.dataset.path.slice(0, box.dataset.path.lastIndexOf("/")) === folder;
    tick(inFolder, !boxes.filter(inFolder).every((box) => box.checked));   // toggles the folder
  }
  else if (el.dataset.dlOthers) { state.dlOthers = !state.dlOthers; search(); return; }
  else if (el.dataset.inboxHad) { state.inboxHad = !state.inboxHad; search(); return; }
  else if (el.dataset.dlTrash) { event.preventDefault(); await trashDownloads(el.dataset.dlTrash); return; }
  else if (el.dataset.collDelete) {
    const name = el.dataset.collDelete;
    const answer = await post("/api/collections/delete", { name });
    if (answer.detail) { say(answer.detail, 8000); return; }
    state.collectionList = null;
    say(`Deleted #${answer.name}`);
    state.collection = null; state.view = "all";
    await loadSidebar(); markSidebar(); search();
    return;
  }
  else if (el.dataset.undo) await undoBatch(Number(el.dataset.undo));
  else if (el.dataset.reveal) post("/api/open", { path: el.dataset.reveal, reveal: true });
  else if (el.dataset.keep) {
    await post("/api/copies/keep", { hash: el.dataset.keep });
    say("Kept: these copies are on purpose (to undo, see Kept on purpose at the end of Copies)");
    loadSidebar(); search();
  }
  else if (el.dataset.applyCopies || el.dataset.applySafe) {
    const ids = el.dataset.applySafe
      ? safeCopies().map((i) => i.work_id)
      : [el.dataset.applyCopies];
    // One set: you looked at it, so its "trash?" go too. All safe sets: only "trash".
    const answer = await post("/api/copies/apply", { work_ids: ids, optional: !el.dataset.applySafe });
    if (answer.detail) { say(answer.detail, 9000); return; }
    const parts = [`Moved ${answer.trashed.length} ${answer.trashed.length === 1 ? "copy" : "copies"} to the Trash`];
    if (answer.renamed.length) parts.push(`renamed ${answer.renamed.length}`);
    if (answer.refused.length) parts.push(`${answer.refused.length} refused (${answer.refused[0].why})`);
    say(parts.join("; "), 9000);
    loadSidebar(); search();
  }
  else if (el.dataset.merge) {
    if (!confirm("Bring this copy's marks into the kept copy? Only the kept copy changes; refs keeps a copy of it as it was.")) return;
    const answer = await post(`/api/work/${el.dataset.work}/pull`, { path: el.dataset.merge, into: el.dataset.into });
    if (answer.detail) { say(answer.detail, 12000); return; }
    say(`Brought ${answer.added} marks into the kept copy; now it can go`, 9000);
    search();
  }
  else if (el.dataset.unkeep) {
    await post("/api/copies/unkeep", { hash: el.dataset.unkeep });
    say("Back in the list to review");
    loadSidebar(); search();
  }
  else if (el.dataset.trash) await trashCopy(el.dataset.trash);
  else if (el.dataset.triAccept) await triageAcceptTicked();
  else if (el.dataset.triRenameAll) await triageRename(triageRows().filter((r) => r.tkind === "rename"));
  else if (el.dataset.triSkip) triageSkip();
  else if (el.dataset.dl) { takeDownloads(el.dataset.dl); return; }
  else if (el.dataset.inbox) { takeInbox(); return; }
  else if (el.dataset.triOption) await triageChoose(Number(el.dataset.triOption));
  dlCount();
}
