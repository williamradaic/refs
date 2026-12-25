// Context menus.

import { act, identify, rereadPdfs, trashCopy } from "./actions.js";
import { setAdding } from "./add.js";
import { $, copyBibtex, copyText, esc, get, post, saveRis, say } from "./api.js";
import { attachAppendix, detachAppendix, pullMarks, renameAppendix } from "./appendices.js";
import { batchAct, clearMarks, markRow, paintMarks, primaryPath } from "./batch.js";
import { CITE_STYLES, citeStyle, copyCitations, preferredCitekey, retractedNote } from "./cite.js";
import { collect, openCollectionPicker, renderNewCollection } from "./collections.js";
import {
  COLUMNS, DEFAULT_LAYOUT, applyLayout, layout, renderColumnMenu, saveLayout, setSort,
  visibleColumns,
} from "./columns.js";
import { detailDone, focusNote, showTab } from "./detail.js";
import { openAppendixPicker } from "./detail_extras.js";
import { openPicker } from "./folders.js";
import { authorsShort, renderList, search, select, sortItems } from "./list.js";
import { BAR, openBar } from "./menubar.js";
import { changeWork, showEditor } from "./record.js";
import {
  KEEP_SECTIONS, SORTS, SORT_CHOICES, drawSidebar, foldSection, groupOrder, hideCollections, hideSection,
  loadSidebar, markSidebar, pinCollections, saveSide, sectionTitle, sectionTops, stepIn, topName, tucked,
} from "./sidebar.js";
import { state } from "./state.js";
import { filterCollectionItems, handleWorkspaceAction } from "./workspace.js";

// --- context menus ----------------------------------------------------------------------
// Right-click anything that has actions of its own: a paper (or the selection),
// a course or project, a term, a sidebar section, a column header, a file, or
// a collection or tag in the detail pane. Each kind of thing has one builder
// (MENUS), which returns a title and its items; an item runs the same code as
// the button or key that does the same, and shows that key, so the menu also
// teaches the keys. "." (or ⇧F10) opens the highlighted paper's menu from the
// keyboard; ↑/↓ choose, Enter runs, Esc closes. In a text field, on selected
// text, or where nothing has a menu, the browser's own menu appears.

export const SEP = { sep: true };
export const ctx = { el: null, items: [], at: -1, anchor: null, bar: null };   // bar: the menu-bar menu that is open
export const barClosed = { name: null, at: 0 };   // so a click on an open menu's title closes it rather than reopening

function closeMenu() {
  ctx.el?.remove();
  ctx.anchor?.classList.remove("ctxon");
  if (ctx.bar) Object.assign(barClosed, { name: ctx.bar, at: performance.now() });
  Object.assign(ctx, { el: null, items: [], at: -1, anchor: null, bar: null });
}

// items: { label, key, run, off (true or the reason), danger } or SEP;
// false and null are skipped, so a builder can write `cond && {...}`.
export function openMenu(x, y, title, items, anchor = null, keyboard = false) {
  closeMenu();
  const list = [];
  for (const item of items) {
    if (!item || (item.sep && (!list.length || list[list.length - 1].sep))) continue;
    list.push(item);
  }
  while (list.at(-1)?.sep) list.pop();
  if (!list.length) return false;
  const el = document.createElement("div");
  el.className = "ctx";
  el.setAttribute("role", "menu");
  el.innerHTML = (title ? `<div class="ctxtitle" title="${esc(title)}">${esc(title)}</div>` : "") +
    list.map((item, n) => item.sep ? `<hr>` :
      `<div class="ctxitem${item.danger ? " danger" : ""}${item.off ? " off" : ""}" role="menuitem" data-n="${n}"${
        typeof item.off === "string" ? ` title="${esc(item.off)}"` : ""}><span>${esc(item.label)}</span>${
        item.key ? `<kbd>${esc(item.key)}</kbd>` : ""}</div>`).join("");
  document.body.appendChild(el);
  // Keep it inside the window: open to the left of, or above, the pointer when there is no room.
  const box = el.getBoundingClientRect();
  el.style.left = `${Math.max(4, x + box.width > innerWidth - 4 ? x - box.width : x)}px`;
  el.style.top = `${Math.max(4, y + box.height > innerHeight - 4 ? innerHeight - 4 - box.height : y)}px`;
  anchor?.classList.add("ctxon");
  Object.assign(ctx, { el, items: list, at: -1, anchor });
  if (keyboard) moveMenu(1);
  return true;
}

