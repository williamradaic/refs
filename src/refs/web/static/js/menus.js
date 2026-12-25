// What is in every menu: the menu bar, the right-click menus, and the Cite and
// Export buttons. js/menu.js draws and steers them.
//
// Every action has one home in the bar and shows its key there, and an item
// that has a key runs what the key runs. Right-click anything that has actions
// of its own: a paper (or the selection), a course or project, a term, a
// sidebar heading, a column heading, a file, or a project or tag in the
// details. In a text field, on selected text, or where nothing has a menu, the
// browser's own menu appears.

import { act, identify, removePapers, rereadPdfs, setRead, trashCopy } from "./actions.js";
import { $, copyBibtex, copyText, get, post, saveRis, saveText, say } from "./api.js";
import { attachAppendix, detachAppendix, pullMarks, renameAppendix } from "./appendices.js";
import { batchAct, clearMarks, markRow, paintMarks } from "./batch.js";
import { CITE_STYLES, citeStyle, copyCitations, preferredCitekey, retractedNote } from "./cite.js";
import {
  collect, deleteCollection, openCollectionPicker, openCollectionPlace, renameCollection, renderNewCollection,
} from "./collections.js";
import {
  COLUMNS, applyLayout, layout, resetColumns, saveLayout, setSort, toggleColumn, visibleColumns,
} from "./columns.js";
import { detailDone, detailTab, focusNote, showTab } from "./detail.js";
import { openAppendixPicker } from "./detail_extras.js";
import { openPicker } from "./folders.js";
import { ICONS } from "./icons.js";
import { search, select } from "./list.js";
import { SEP, closeMenu, dragFrom, menuOpen, menuOwner, openMenu, toggleMenu } from "./menu.js";
import { panelShows, revealDetails, togglePanel } from "./panels.js";
import { openPicker as openLook } from "./projects.js";
import { changeWork, showEditor } from "./record.js";
import { openFilters, openShortcuts } from "./shortcuts.js";
import {
  SORTS, SORT_CHOICES, drawSidebar, foldSection, groupOrder, hideCollections, loadSidebar, markSidebar,
  pinCollections, saveSide, sectionTitle, sectionTops, stepIn, topName, tucked,
} from "./sidebar.js";
import { state } from "./state.js";
import { appendAllToBib } from "./workspace.js";

const papers = (n) => `${n.toLocaleString()} ${n === 1 ? "paper" : "papers"}`;
// Press a key for you: the menu item and its key can then never differ.
const pressKey = (key, extra = {}) => document.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, ...extra }));
const press = (key, extra) => () => pressKey(key, extra);
const STATUSES = ["unread", "reading", "skimmed", "read"];
const capital = (text) => text[0].toUpperCase() + text.slice(1);

function goTo(view) {
  Object.assign(state, { context: null, tag: null, collection: null, collectionFilter: "all", view });
  markSidebar(); search();
}
export function showCollection(name) {
  Object.assign(state, { collection: name, collectionFilter: "all", context: null, tag: null, view: "all" });
  markSidebar(); search();
}

// --- papers ---------------------------------------------------------------------------------

// One entry per citation style, the one `c` copies ticked. `all`: a word before each name.
const styleItems = (which, { all = "", key = true } = {}) => Object.entries(CITE_STYLES).map(([style, name]) => ({
  label: all + name, on: style === citeStyle, radio: true, key: key && style === citeStyle ? "c" : null,
  run: () => copyCitations(which, style) }));

const citeCommand = (keys) => ({ label: keys.length === 1 ? "\\cite{…}" : "\\cite{…} with every key", off: !keys.length && "they have no key yet",
  run: () => copyText(`\\cite{${keys.join(", ")}}`, `copied \\cite{…} with ${keys.length === 1 ? keys[0] : `${keys.length} keys`}`) });

