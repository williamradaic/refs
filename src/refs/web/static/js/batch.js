// Several papers ticked at once: the marks and the actions on all of them.

import { rereadPdfs } from "./actions.js";
import { $, post, say, sayBad } from "./api.js";
import { NOT_ANSWERING } from "./ask.js";
import { addedToBib } from "./cite.js";
import { drawKeys } from "./keys.js";
import { drawBar, search } from "./list.js";
import { collect, openAddTo } from "./pickers.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { openTag } from "./tags.js";
import { undoableChange } from "./undo.js";
import { count } from "./words.js";

// --- batch selection ------------------------------------------------------------------
// Marked rows (state.marked) get one set of actions, in the bar over the list (list.js topBar).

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
  drawBar();
  drawKeys();
}
export function clearMarks() { state.marked.clear(); paintMarks(); }

// The PDF an action takes for a paper: the copy in the library folder if there
// is one, else the one in the folder you are looking at, else its first.
export function primaryPath(item) {
  const locs = item.locations ?? [];
  const inLibrary = (l) => l.path === state.library || l.path.startsWith(state.library + "/");
  return (locs.find(inLibrary) ?? locs.find((l) => l.context === state.context) ?? locs[0])?.path ?? null;
}

export async function batchAct(name) {
  const items = [...state.marked.values()];
  if (name === "clear") { clearMarks(); return; }
  const ids = items.map((i) => i.work_id).filter(Boolean);
  if (name === "collect") { openAddTo(ids); return; }
  if (name === "tag") { openTag(ids); return; }
  if (name === "uncollect") { collect(ids, state.collection, false); return; }
  if (name === "append-bib" && state.collection) {
    const res = await post("/api/collections/append-bib", { name: state.collection, work_ids: ids });
    if (res.detail) { sayBad(res.detail); return; }
    say(addedToBib(res), 9000);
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
  if (name === "queue") {
    await changeEach((n) => [`Put ${n} on the queue.`, `putting ${n} on the queue`], "queue", { on: true, for_collection: state.collection });
  }
  if (name === "read") await markSelected("read");
}

export const markSelected = (status) => changeEach((n) => [`Marked ${n} ${status}.`, `marking ${n} ${status}`],
  "read", { status, context: state.collection });

// Run `worker` over `items` with at most `limit` in flight at once.
export async function runPool(items, limit, worker) {
  let cursor = 0;
  const runners = Array.from({ length: Math.min(Math.max(1, limit), items.length) }, async () => {
    while (cursor < items.length) {
      const i = cursor++;
      await worker(items[i], i);
    }
  });
  await Promise.all(runners);
}

// The same change to every selected paper; undone in one go. `words(n)`: what was done to
// "3 papers", as a sentence and for "Undo …".
async function changeEach(words, path, body) {
  const works = [...state.marked.values()].filter((i) => i.work_id), tokens = [];
  let n = 0, wrong = "";
  await runPool(works, 4, async (item) => {
    let done;
    try { done = await post(`/api/work/${item.work_id}/${path}`, body); }
    catch { wrong ||= NOT_ANSWERING; return; }
    if (done.detail) { wrong ||= done.detail; return; }
    n += 1;
    if (done.undo) tokens.push(done.undo);
    Object.assign(item, done);
  });
  const [said, what] = words(count(n, "paper"));
  const actions = tokens.length ? undoableChange(what, tokens) : [];
  if (wrong) sayBad(`${said} ${count(works.length - n, "paper")} could not be changed: ${wrong}`, actions);
  else say(said, 9000, { actions });
  loadSidebar(); search(state.items[state.selected]?.id ?? null);
}