function moveMenu(step) {
  const usable = ctx.items.map((item, n) => (item.sep || item.off ? -1 : n)).filter((n) => n >= 0);
  if (!usable.length) return;
  const at = usable.indexOf(ctx.at);
  ctx.at = usable[at < 0 ? (step > 0 ? 0 : usable.length - 1) : (at + step + usable.length) % usable.length];
  for (const row of ctx.el.querySelectorAll(".ctxitem")) row.classList.toggle("at", Number(row.dataset.n) === ctx.at);
}

// Run an item now, inside the click or key press (the clipboard needs that).
function runMenu(n) {
  const item = ctx.items[n];
  if (!item || item.sep || item.off) return;
  closeMenu();
  try {
    Promise.resolve(item.run()).catch((error) => say(String(error?.message ?? error), 8000));
  } catch (error) { say(String(error?.message ?? error), 8000); }
}

// A short name for a paper, for a menu's title.
function workTitle(item) {
  const who = item.authors?.length ? `${authorsShort(item.authors)} (${item.year ?? "n.d."}) ` : "";
  return who + (item.title ?? item.locations[0]?.path.split("/").pop() ?? "");
}

// One menu entry per citation style; `c` is the one last used.
const citeItems = (which, label, keyed = true) => Object.entries(CITE_STYLES).map(([style, name]) => ({
  label: `${label}: ${name}`, key: keyed && style === citeStyle ? "c" : undefined, run: () => copyCitations(which, style) }));

// A paper's menu: what its buttons and keys do. When rows are selected for a
// batch and this one is not among them, the menu is still about this paper
// (the selection stays); the pickers then open where the batch's do.
export function rowMenu(row) {
  const i = Number(row.dataset.i), item = state.items[i];
  if (!item) return null;
  if (state.marked.has(item.id)) return batchMenu();
  const ready = state.selected === i ? detailDone : select(i, false);
  const w = item.work_id, has = item.locations.length > 0, marks = state.marked.size > 0;
  const path = item.locations[0]?.path;
  const here = state.collection && (item.own_collections ?? []).some((n) => n === state.collection
    || n.startsWith(state.collection + "/"));
  const after = (fn) => async () => { await ready; fn(); };
  return { title: workTitle(item), items: [
    has && { label: "open", key: "⏎", run: () => act("open") },
    has && { label: "open in Preview", key: "p", run: () => act("preview") },
    has && { label: "show in Finder", key: "f", run: () => act("reveal") },
    item.has_appendix && { label: "open the appendix", key: "A", run: after(() => act("appendix")) },
    has && !item.status && { label: "identify it now", run: () => identify(path) },
    SEP,
    w && { label: item.queued ? "take off the queue" : "put on the queue", key: "q", run: () => act("queue") },
    w && { label: "cycle read status", key: "r", run: () => act("read") },
    w && item.read_status !== "reading" && { label: "mark reading", run: () => setRead(item, "reading") },
    w && item.read_status !== "skimmed" && { label: "mark skimmed", run: () => setRead(item, "skimmed") },
    w && item.read_status !== "read" && { label: "mark read", run: () => setRead(item, "read") },
    SEP,
    item.citekey && { label: `copy ${preferredCitekey(item).key}`, key: "y", run: () => act("citekey") },
    item.citekey && { label: "copy \\cite{…}", run: () => {
      const pref = preferredCitekey(item);
      copyText(`\\cite{${pref.key}}`, `copied \\cite{${pref.key}}`);
    } },
    w && { label: "copy BibTeX", key: "b", run: () => copyBibtex([w], retractedNote([w])) },
    ...(w ? citeItems({ work_ids: [w] }, "copy citation") : []),
    w && { label: "save as RIS file", run: () => saveRis({ work_ids: [w] }) },
    SEP,
    w && { label: "add to collection…", key: "#",
           run: after(() => openCollectionPicker([w], marks ? $("batchpicker") : $("collpicker"))) },
    here && { label: `take out of #${state.collection}`, run: () => collect([w], state.collection, false) },
    has && { label: "file to…", key: "F", run: after(() => openPicker([path], "move", marks ? $("batchpicker") : null)) },
    has && { label: "copy to…", key: "C", run: after(() => openPicker([path], "copy", marks ? $("batchpicker") : null)) },
    SEP,
    w && !marks && { label: "write a note", key: "n", run: after(focusNote) },
    w && !marks && { label: "edit the record", run: after(showEditor) },
    w && !marks && { label: "add an appendix…", run: after(() => {
      showTab(1); $("appendix-form").hidden = false; $("appendix-link").focus(); }) },
    has && !marks && { label: "this is an appendix of…", run: after(() => {
      openAppendixPicker(w ? { workId: w } : { path }, attachAppendix); }) },
    has && (w || item.status) && { label: "re-read PDF", run: after(() => {
      const hasOverrides = Boolean(state.currentWork?.id === w && state.currentWork?.user?.overrides && Object.keys(state.currentWork.user.overrides).length);
      rereadPdfs(w
        ? { workIds: [w], hasOverrides, label: item.citekey ?? path.split("/").pop(), keepId: item.id }
        : { paths: [path], label: path.split("/").pop(), keepId: item.id });
    }) },
    w && !marks && ["needs-review", "extracted", "imported"].includes(item.status)
      && { label: "accept the record as is", run: after(() => changeWork("confirm", {}, "accepted as is")) },
    SEP,
    { label: marks ? "add to the selection" : "select", key: "x", run: () => { markRow(i, true); paintMarks(); } },
  ] };
}