// A paper's menu: right-click, "." and the bar's Paper. When rows are selected
// and this one is not among them, it is still about this paper alone (the
// selection stays); what needs the details panel is then left out.
export function paperMenu(row) {
  const i = Number(row.dataset.i), item = state.items[i];
  if (!item) return null;
  if (state.marked.has(item.id)) return selectionMenu();
  const ready = state.selected === i ? detailDone : select(i, false);
  const w = item.work_id, has = item.locations.length > 0, several = state.marked.size > 0, alone = w && !several;
  const path = item.locations[0]?.path;
  const here = state.collection && (item.own_collections ?? []).some((n) => n === state.collection
    || n.startsWith(state.collection + "/"));
  // For what happens in the details: wait for this paper's, and bring them up if they are hidden.
  const inDetails = (fn) => async () => { revealDetails(); await ready; fn(); };
  const key = item.citekey && preferredCitekey(item).key;
  return { title: item.title ?? path?.split("/").pop() ?? "", items: [
    has && { label: "Open", key: "⏎", run: () => act("open") },
    has && { label: "Open in Preview", key: "p", run: () => act("preview") },
    has && { label: "Show in Finder", key: "f", run: () => act("reveal") },
    has && !item.status && { label: "Identify it now", run: () => identify(path) },
    SEP,
    w && { label: item.queued ? "Take off the queue" : "Put on the queue", key: "q", run: () => act("queue") },
    w && { label: "Mark as", sub: STATUSES.map((status) => ({ label: capital(status), radio: true,
      on: (item.read_status ?? "unread") === status, run: () => setRead(item, status) })) },
    SEP,
    w && { label: "Copy citation", key: "c", run: () => act("cite") },
    w && { label: "Copy BibTeX", key: "b", run: () => copyBibtex([w], retractedNote([w])) },
    key && { label: "Copy key", key: "y", run: () => act("citekey") },
    w && { label: "Copy as", sub: () => [...styleItems({ work_ids: [w] }), SEP, key && citeCommand([key]),
      { label: "Save RIS file…", run: () => saveRis({ work_ids: [w] }) }] },
    SEP,
    w && { label: "Add to a project or course…", key: "#",
      run: inDetails(() => openCollectionPicker([w], several ? $("batchpicker") : $("collpicker"))) },
    here && { label: `Take out of ${state.collection}`, run: () => collect([w], state.collection, false) },
    has && { label: "Move to folder…", key: "F", run: inDetails(() => openPicker([path], "move", several ? $("batchpicker") : null)) },
    has && { label: "Copy to folder…", key: "C", run: inDetails(() => openPicker([path], "copy", several ? $("batchpicker") : null)) },
    SEP,
    alone && { label: "Write a note", key: "n", run: inDetails(focusNote) },
    alone && { label: "Edit the record…", run: inDetails(showEditor) },
    alone && ["needs-review", "extracted", "imported"].includes(item.status)
      && { label: "Accept the record as it is", run: async () => { await ready; changeWork("confirm", {}, "accepted as it is"); } },
    has && (w || item.status) && { label: "Read the PDF again…", run: async () => {
      await ready;
      const edits = state.currentWork?.id === w ? state.currentWork.user?.overrides : null;
      rereadPdfs(w
        ? { workIds: [w], hasOverrides: Boolean(edits && Object.keys(edits).length), label: item.citekey ?? path.split("/").pop(), keepId: item.id }
        : { paths: [path], label: path.split("/").pop(), keepId: item.id });
    } },
    (alone || (has && !several)) && { label: "Appendix", sub: [
      item.has_appendix && { label: "Open it", key: "A", run: () => act("appendix") },
      alone && { label: "Add one…", run: inDetails(() => {
        showTab(1); $("appendix-form").hidden = false; $("appendix-link").focus(); }) },
      has && { label: "This is the appendix of…", run: inDetails(() => {
        if (w) showTab(4);
        openAppendixPicker(w ? { workId: w } : { path }); }) },
    ] },
    SEP,
    { label: several ? "Add to the selection" : "Select", key: "x", run: () => { markRow(i, true); paintMarks(); } },
    SEP,
    w && { label: "Remove from refs…", danger: true, run: async () => { await ready; removePapers([w]); } },
  ] };
}

