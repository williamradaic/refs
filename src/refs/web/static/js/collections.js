// Projects and courses: adding papers to them, making and renaming them.

import { $, esc, post, say } from "./api.js";
import { search } from "./list.js";
import { loadSidebar } from "./sidebar.js";
import { state } from "./state.js";

// --- collections (collection.py) -------------------------------------------------------------
// A paper's courses and projects, under "Collections" in the detail pane:
// yours (× takes the paper out) and, dotted, the ones its folder stands for
// (they change only when the file moves). "add to…" (key #) opens a box over
// every collection: the newest term's courses first, then projects, then
// older courses; a new name makes a new collection. The same box takes in a
// whole selection.

state.collectionList = null;               // /api/collections, dropped after any change

export { collect, openAddTo as openCollectionPicker } from "./pickers.js";

export function collectionsHtml(item) {
  const own = new Set(item.own_collections ?? []);
  const chips = (item.collections ?? []).map((n) => own.has(n)
    ? `<span class="chip"><span class="tag" data-coll-show="${esc(n)}">#${esc(n)}</span>` +
      `<button class="act" data-coll-out="${esc(n)}" title="take it out of ${esc(n)}">×</button></span>`
    : `<span class="chip fixed" title="its PDF is in ${esc(n)}'s folder: moving the file changes this">` +
      `<span class="tag" data-coll-show="${esc(n)}">#${esc(n)}</span></span>`).join("");
  return `<div class="label">Collections</div><div class="chips">${chips}` +
    `<button class="act" data-coll-add="1" title="key: #">add to…</button></div>` +
    `<div class="picker" id="collpicker"></div>`;
}

// A new project or course, on the page (`refs project new` in the terminal):
// the "+ new" of the sidebar section it was opened from decides which.
// `prefill` starts the name ("219a/" for a new part). With `edit` (a
// collection from the sidebar), the same form changes that one's details.
export function renderNewCollection(kind = "project", prefill = "", edit = null) {
  ++state.detailToken;
  if (edit) kind = edit.kind;
  const course = kind === "course";
  const field = (name, label, hint = "", value = "") => `<label><span>${label}</span>
    <input name="${name}" placeholder="${esc(hint)}" value="${esc(value ?? "")}" autocomplete="off" spellcheck="false"></label>`;
  const tick = (name, label, on = false) => `<label><span></span><span class="tickline">
    <input type="checkbox" name="${name}"${on ? " checked" : ""}> ${label}</span></label>`;
  const kinds = `<label><span>kind</span><select name="kind">${["project", "course"].map((k) =>
    `<option${k === kind ? " selected" : ""}>${k}</option>`).join("")}</select></label>`;
  $("detail").innerHTML = `<h1>${edit ? `#${esc(edit.name)}` : `New ${kind}`}</h1>
    <p class="where">${edit ? `Its details. Its papers stay as they are; rename it from its menu (right-click it in the sidebar).`
      : `A set of papers, whichever folders their PDFs are in. A paper can be in
    any number of courses and projects; a / makes a part (${course ? "219a/public-economics" : "bets/lit"}).`}</p>
    <form class="edit" id="newcoll">
      ${edit ? `<input type="hidden" name="name" value="${esc(edit.name)}"><input type="hidden" name="edit" value="1">${kinds}`
             : `<input type="hidden" name="kind" value="${kind}">
      ${field("name", "name", course ? "220a, 219a/public-economics" : "bets, thesis", prefill)}`}
      ${course || edit ? field("term", "term", "2026-fall", edit?.term) : ""}
      ${field("folder", "folder", course ? "optional: phd/coursework/2026-fall/220a/readings"
                                         : "optional: phd/research/bets/readings", edit?.folder)}
      ${tick("make_folder", "make the folder")}
      ${tick("shared", "the folder is shared with coauthors", edit?.shared)}
      ${field("bib_file", ".bib", course ? "optional: a .bib for the course"
                                         : "optional: ~/phd/research/bets/overleaf/refs.bib", edit?.bib_file)}
      <div class="acts">
        <button class="act" type="submit">${edit ? "save" : "create"}</button>
        <button class="act" type="button" data-act="cancel-new">cancel</button>
      </div>
      <p class="bad" id="newcollbad"></p>
    </form>`;
  const first = $("newcoll").querySelector(edit ? "input[name=term], input[name=folder]" : "input[name=name]");
  first.focus();
  first.setSelectionRange?.(first.value.length, first.value.length);
}

export async function createCollection(form) {
  const f = new FormData(form), editing = f.has("edit");
  // Editing: an emptied field clears that detail (""); a new one leaves it out (null).
  const blank = editing ? "" : null;
  const body = { name: String(f.get("name") ?? "").trim(), kind: f.get("kind"),
                 term: String(f.get("term") ?? "").trim() || blank,
                 folder: String(f.get("folder") ?? "").trim() || blank,
                 bib_file: String(f.get("bib_file") ?? "").trim() || blank,
                 make_folder: f.has("make_folder"), shared: f.has("shared") };
  if (!body.name) { $("newcollbad").textContent = "give it a name"; return; }
  const answer = await post("/api/collections/new", body);
  if (answer.detail) { $("newcollbad").textContent = answer.detail; return; }
  state.collectionList = null;
  const where = answer.entry.folder && !answer.watched ? " (refs does not watch its folder)" : "";
  say(editing ? `saved #${answer.name}${where}` : `new ${answer.entry.kind} #${answer.name}${where}. Add papers with #`, 8000);
  state.collection = answer.name; state.context = null; state.tag = null; state.view = "all";
  await loadSidebar();
  search();
}