export async function setRead(item, status) {
  const done = await post(`/api/work/${item.work_id}/read`, { status, context: state.collection });
  if (done.detail) { say(done.detail); return; }
  Object.assign(item, done);
  say(`${item.citekey}: ${status}`);
  loadSidebar();
  if (["unread", "reading", "skimmed", "read"].includes(state.view)) { search(item.id); return; }
  if (state.collection && state.collectionAll) {
    state.raw = filterCollectionItems(state.collectionAll, state.collectionFilter);
    sortItems();
  }
  const keep = state.selected;
  renderList(); select(Math.min(keep, Math.max(0, state.items.length - 1)), false);
}

// The selection's menu: the batch buttons, plus copying.
export function batchMenu() {
  const items = [...state.marked.values()];
  const ids = items.map((i) => i.work_id).filter(Boolean);
  const keys = items.map((i) => i.citekey).filter(Boolean);
  const none = !items.some(primaryPath) && "none of them has a PDF yet";
  return { title: `${items.length} selected`, items: [
    { label: "file to…", key: "F", off: none, run: () => batchAct("move") },
    { label: "copy to…", key: "C", off: none, run: () => batchAct("copy") },
    { label: "add to collection…", key: "#", run: () => batchAct("collect") },
    state.collection && { label: `take out of #${state.collection}`, run: () => batchAct("uncollect") },
    SEP,
    { label: "queue all", run: () => batchAct("queue") },
    { label: "mark all read", run: () => batchAct("read") },
    { label: "re-read PDFs…", off: none, run: () => batchAct("reread") },
    SEP,
    keys.length && { label: "copy citekeys", run: () => copyText(keys.join(", "), `copied ${keys.length} citekeys`) },
    keys.length && { label: "copy \\cite{…}", run: () => copyText(`\\cite{${keys.join(", ")}}`, `copied \\cite with ${keys.length} keys`) },
    ids.length && { label: "copy BibTeX", run: () => copyBibtex(ids, retractedNote(ids)) },
    ...(ids.length ? citeItems({ work_ids: ids }, "copy citations") : []),
    ids.length && { label: "save as RIS file", run: () => saveRis({ work_ids: ids }) },
    SEP,
    { label: "clear the selection", key: "esc", run: clearMarks },
  ] };
}

export function showCollection(name) {
  state.collection = name; state.context = null; state.tag = null; state.view = "all";
  markSidebar(); search();
}