async function markSelected(status) {
  const items = [...state.marked.values()].filter((i) => i.work_id);
  for (const item of items) {
    const done = await post(`/api/work/${item.work_id}/read`, { status, context: state.collection });
    if (!done.detail) Object.assign(item, done);
  }
  say(`marked ${status}: ${papers(items.length)}`);
  loadSidebar(); search(state.items[state.selected]?.id ?? null);
}
export const selectedKeys = () => [...state.marked.values()].filter((i) => i.citekey).map((i) => preferredCitekey(i).key);
export const selectedWorks = () => [...state.marked.values()].map((i) => i.work_id).filter(Boolean);
export const copyKeys = (keys) => copyText(keys.join(", "), `copied ${keys.length === 1 ? keys[0] : `${keys.length} keys`}`);

// The selection's menu.
export function selectionMenu() {
  const items = [...state.marked.values()], ids = selectedWorks(), keys = selectedKeys();
  const noPdf = !items.some((i) => i.locations?.length) && "none of them has a PDF yet";
  const none = !ids.length && "none of them has a record yet";
  const statuses = new Set(items.map((i) => i.read_status ?? "unread"));
  const inDetails = (name) => () => { revealDetails(); batchAct(name); };
  return { title: `${papers(items.length)} selected`, items: [
    { label: "Put on the queue", off: none, run: () => batchAct("queue") },
    { label: "Mark as", off: none, sub: STATUSES.map((status) => ({ label: capital(status), radio: true,
      on: statuses.size === 1 && statuses.has(status), run: () => markSelected(status) })) },
    SEP,
    { label: "Copy citations", key: "c", off: none, run: () => copyCitations({ work_ids: ids }) },
    { label: "Copy BibTeX", key: "b", off: none, run: () => copyBibtex(ids, retractedNote(ids)) },
    { label: "Copy keys", key: "y", off: !keys.length && "none of them has a key yet", run: () => copyKeys(keys) },
    { label: "Copy as", off: none, sub: () => [...styleItems({ work_ids: ids }), SEP, citeCommand(keys),
      { label: "Save RIS file…", run: () => saveRis({ work_ids: ids }) }] },
    SEP,
    { label: "Add to a project or course…", key: "#", off: none, run: inDetails("collect") },
    state.collection && { label: `Take out of ${state.collection}`, run: () => batchAct("uncollect") },
    { label: "Move to folder…", key: "F", off: noPdf, run: inDetails("move") },
    { label: "Copy to folder…", key: "C", off: noPdf, run: inDetails("copy") },
    SEP,
    { label: "Read the PDFs again…", off: noPdf, run: () => batchAct("reread") },
    SEP,
    { label: "Clear the selection", key: "esc", run: clearMarks },
  ] };
}

// --- projects and courses -------------------------------------------------------------------

const collectionBibtex = (name) => get(`/api/collections/bibtex?name=${encodeURIComponent(name)}`).then((d) => d.bibtex ?? "");
const copyCollectionBibtex = (name, n) => copyText(collectionBibtex(name), `copied BibTeX for ${name}’s ${papers(n)}`);
const fileSafe = (name) => name.replace(/[^\w.-]+/g, "-");

