// Projects and courses: adding papers to them, making and renaming them.

import { $, esc, get, post, say, termRank } from "./api.js";
import { renderDetail } from "./detail.js";
import { search } from "./list.js";
import { loadSidebar, markSidebar, topName } from "./sidebar.js";
import { state } from "./state.js";

// --- collections (collection.py) -------------------------------------------------------------
// A paper's courses and projects, under "Collections" in the detail pane:
// yours (× takes the paper out) and, dotted, the ones its folder stands for
// (they change only when the file moves). "add to…" (key #) opens a box over
// every collection: the newest term's courses first, then projects, then
// older courses; a new name makes a new collection. The same box takes in a
// whole selection.

state.collectionList = null;               // /api/collections, dropped after any change
export let cpick = { ids: [], box: null, at: 0 };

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

export function collectionOrder(list) {
  const terms = list.filter((c) => c.kind === "course" && c.term).map((c) => c.term);
  const now = terms.sort((a, b) => termRank(b) - termRank(a))[0];
  // Hidden ones (or parts of a hidden one) last: still there, out of the way.
  const hidden = new Set(list.filter((c) => c.hidden).map((c) => c.name));
  const rank = (c) => (hidden.has(topName(c.name)) ? 3
    : c.kind === "course" && c.term === now ? 0 : c.kind === "course" ? 2 : 1);
  return [...list].sort((a, b) => rank(a) - rank(b)
    || (rank(a) === 2 ? termRank(b.term) - termRank(a.term) : 0) || a.name.localeCompare(b.name));
}

export async function openCollectionPicker(ids, box) {
  if (!box || !ids.length) return;
  cpick = { ids, box, at: 0 };
  const what = ids.length > 1 ? `${ids.length} papers` : "it";
  box.innerHTML = `<input class="pick" placeholder="put ${what} in: type a course or project (a new name makes one; 219a/topic for a part)" spellcheck="false" autocomplete="off">
    <div class="choices"><div class="where">loading …</div></div>`;
  const input = box.querySelector("input");
  input.focus();
  state.collectionList ??= (await get("/api/collections")).collections;
  input.addEventListener("input", () => { cpick.at = 0; drawCollectionPicker(); });
  input.addEventListener("keydown", (event) => {
    const choices = [...box.querySelectorAll(".opt")];
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      cpick.at = Math.max(0, Math.min(choices.length - 1, cpick.at + (event.key === "ArrowDown" ? 1 : -1)));
      drawCollectionPicker();
    } else if (event.key === "Enter" && choices[cpick.at]) {
      event.preventDefault();
      collect(cpick.ids, choices[cpick.at].dataset.coll);
    }
  });
  drawCollectionPicker();
}

const COLLECTION_NAME = /^[a-z0-9][a-z0-9._-]*(\/[a-z0-9][a-z0-9._-]*)*$/;