// A course's or project's menu (and a part's).
function collectionMenu(el) {
  const name = el.dataset.collection, c = state.collectionInfo?.[name];
  if (!c) return null;
  const top = !name.includes("/");
  // Moving: among the pins when opened on a pin, else among the projects.
  const group = el.dataset.drag ?? (top && c.kind !== "course" ? "project" : null);
  const shown = group ? groupOrder(group).filter((n) => group === "pinned" || state.showHidden.project
    || !tucked(state.collectionInfo[n] ?? {}, "project")) : [];
  const at = shown.indexOf(name);
  const folderOnly = c.implicit && "its papers are in it because of their folder: rename or move the folder instead";
  return { title: `#${name}`, items: [
    { label: "show its papers", run: () => showCollection(name) },
    { label: "new part…", run: () => renderNewCollection(state.collectionInfo[topName(name)]?.kind ?? c.kind, name + "/") },
    SEP,
    { label: `copy BibTeX (${c.works} ${c.works === 1 ? "paper" : "papers"})`, off: !c.works,
      run: () => copyText(get(`/api/collections/bibtex?name=${encodeURIComponent(name)}`).then((d) => d.bibtex ?? ""),
                          `copied BibTeX for #${name}'s ${c.works} papers`) },
    ...(c.works ? citeItems({ name }, "copy reference list", false) : []),
    c.works && { label: "save as RIS file", run: () => saveRis({ name }) },
    { label: `copy #${name}`, run: () => copyText(`#${name}`, `copied #${name}`) },
    SEP,
    c.folder && { label: "show its folder in Finder", run: () => openCollectionPlace(name, "folder") },
    c.bib_file && { label: "show its .bib in Finder", run: () => openCollectionPlace(name, "bib") },
    SEP,
    { label: c.pinned ? "unpin" : "pin to the top", run: () => pinCollections([name], !c.pinned) },
    group && { label: "move up", off: at <= 0, run: () => stepIn(group, name, "up") },
    group && { label: "move down", off: at < 0 || at >= shown.length - 1, run: () => stepIn(group, name, "down") },
    group && { label: "move to the top", off: at <= 0, run: () => stepIn(group, name, "top") },
    { label: c.hidden ? "show in the sidebar" : "hide from the sidebar", run: () => hideCollections([name], !c.hidden) },
    SEP,
    { label: "edit details…", run: () => renderNewCollection(c.kind, "", c) },
    { label: "rename…", off: folderOnly, run: () => renameCollection(c) },
    { label: "delete…", danger: true, off: folderOnly, run: () => deleteCollection(c) },
  ] };
}

async function openCollectionPlace(name, what) {
  const answer = await post("/api/collections/open", { name, what });
  if (answer.detail) say(answer.detail, 8000);
}