function collectionMenu(el) {
  const name = el.dataset.collection, c = state.collectionInfo?.[name];
  if (!c) return null;
  const top = !name.includes("/");
  // Moving: among the pins when opened on a pin, else among the projects.
  const group = el.dataset.drag ?? (top && c.kind !== "course" ? "project" : null);
  const shown = group ? groupOrder(group).filter((n) => group === "pinned" || state.showHidden.project
    || !tucked(state.collectionInfo[n] ?? {}, "project")) : [];
  const at = shown.indexOf(name);
  const byFolder = c.implicit && "its papers are in it because of their folder: rename or move the folder instead";
  return { title: `${name}, ${papers(c.works)}`, items: [
    top && { label: "Icon and color…", run: () => openLook(document.querySelector(`#side .nav[data-collection="${CSS.escape(name)}"]`) ?? $("list"), name) },
    { label: "Edit details…", run: () => { revealDetails(); renderNewCollection(c.kind, "", c); } },
    { label: "Rename…", off: byFolder, run: () => renameCollection(c) },
    { label: "New part…", run: () => { revealDetails();
      renderNewCollection(state.collectionInfo[topName(name)]?.kind ?? c.kind, name + "/"); } },
    SEP,
    { label: "Copy as", sub: () => [
      ...(c.works ? styleItems({ name }, { all: "Reference list, ", key: false }) : []), SEP,
      c.works && { label: "BibTeX", run: () => copyCollectionBibtex(name, c.works) },
      { label: `#${name}`, run: () => copyText(`#${name}`, `copied #${name}`) },
    ] },
    { label: "Save RIS file…", off: !c.works && "it has no papers yet", run: () => saveRis({ name }) },
    c.folder && { label: "Show folder in Finder", run: () => openCollectionPlace(name, "folder") },
    c.bib_file && { label: "Show .bib in Finder", run: () => openCollectionPlace(name, "bib") },
    SEP,
    { label: c.pinned ? "Unpin" : "Pin to the top", run: () => pinCollections([name], !c.pinned) },
    group && shown.length > 1 && { label: "Move", sub: [
      { label: "Up", off: at <= 0, run: () => stepIn(group, name, "up") },
      { label: "Down", off: at < 0 || at >= shown.length - 1, run: () => stepIn(group, name, "down") },
      { label: "To the top", off: at <= 0, run: () => stepIn(group, name, "top") },
    ] },
    { label: c.hidden ? "Show in the sidebar" : "Hide from the sidebar", run: () => hideCollections([name], !c.hidden) },
    SEP,
    { label: "Delete…", danger: true, off: byFolder, run: () => deleteCollection(c) },
  ] };
}

// A term heading: hide or show all its courses at once.
function termMenu(el) {
  const term = el.dataset.term || null;
  const courses = (state.sidebar?.collections ?? [])
    .filter((c) => !c.name.includes("/") && c.kind === "course" && (c.term ?? null) === term);
  const shown = courses.filter((c) => !c.hidden).map((c) => c.name);
  const hidden = courses.filter((c) => c.hidden).map((c) => c.name);
  return { title: term ?? "no term", items: [
    shown.length && { label: shown.length === 1 ? "Hide its course" : `Hide its ${shown.length} courses`, run: () => hideCollections(shown) },
    hidden.length && { label: `Show the ${hidden.length} hidden`, run: () => hideCollections(hidden, false) },
  ] };
}

const SORT_NAMES = { custom: "My order", term: "By term", az: "A to Z", newest: "Newest first",
  recent: "Recently added to", size: "Most papers" };

// A sidebar heading (and, for Projects and Courses, their "N hidden" and "new" lines).
function sectionMenu(el) {
  const key = el.dataset.section ?? el.dataset.showHidden ?? el.dataset.newcoll;
  const kind = key === "project" || key === "course" ? key : null;
  const away = kind ? sectionTops(kind).filter((c) => tucked(c, kind)).length : 0;
  const pinned = key === "pinned" ? Object.values(state.collectionInfo).filter((c) => c.pinned).map((c) => c.name) : [];
  return { title: sectionTitle(key), items: [
    kind && { label: `New ${kind}…`, run: () => { revealDetails(); renderNewCollection(kind); } },
    SEP,
    ...(SORT_CHOICES[key] ?? []).map((mode) => ({ label: SORT_NAMES[mode] ?? capital(SORTS[mode]), radio: true,
      on: state.side.sort[key] === mode, run: () => { state.side.sort[key] = mode; saveSide(); } })),
    SEP,
    kind && { label: "Hide empty ones", on: Boolean(state.side.empty[kind]), run: () => {
      state.side.empty[kind] = !state.side.empty[kind]; saveSide(); } },
    key === "review" && { label: "Hide empty lists", on: Boolean(state.side.quiet), run: () => { state.side.quiet = !state.side.quiet; saveSide(); } },
    away && { label: `Show the ${away} hidden`, on: Boolean(state.showHidden[kind]),
      run: () => { state.showHidden[kind] = !state.showHidden[kind]; drawSidebar(); } },
    pinned.length && { label: "Unpin all", run: () => pinCollections(pinned, false) },
    SEP,
    { label: state.side.folded[key] ? "Unfold" : "Fold", run: () => foldSection(key) },
    { label: "Sidebar and list…", run: () => goTo("sidebar") },
  ] };
}