function drawCollectionPicker() {
  const box = cpick.box, input = box.querySelector("input");
  const typed = input.value.trim().replace(/^#/, "").toLowerCase();
  const words = typed.split(/\s+/).filter(Boolean);
  const hits = collectionOrder(state.collectionList)
    .filter((c) => words.every((w) => c.name.includes(w))).slice(0, 14);
  const rows = hits.map((c) => {
    const about = [c.kind === "course" ? (c.term ?? "course") : "project", c.shared ? "shared" : "",
                   `${c.works} ${c.works === 1 ? "paper" : "papers"}`].filter(Boolean).join(" · ");
    return `<div class="opt" data-coll="${esc(c.name)}"><span>#${esc(c.name)}</span><span class="badge">${esc(about)}</span></div>`;
  });
  // A name no collection has yet: offered last, so Enter on a near match
  // ("220" while 220a exists) never makes a new collection by accident.
  const fresh = typed.replace(/\s*\/\s*/g, "/").replace(/\s+/g, "-");
  if (fresh && COLLECTION_NAME.test(fresh) && !state.collectionList.some((c) => c.name === fresh)) {
    rows.push(`<div class="opt new" data-coll="${esc(fresh)}">+ new collection #${esc(fresh)}</div>`);
  }
  cpick.at = Math.min(cpick.at, Math.max(0, rows.length - 1));
  box.querySelector(".choices").innerHTML = rows.map((r, n) =>
    n === cpick.at ? r.replace('class="opt', 'class="opt at') : r).join("")
    || `<div class="where">letters, digits and - only; a / makes a part (219a/public-economics)</div>`;
}

// Put works into a collection (add) or take them out, then update the rows
// in place: no new search, so the list keeps its place.
export async function collect(ids, name, add = true) {
  if (!ids.length || !name) return;
  const answer = await post("/api/collections/change", { work_ids: ids, name, add });
  if (answer.detail) { say(answer.detail, 8000); return; }
  state.collectionList = null;
  for (const item of [...state.items, ...state.marked.values()]) {
    if (answer.works[item.work_id]) Object.assign(item, answer.works[item.work_id]);
  }
  const n = answer.changed.length, papers = n === 1 ? "1 paper" : `${n} papers`;
  const stays = !add && n < ids.length ? " (a paper in it by its folder stays in it)" : "";
  // A shared collection: the copies made for coauthors, or an offer to trash
  // the ones a paper taken out leaves behind (never without asking).
  const copied = answer.copied?.length ? `; copied ${answer.copied.length} into the shared folder` : "";
  const notCopied = answer.not_copied?.length ? `; ${answer.not_copied.length} not copied (${answer.not_copied[0].why})` : "";
  say(add ? (n ? `put ${papers} in #${answer.name}${copied}${notCopied}` : `already in #${answer.name}${copied}${notCopied}`)
          : (n ? `took ${papers} out of #${answer.name}${stays}` : `not taken out of #${answer.name}${stays}`), 8000);
  const left = answer.shared_copies ?? [];
  if (left.length && confirm(`#${answer.name} is shared with coauthors. Move ${left.length === 1 ? "its copy" : `the ${left.length} copies`} ` +
                             `in the shared folder to the Trash?\n\n${left.join("\n")}\n\nCoauthors would no longer see ${left.length === 1 ? "it" : "them"}.`)) {
    let trashed = 0;
    for (const path of left) {
      const done = await post("/api/trash", { path });
      if (!done.detail) trashed += 1;
      else say(`${path.split("/").pop()}: ${done.detail}`, 9000);
    }
    if (trashed) say(`moved ${trashed} shared ${trashed === 1 ? "copy" : "copies"} to the Trash`, 6000);
  }
  cpick.box?.replaceChildren();
  loadSidebar();
  // Taken out of the collection the list shows: it leaves the list.
  if (!add && state.collection && n) search(state.items[state.selected]?.id ?? null);
  else renderDetail();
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

// Show its folder or its .bib in the Finder (what: "folder" or "bib").
export async function openCollectionPlace(name, what) {
  const answer = await post("/api/collections/open", { name, what });
  if (answer.detail) say(answer.detail, 8000);
}

export async function renameCollection(c) {
  const typed = prompt(`Rename #${c.name} (its parts follow) to:`, c.name);
  if (typed == null || !typed.trim() || typed.trim() === c.name) return;
  const answer = await post("/api/collections/rename", { old: c.name, new: typed.trim() });
  if (answer.detail) { say(answer.detail, 8000); return; }
  state.collectionList = null;
  const stays = c.from_folders ? "; papers in it because of their folder keep the old name" : "";
  say(`renamed #${answer.old} to #${answer.name} (${answer.papers} papers)${stays}`, 9000);
  if (state.collection && (state.collection === answer.old || state.collection.startsWith(answer.old + "/"))) {
    state.collection = answer.name + state.collection.slice(answer.old.length);
  }
  await loadSidebar(); markSidebar(); search();
}

export async function deleteCollection(c) {
  const papers = c.works === 1 ? "1 paper" : `${c.works} papers`;
  if (!confirm(`Delete #${c.name}${c.name.includes("/") ? "" : " and its parts"}?\n\n` +
               `${c.works ? `Its ${papers} leave it but stay in the library` : "It has no papers"}` +
               `${c.from_folders ? " (papers in it because of their folder stay in it)" : ""}. ` +
               `Its details (term, folder, .bib) are forgotten; no file is touched.`)) return;
  const answer = await post("/api/collections/delete", { name: c.name });
  if (answer.detail) { say(answer.detail, 8000); return; }
  state.collectionList = null;
  say(`deleted #${answer.name} (${answer.papers} papers taken out)`, 8000);
  if (state.collection && (state.collection === answer.name || state.collection.startsWith(answer.name + "/"))) {
    state.collection = null; state.view = "all";
  }
  await loadSidebar(); markSidebar(); search();
}
