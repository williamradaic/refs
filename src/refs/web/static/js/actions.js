// What a key or a button does to the selected paper.

import { follow } from "./adding.js";
import { $, post, say } from "./api.js";
import { copyCitations, preferredCitekey, retractedNote } from "./cite.js";
import { detailDone } from "./detail.js";
import { READ_ORDER } from "./detail_extras.js";
import { renderList, search, select, sortItems } from "./list.js";
import { askReread, trashCopy } from "./questions.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { aiName, aiPerPdf } from "./activity.js";
import { filterCollectionItems } from "./workspace.js";

// --- actions (shared by keys and buttons) -------------------------------------------

export function identify(path) {
  const name = path.split("/").pop();
  say(`adding ${name} …`, 0);
  follow(post("/api/identify", { path }), name);
}

export async function rereadPdfs({ workIds = [], paths = [], hasOverrides = false, label, keepId = null, skipped = 0 }) {
  const total = workIds.length + paths.length;
  if (!total) { say("none of the selected papers has a PDF on disk"); return; }
  const answer = await askReread({ total, edited: hasOverrides, skipped, dollars: total * 2 * aiPerPdf(), reader: aiName() });
  if (!answer) return;
  const what = label || (total === 1 ? "PDF" : `${total} PDFs`);
  say(`re-reading ${what} …`, 0);
  await follow(
    post("/api/reread", { work_ids: workIds, paths, clear_overrides: answer.clear }),
    what,
    { verb: "re-reading", keepId },
  );
}

export { trashCopy };

export async function act(name) {
  const item = state.items[state.selected];
  if (!item) return;
  const path = item.locations[0]?.path;
  if (name === "open" && path) window.open(`/file?path=${encodeURIComponent(path)}`, "_blank");
  if (name === "appendix") {
    await detailDone;
    if (state.currentExtras.length && state.currentWork?.id === item.work_id) {
      window.open(`/file?path=${encodeURIComponent(state.currentExtras[0].path)}`, "_blank");
    } else say("this paper has no appendix; add one under Appendices in the overview");
  }
  if (name === "preview" && path) post("/api/open", { path });
  if (name === "reveal" && path) post("/api/open", { path, reveal: true });
  if (name === "citekey" && item.citekey) {
    const pref = preferredCitekey(item);
    await navigator.clipboard.writeText(pref.key);
    say(pref.alias ? `copied ${pref.key} (from ${pref.file})` : `copied ${pref.key}`);
  }
  if (name === "bibtex" && $("detail").dataset.bibtex) {
    await navigator.clipboard.writeText($("detail").dataset.bibtex);
    say(`${retractedNote([item.work_id])}copied bibtex for ${item.citekey}`);
  }
  if (name === "cite" && item.work_id) await copyCitations({ work_ids: [item.work_id] });
  if ((name === "read" || name === "queue") && item.work_id) {
    const nextRead = READ_ORDER[(READ_ORDER.indexOf(item.read_status ?? "unread") + 1) % READ_ORDER.length];
    const done = name === "read"
      ? await post(`/api/work/${item.work_id}/read`, { status: nextRead, context: state.collection })
      : await post(`/api/work/${item.work_id}/queue`, { on: !item.queued, for_collection: !item.queued ? state.collection : null });
    if (done.detail) { say(done.detail); return; }
    const leftQueue = item.queued && !done.queued;
    Object.assign(item, done);
    if (name === "queue") say(done.queued ? `queued ${item.citekey}` : `${item.citekey} off the queue`);
    else say(`${item.citekey}: ${done.read_status}${leftQueue ? " (off queue)" : ""}`);
    loadSidebar();
    if ((state.view === "queue" && leftQueue)
        || (["unread", "reading", "skimmed", "read"].includes(state.view) && item.read_status !== state.view)) {
      search(); return;
    }
    if (state.collection && state.collectionAll) {
      state.raw = filterCollectionItems(state.collectionAll, state.collectionFilter);
      sortItems();
    }
    const keep = state.selected;
    renderList(); select(Math.min(keep, Math.max(0, state.items.length - 1)), false);
  }
}