// --- the list's columns ---------------------------------------------------------------------

const COLUMN_NAMES = { rd: "Reading status", st: "Record status", nt: "Note", abbr: "Journal", venue: "Full journal name",
  read_at: "Last read", in_refs: "Added to refs" };
const columnName = (id) => COLUMN_NAMES[id] ?? capital(COLUMNS[id].name ?? COLUMNS[id].label);
// The menu stays open, to tick several.
const columnItems = () => [
  ...layout.order.filter((id) => id !== "mt").map((id) => {
    const on = !layout.hidden.includes(id);
    return { label: columnName(id), on, stay: true, off: on && visibleColumns().length === 1 && "the last one stays",
      run: () => toggleColumn(id) };
  }), SEP, { label: "Reset columns", stay: true, run: resetColumns }];

function columnMenu(el) {
  const id = el.dataset.col, sorted = layout.sort?.col === id ? layout.sort.dir : null;
  return { title: columnName(id), items: [
    { label: "Sort up", on: sorted === "asc", radio: true, run: () => setSort({ col: id, dir: "asc" }) },
    { label: "Sort down", on: sorted === "desc", radio: true, run: () => setSort({ col: id, dir: "desc" }) },
    { label: "Default order", on: !layout.sort, radio: true, run: () => setSort(null) },
    SEP,
    id !== "mt" && { label: "Hide this column", off: visibleColumns().length === 1 && "the last one stays", run: () => toggleColumn(id) },
    { label: "Columns", sub: columnItems },
    layout.widths[id] != null && { label: "Reset its width", run: () => { delete layout.widths[id]; saveLayout(); applyLayout(); } },
  ] };
}

// --- in the details ---------------------------------------------------------------------------

// One PDF of the paper.
function fileMenu(el) {
  const path = el.dataset.path, item = state.items[state.selected], name = path.split("/").pop();
  const several = (item?.locations.length ?? 0) > 1;
  const extra = state.currentExtras.find((x) => x.path === path);
  const only = extra ? state.currentExtras.filter((x) => x.hash === extra.hash).length < 2 : !several;
  return { title: name, items: [
    { label: "Open", run: () => window.open(`/file?path=${encodeURIComponent(path)}`, "_blank") },
    { label: "Open in Preview", run: () => post("/api/open", { path }) },
    { label: "Show in Finder", run: () => post("/api/open", { path, reveal: true }) },
    { label: "Copy the file name", run: () => copyText(name, `copied ${name}`) },
    SEP,
    { label: "Move to folder…", run: () => openPicker([path], "move") },
    { label: "Copy to folder…", run: () => openPicker([path], "copy") },
    SEP,
    extra && { label: "Rename the appendix…", run: () => renameAppendix(extra) },
    extra && { label: "Not an appendix of this paper", run: () => detachAppendix(path) },
    !extra && several && item?.work_id && { label: "This is the appendix", run: () => attachAppendix(item.work_id, { path }) },
    el.querySelector("[data-pull]") && { label: "Bring in its marks", run: () => pullMarks(path) },
    SEP,
    { label: "Move to Trash…", danger: true, off: only && "the only copy: refs never trashes the last one", run: () => trashCopy(path) },
  ] };
}

// A project or course the paper is in.
function chipMenu(el) {
  const name = el.dataset.collShow, own = el.closest(".chip")?.querySelector("[data-coll-out]");
  const w = state.items[state.selected]?.work_id;
  return { title: name, items: [
    { label: "Show its papers", run: () => showCollection(name) },
    w && { label: "Take this paper out", off: !own && "it is in it because of its folder", run: () => collect([w], name, false) },
  ] };
}

