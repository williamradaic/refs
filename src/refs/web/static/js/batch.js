// Several papers ticked at once: the marks and the actions on all of them.

import { rereadPdfs } from "./actions.js";
import { $, esc, post, say } from "./api.js";
import { collect, openCollectionPicker } from "./collections.js";
import { renderDetail } from "./detail.js";
import { openPicker } from "./folders.js";
import { drawKeys } from "./keys.js";
import { authorsShort, search } from "./list.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";

// --- batch selection ------------------------------------------------------------------
// Marked rows (state.marked) get one set of actions in the detail pane: file
// to… / copy to… a folder (a new one too), queue, mark read.

export function markRow(i, on) {
  const item = state.items[i];
  if (!item) return;
  if (on ?? !state.marked.has(item.id)) state.marked.set(item.id, item);
  else state.marked.delete(item.id);
}
export function paintMarks() {
  for (const row of $("list").querySelectorAll(".row")) {
    row.classList.toggle("mk", state.marked.has(state.items[Number(row.dataset.i)]?.id));
  }
  renderDetail();
  drawKeys();
}
export function clearMarks() { state.marked.clear(); paintMarks(); }

// The PDF a batch action moves for each paper: the copy in the quick-add folder
// if there is one (the usual "file it from the dump"), else the one in the
// course or project you are looking at, else its first.
export function primaryPath(item) {
  const locs = item.locations ?? [];
  const inDump = (l) => l.path === state.dump || l.path.startsWith(state.dump + "/");
  return (locs.find(inDump) ?? locs.find((l) => l.context === state.context) ?? locs[0])?.path ?? null;
}

export function renderBatch() {
  const items = [...state.marked.values()];
  const withPdf = items.filter(primaryPath);
  const colBib = state.collection && state.collectionInfo?.[state.collection]?.bib_file;
  let html = `<h1>${items.length} selected</h1>
    <p class="where">⌘-click or <kbd>x</kbd> adds or removes a row, ⇧-click a range, <kbd>esc</kbd> clears.
    The selection stays while you search, so you can gather papers from several searches.</p>
    <div class="acts" style="margin-top:6px">
      <button class="act" data-batch="collect">add to collection…</button>
      ${state.collection ? `<button class="act" data-batch="uncollect">take out of #${esc(state.collection)}</button>` : ""}
      ${colBib ? `<button class="act" data-batch="append-bib">append to #${esc(state.collection)} .bib</button>` : ""}
      <button class="act" data-batch="queue">queue all</button>
      <button class="act" data-batch="read">mark read</button>
      <button class="act" data-batch="reread" ${withPdf.length ? "" : "disabled"}
        title="Re-scan selected PDFs with the AI and refresh registry metadata">re-read pdfs${withPdf.length && withPdf.length < items.length ? ` (${withPdf.length})` : ""}</button>
      <button class="act" data-batch="clear">clear</button>
    </div><div class="picker" id="batchpicker"></div>`;
  html += `<div class="label">Selected</div>`;
  for (const item of items) {
    const path = primaryPath(item);
    const who = item.authors?.length ? `${authorsShort(item.authors)} (${item.year ?? "n.d."}) ` : "";
    html += `<div class="loc"><div>${esc(who + (item.title ?? path?.split("/").pop() ?? ""))}</div>
      <div class="path">${esc(item.collections?.length ? item.collections.map((c) => "#" + c).join(" ") : (path ? "in library" : "no pdf"))}</div></div>`;
  }
  $("detail").innerHTML = html;
  $("detail").dataset.bibtex = "";
  state.currentWork = null;
}

export async function batchAct(name) {
  const items = [...state.marked.values()];
  if (name === "clear") { clearMarks(); return; }
  if (name === "move" || name === "copy") {
    const paths = items.map(primaryPath).filter(Boolean);
    if (paths.length) openPicker(paths, name, $("batchpicker"));
    return;
  }
  const ids = items.map((i) => i.work_id).filter(Boolean);
  if (name === "collect") { openCollectionPicker(ids, $("batchpicker")); return; }
  if (name === "uncollect") { collect(ids, state.collection, false); return; }
  if (name === "append-bib" && state.collection) {
    const res = await post("/api/collections/append-bib", { name: state.collection, work_ids: ids });
    if (res.detail) { say(res.detail, 9000); return; }
    say(`appended ${res.added?.length ?? 0} entries to ${res.bib_file} (${res.present?.length ?? 0} already present)`, 9000);
    return;
  }
  if (name === "reread") {
    const withPdf = items.filter(primaryPath);
    const workIds = withPdf.map((i) => i.work_id).filter(Boolean);
    const paths = withPdf.filter((i) => !i.work_id).map(primaryPath).filter(Boolean);
    const total = workIds.length + paths.length;
    const label = total === 1
      ? (withPdf[0].citekey ?? primaryPath(withPdf[0]).split("/").pop())
      : `${total} PDFs`;
    await rereadPdfs({ workIds, paths, label, skipped: items.length - total });
    return;
  }
  const works = items.filter((i) => i.work_id);
  for (const item of works) {
    const done = name === "queue"
      ? await post(`/api/work/${item.work_id}/queue`, { on: true, for_collection: state.collection })
      : await post(`/api/work/${item.work_id}/read`, { status: "read", context: state.collection });
    if (!done.detail) Object.assign(item, done);
  }
  say(`${name === "queue" ? "queued" : "marked read"}: ${works.length} papers`);
  loadSidebar(); search(state.items[state.selected]?.id ?? null);
}