async function renameCollection(c) {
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

async function deleteCollection(c) {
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

// A term heading: hide or show all its courses at once.
function termMenu(el) {
  const term = el.dataset.term || null;
  const courses = (state.sidebar?.collections ?? [])
    .filter((c) => !c.name.includes("/") && c.kind === "course" && (c.term ?? null) === term);
  const shown = courses.filter((c) => !c.hidden).map((c) => c.name);
  const hidden = courses.filter((c) => c.hidden).map((c) => c.name);
  const n = (k) => `${k} ${k === 1 ? "course" : "courses"}`;
  return { title: term ?? "no term", items: [
    shown.length && { label: `hide its ${n(shown.length)}`, run: () => hideCollections(shown) },
    hidden.length && { label: `show its ${n(hidden.length)} hidden`, run: () => hideCollections(hidden, false) },
  ] };
}

// A sidebar section's options (its heading; for Projects and Courses also
// their "N hidden" line and "+ new"): sort, fold, hide, and what it lists.
function sectionMenu(el) {
  const key = el.dataset.section ?? el.dataset.showHidden ?? el.dataset.newcoll;
  const kind = key === "project" || key === "course" ? key : null;
  const pick = (on, label) => `${on ? "✓" : " "} ${label}`;
  const tops = kind ? sectionTops(kind) : [];
  const away = tops.filter((c) => tucked(c, kind)).length;
  const hidden = tops.filter((c) => c.hidden).map((c) => c.name);
  const pinned = key === "pinned" ? Object.values(state.collectionInfo).filter((c) => c.pinned).map((c) => c.name) : [];
  return { title: sectionTitle(key), items: [
    kind && { label: `new ${kind}…`, run: () => renderNewCollection(kind) },
    SEP,
    // Sort: a choice of orders, the current one ticked.
    ...(SORT_CHOICES[key] ?? []).map((mode) => ({ label: pick(state.side.sort[key] === mode, `sort ${SORTS[mode]}`),
      run: () => { state.side.sort[key] = mode; saveSide(); } })),
    SEP,
    kind && { label: pick(state.side.empty[kind], "hide empty ones"), run: () => {
      state.side.empty[kind] = !state.side.empty[kind]; saveSide(); } },
    key === "review" && { label: pick(state.side.quiet, "only what needs a decision"), run: () => {
      state.side.quiet = !state.side.quiet; saveSide(); } },
    kind && away && { label: state.showHidden[kind] ? `fold the ${away} hidden` : `show the ${away} hidden`,
      run: () => { state.showHidden[kind] = !state.showHidden[kind]; drawSidebar(); } },
    hidden.length && { label: `bring all ${hidden.length} hidden back`, run: () => hideCollections(hidden, false) },
    pinned.length && { label: `unpin all ${pinned.length}`, run: () => pinCollections(pinned, false) },
    SEP,
    { label: state.side.folded[key] ? "unfold" : "fold", run: () => foldSection(key) },
    !KEEP_SECTIONS.has(key) && { label: "hide this section", run: () => hideSection(key) },
    state.side.hidden.length && { label: `show the ${state.side.hidden.length} hidden ${state.side.hidden.length === 1 ? "section" : "sections"}`,
      run: () => { state.side.hidden = []; saveSide(); } },
    { label: "manage the sidebar…", run: showSidebarView },
  ] };
}

function showSidebarView() {
  state.collection = null; state.context = null; state.tag = null; state.view = "sidebar";
  markSidebar(); search();
}

// A column header: sort, hide, sizes.
function columnMenu(el) {
  const id = el.dataset.col, column = COLUMNS[id];
  const sorted = layout.sort?.col === id ? layout.sort.dir : null;
  return { title: column.label || column.name, items: [
    { label: "sort ascending", off: sorted === "asc", run: () => setSort({ col: id, dir: "asc" }) },
    { label: "sort descending", off: sorted === "desc", run: () => setSort({ col: id, dir: "desc" }) },
    layout.sort && { label: "default order", run: () => setSort(null) },
    SEP,
    { label: "hide this column", off: visibleColumns().length === 1, run: () => {
      layout.hidden = [...layout.hidden, id];
      if (layout.sort?.col === id) layout.sort = null;
      saveLayout(); applyLayout(); sortItems(); renderList(); } },
    { label: "columns…", run: () => { renderColumnMenu(); $("colmenu").hidden = false; } },
    layout.widths[id] != null && { label: "reset its width", run: () => {
      delete layout.widths[id]; saveLayout(); applyLayout(); } },
    { label: "reset all columns", run: () => {
      Object.assign(layout, { order: [...DEFAULT_LAYOUT.order], hidden: [...DEFAULT_LAYOUT.hidden], widths: {}, sort: null });
      saveLayout(); applyLayout(); sortItems(); renderList(); } },
  ] };
}

// One PDF of the paper in the detail pane.
function fileMenu(el) {
  const path = el.dataset.path, item = state.items[state.selected];
  const several = (item?.locations.length ?? 0) > 1;
  const name = path.split("/").pop();
  const extra = state.currentExtras.find((x) => x.path === path);
  return { title: name, items: [
    { label: "open", run: () => window.open(`/file?path=${encodeURIComponent(path)}`, "_blank") },
    { label: "open in Preview", run: () => post("/api/open", { path }) },
    { label: "show in Finder", run: () => post("/api/open", { path, reveal: true }) },
    SEP,
    { label: "file to…", run: () => openPicker([path], "move") },
    { label: "copy to…", run: () => openPicker([path], "copy") },
    extra && { label: "call it something else…", run: () => renameAppendix(extra) },
    extra && { label: "not an appendix of this paper", run: () => detachAppendix(path) },
    !extra && several && item?.work_id && { label: "this file is the paper's appendix",
      run: () => attachAppendix(item.work_id, { path }) },
    el.querySelector("[data-pull]") && { label: "bring its marks into the library copy", run: () => pullMarks(path) },
    SEP,
    { label: "copy the file name", run: () => copyText(name, `copied ${name}`) },
    SEP,
    { label: "move this copy to the Trash…", danger: true,
      off: (extra ? state.currentExtras.filter((x) => x.hash === extra.hash).length < 2 : !several) && "the only copy: refs never trashes the last one", run: () => trashCopy(path) },
  ] };
}

// A collection chip in the detail pane.
function chipMenu(el) {
  const name = el.dataset.collShow, own = el.closest(".chip")?.querySelector("[data-coll-out]");
  const w = state.items[state.selected]?.work_id;
  return { title: `#${name}`, items: [
    { label: "show its papers", run: () => showCollection(name) },
    w && { label: "take this paper out", off: !own && "it is in it because of its folder", run: () => collect([w], name, false) },
  ] };
}

// A tag in the detail pane (or a field in the sidebar).
function tagMenu(el) {
  const tag = el.dataset.tag, term = `tag:${tag.replace(/\s+/g, "-")}`;
  return { title: tag, items: [
    { label: "show papers with this tag", run: () => {
      state.tag = tag; state.context = null; state.collection = null; state.view = "all"; markSidebar(); search(); } },
    { label: "add to the search", run: () => {
      state.query = [state.query, term].filter(Boolean).join(" "); setAdding(false); search(); } },
  ] };
}

// Most specific first: a file inside the detail pane before the pane, etc.
const MENUS = [
  ["#detail .loc[data-path]", fileMenu],
  ["#detail [data-coll-show]", chipMenu],
  ["#detail [data-tag], #side .nav[data-tag]", tagMenu],
  ["#list .hc[data-col]", columnMenu],
  ["#list .row[data-i]", rowMenu],
  ["#side .nav[data-collection]", collectionMenu],
  ["#side .group[data-term]", termMenu],
  ["#side [data-section], #side [data-show-hidden], #side [data-newcoll]", sectionMenu],
];

document.addEventListener("contextmenu", (event) => {
  closeMenu();
  const target = event.target;
  if (!(target instanceof Element) || $("onboard") || $("help").open) return;
  if (target.closest("input, textarea, select, [contenteditable]")) return;       // the browser's: paste, spelling
  const selection = getSelection();
  if (selection && !selection.isCollapsed && selection.containsNode(target, true)) return;   // copy what you selected
  for (const [selector, build] of MENUS) {
    const el = target.closest(selector);
    if (!el) continue;
    const menu = build(el);
    const anchor = el.closest(".nav, .row, .hc, .loc, .group, .label, .tag") ?? el;
    if (menu && openMenu(event.clientX, event.clientY, menu.title, menu.items, anchor)) event.preventDefault();
    return;
  }
});

// The highlighted paper's menu from the keyboard, under its row.
export function rowMenuFromKeys() {
  const row = $("list").querySelector(".row.sel");
  if (!row) return;
  const menu = rowMenu(row), box = row.getBoundingClientRect();
  if (menu) openMenu(box.left + 40, box.bottom, menu.title, menu.items, row, true);
}

// While a menu is open it has the keyboard: ↑/↓ (or j/k) choose, Enter runs,
// Esc closes; any other key closes it and does what it always does.
window.addEventListener("keydown", (event) => {
  if (!ctx.el) return;
  const moves = { ArrowDown: 1, j: 1, ArrowUp: -1, k: -1 };
  const sideways = { ArrowLeft: -1, h: -1, ArrowRight: 1, l: 1 };
  if (ctx.bar && event.key in sideways) {
    const names = Object.keys(BAR);
    openBar(names[(names.indexOf(ctx.bar) + sideways[event.key] + names.length) % names.length], true);
  }
  else if (event.key in moves) moveMenu(moves[event.key]);
  else if (event.key === "Enter" || event.key === " ") runMenu(ctx.at);
  else if (event.key === "Escape") closeMenu();
  else { closeMenu(); return; }
  event.preventDefault();
  event.stopPropagation();
}, true);
window.addEventListener("mousedown", (event) => { if (ctx.el && !ctx.el.contains(event.target)) closeMenu(); }, true);
window.addEventListener("wheel", (event) => { if (ctx.el && !ctx.el.contains(event.target)) closeMenu(); }, { capture: true, passive: true });
window.addEventListener("blur", closeMenu);
window.addEventListener("resize", closeMenu);
document.addEventListener("mousemove", (event) => {
  const row = ctx.el && event.target.closest?.(".ctxitem:not(.off)");
  if (row && Number(row.dataset.n) !== ctx.at) {
    ctx.at = Number(row.dataset.n);
    for (const r of ctx.el.querySelectorAll(".ctxitem")) r.classList.toggle("at", r === row);
  }
});
document.addEventListener("click", (event) => {
  const row = ctx.el && event.target.closest?.(".ctxitem");
  if (!row) return;
  event.stopPropagation();          // the page's own click handlers (which close the columns menu) stay out
  runMenu(Number(row.dataset.n));
}, true);

// The buttons over a list that open a menu: Export, and the citation styles of Cite all.
export function openPopup(name, button) {
  const ids = state.items.map((i) => i.work_id).filter(Boolean), c = state.collection;
  const which = c && !state.query ? { name: c } : { work_ids: ids };
  const info = state.collectionInfo?.[c] ?? {};
  const items = name === "cite" ? citeItems(which, "Copy as", false) : [
    { label: "Copy BibTeX", run: () => handleWorkspaceAction("bibtex", state, {}) },
    info.bib_file && { label: `Add to ${info.bib_file.split("/").pop()}`, run: () => handleWorkspaceAction("append-bib", state, {}) },
    { label: "Save as RIS file", run: () => saveRis(which) },
  ];
  const box = button.getBoundingClientRect();
  openMenu(box.left, box.bottom + 4, null, items, button);
}