// A tag in the details, or a field in the sidebar.
function tagMenu(el) {
  const tag = el.dataset.tag;
  return { title: tag, items: [
    { label: "Show papers with this tag", run: () => {
      Object.assign(state, { tag, context: null, collection: null, view: "all" }); markSidebar(); search(); } },
    { label: "Add to the search", run: () => useFilter(`tag:${tag.replace(/\s+/g, "-")}`) },
  ] };
}

// Put a filter in the search field, after what is there.
export function useFilter(filter) {
  state.query = [state.query, filter].filter(Boolean).join(" ");
  $("q").value = state.query;
  $("q").focus();
  search();
}

// Most specific first: a file in the details before the details, and so on.
const MENUS = [
  ["#detail .loc[data-path]", fileMenu],
  ["#detail .chip .tag[data-coll-show]", chipMenu],
  ["#detail .tag[data-tag], #side .nav[data-tag]", tagMenu],
  ["#list .hc[data-col]", columnMenu],
  ["#list .row[data-i]", paperMenu],
  ["#side .nav[data-collection]", collectionMenu],
  ["#side .group[data-term]", termMenu],
  ["#side [data-section], #side [data-show-hidden], #side [data-newcoll]", sectionMenu],
];

// The highlighted paper's menu from the keyboard, under its row.
export function openPaperMenu() {
  const row = $("list").querySelector(".row.sel"), menu = row && paperMenu(row);
  if (!menu) return;
  const box = row.getBoundingClientRect();
  openMenu({ x: box.left + 40, y: box.bottom, ...menu, anchor: row, keyboard: true });
}

// --- Cite and Export, in a project's or course's heading ----------------------------------------

export const exportButton = () =>
  `<button type="button" class="btn" data-opens="export" aria-haspopup="menu" aria-expanded="false">Export${ICONS.down}</button>`;
export const citeButton = () => `<span class="btn-split"><button type="button" class="btn" data-cite-all>Cite all</button><button
  type="button" class="btn" data-opens="cite" aria-label="Choose a citation style" aria-haspopup="menu" aria-expanded="false">${ICONS.down}</button></span>`;

const BUTTON_MENUS = {
  cite: () => {
    const name = state.collection, all = state.collectionAll ?? state.raw ?? [];
    return { title: `Copy all ${all.length} as`, items: [...styleItems({ name }, { key: false }), SEP,
      citeCommand(all.filter((i) => i.citekey).map((i) => preferredCitekey(i).key))] };
  },
  export: () => {
    const name = state.collection, c = state.collectionInfo?.[name] ?? {}, n = (state.collectionAll ?? state.raw ?? []).length;
    const none = !n && "it has no papers yet";
    return { label: "Export", items: [
      { label: "Copy BibTeX", off: none, run: () => copyCollectionBibtex(name, n) },
      { label: "Save .bib file…", off: none, run: async () =>
        saveText(await collectionBibtex(name), `${fileSafe(name)}.bib`, "application/x-bibtex", n) },
      { label: "Save RIS file…", off: none, run: () => saveRis({ name }) },
      SEP,
      c.bib_file && { label: `Add to ${c.bib_file.split("/").pop()}`, off: none, run: () => appendAllToBib(name) },
      c.folder && { label: "Show folder in Finder", run: () => openCollectionPlace(name, "folder") },
      c.bib_file && { label: "Show .bib in Finder", run: () => openCollectionPlace(name, "bib") },
    ] };
  },
};

// --- the menu bar -----------------------------------------------------------------------------

const about = (n) => (typeof n === "number" ? n.toLocaleString() : n);
// A list of the sidebar (Go, Triage), with its count.
const listItem = (view, label, count, extra = {}) => ({ label, key: about(count), run: () => goTo(view), radio: true,
  on: state.view === view && !state.collection && !state.context && !state.tag, ...extra });
const queueItem = (view, label, count) => listItem(view, label, count ?? 0, { off: !count && "nothing there" });

const BAR = {
  File: () => [
    { label: "Add a paper…", key: "a", run: press("a") },
    { label: "Import a list…", run: () => goTo("import") },
    { label: "Bookmarklet…", run: () => window.open("/bookmarklet", "_blank") },
    SEP,
    { label: "Check the folders now", key: "R", run: press("R") },
    { label: "Folder activity", key: "w", run: press("w") },
    SEP,
    { label: "Settings…", key: ",", run: press(",") },
  ],
  Edit: () => [
    { label: "Undo the last move", key: "u", off: !state.lastFiled && "nothing to undo", run: press("u") },
    SEP,
    { label: "Find", key: "/", run: press("/") },
    SEP,
    { label: "Select", key: "x", off: !state.items.length, run: press("x") },
    { label: "Select all", key: "⌘A", off: !state.items.length, run: press("a", { metaKey: true }) },
    { label: "Clear the selection", key: "esc", off: !state.marked.size, run: clearMarks },
  ],
  View: () => {
    const tabs = Boolean($("detail").querySelector(".dtabs"));
    return [
      { label: "Library sidebar", key: "[", on: panelShows("side"), run: () => togglePanel("side") },
      { label: "Details", key: "]", on: panelShows("detail"), run: () => togglePanel("detail") },
      SEP,
      ...["Overview", "Note", "Highlights", "Record"].map((label, n) => ({ label, key: String(n + 1), radio: true,
        on: tabs && detailTab === n + 1, off: !tabs, run: press(String(n + 1)) })),
      SEP,
      { label: "Course material", key: "m", on: state.scope === "all", run: press("m") },
      { label: "Columns", sub: columnItems },
      SEP,
      { label: "Appearance", sub: appearanceItems },
      { label: "Sidebar and list…", run: () => goTo("sidebar") },
    ];
  },
  Paper: () => {
    const row = $("list").querySelector(".row.sel");
    const menu = state.marked.size ? selectionMenu() : row ? paperMenu(row) : null;
    return menu?.items ?? [{ label: "No paper is highlighted", off: true }];
  },
  Go: () => {
    const p = state.sidebar?.presets ?? {};
    return [
      listItem("all", "All papers", p.all), listItem("unread", "Unread", p.unread), listItem("queue", "Queued", p.queue),
      listItem("reading", "Reading", p.reading), listItem("skimmed", "Skimmed", p.skimmed ?? 0), listItem("read", "Read", p.read),
      listItem("wanted", "No PDF yet", p.wanted),
      SEP,
      { label: "First paper", key: "g", off: !state.items.length, run: press("g") },
      { label: "Last paper", key: "G", off: !state.items.length, run: press("G") },
    ];
  },
  Triage: () => {
    const p = state.sidebar?.presets ?? {};
    return [
      queueItem("triage", "Everything", (p.review ?? 0) + (p.renames ?? 0) + (p.copies ?? 0)),
      SEP,
      queueItem("review", "Needs review", p.review), queueItem("unprocessed", "Not identified", p.unprocessed),
      queueItem("copies", "Copies", p.copies), queueItem("renames", "New file names", p.renames),
      queueItem("notices", "Retracted", p.notices), queueItem("updates", "Published since", p.updates),
      SEP,
      // "waiting": macOS is asking whether refs may open Downloads.
      p.downloads === "waiting" ? listItem("downloads", "Downloads", "…") : queueItem("downloads", "Downloads", p.downloads),
      queueItem("inbox", "Inbox", p.inbox),
    ];
  },
  Help: () => [
    { label: "Keyboard shortcuts", key: "?", run: openShortcuts },
    { label: "Search filters", run: openFilters },
    { label: "Bookmarklet…", run: () => window.open("/bookmarklet", "_blank") },
  ],
};

// The look: light or dark, and the four themes. (Until settings keep it, this browser does.)
const THEMES = { "paper-orange": "Paper orange", "paper-blue": "Paper blue", bondi: "Bondi", harbor: "Harbor" };
const look = document.documentElement.dataset;
export function setLook(change) {
  Object.assign(look, change);
  try { localStorage.setItem("refs-look", JSON.stringify({ theme: look.theme, mode: look.mode })); } catch {}
}
export function loadLook() {
  try {
    const { theme, mode } = JSON.parse(localStorage.getItem("refs-look")) ?? { mode: localStorage.getItem("refs-theme") };
    if (theme in THEMES) look.theme = theme;
    if (["auto", "light", "dark"].includes(mode)) look.mode = mode;
  } catch {}
}
// Dark on the screen, whether you chose it or the Mac did.
export const isDark = () => look.mode === "dark" || (look.mode !== "light" && matchMedia("(prefers-color-scheme: dark)").matches);
const modeItem = (mode, label) => ({ label, radio: true, on: look.mode === mode, stay: true, run: () => setLook({ mode }) });
const appearanceItems = () => [
  modeItem("auto", "Match the Mac"), modeItem("light", "Light"), modeItem("dark", "Dark"),
  SEP,
  ...Object.entries(THEMES).map(([theme, label]) => ({ label, radio: true, on: look.theme === theme, stay: true,
    icon: `<span class="mdot" data-theme="${theme}"></span>`, run: () => setLook({ theme }) })),
];

// Open one of the bar's menus under its title.
export function openBar(name, keyboard = false) {
  const names = Object.keys(BAR), button = $("menubar").querySelector(`[data-menu="${name}"]`);
  const box = button.getBoundingClientRect();
  const step = (by) => openBar(names[(names.indexOf(name) + by + names.length) % names.length], true);
  openMenu({ x: box.left, y: box.bottom + 4, label: name, items: BAR[name](), build: BAR[name], owner: button,
    bar: { step }, keyboard });
}

export function wireMenus() {
  const bar = $("menubar");
  const nameOf = (event) => event.target.closest?.(".mb")?.dataset.menu;
  for (const button of bar.querySelectorAll(".mb")) {
    button.setAttribute("aria-haspopup", "menu");
    button.setAttribute("aria-expanded", "false");
  }
  // The press opens it, so you can drag to an item and let go; a second press closes it.
  bar.addEventListener("mousedown", (event) => {
    const name = nameOf(event);
    if (!name || event.button) return;
    event.preventDefault();
    if (menuOwner()?.dataset.menu === name) { closeMenu(); return; }
    openBar(name);
    dragFrom();
  });
  // From the keyboard (Tab to a title, then Enter) there is a click and no press.
  bar.addEventListener("click", (event) => { if (nameOf(event) && event.detail === 0) openBar(nameOf(event), true); });
  // With a menu of the bar open, pointing at another title opens that one.
  bar.addEventListener("mouseover", (event) => {
    const name = nameOf(event), now = menuOwner()?.closest(".menubar") && menuOwner().dataset.menu;
    if (name && now && now !== name) { const held = event.buttons === 1; openBar(name); if (held) dragFrom(); }
  });

  document.addEventListener("click", (event) => {
    const button = event.target.closest?.("[data-opens]");
    if (button) toggleMenu(button, BUTTON_MENUS[button.dataset.opens](), { alignRight: true, keyboard: event.detail === 0 });
    else if (event.target.closest?.("[data-cite-all]")) copyCitations({ name: state.collection });
  });

  document.addEventListener("contextmenu", (event) => {
    const target = event.target;
    if (menuOpen() && target.closest?.(".menusurface")) { event.preventDefault(); return; }
    closeMenu(false);
    if (!(target instanceof Element) || $("onboard") || document.querySelector("dialog:modal")) return;
    if (target.closest("input, textarea, select, [contenteditable]")) return;       // the browser's: paste, spelling
    const selection = getSelection();
    if (selection && !selection.isCollapsed && selection.containsNode(target, true)) return;   // copy what you selected
    for (const [selector, build] of MENUS) {
      const el = target.closest(selector);
      if (!el) continue;
      const menu = build(el);
      const anchor = el.closest(".nav, .row, .hc, .loc, .group, .label, .tag") ?? el;
      if (menu && openMenu({ x: event.clientX, y: event.clientY, ...menu, anchor })) event.preventDefault();
      return;
    }
  });
}
