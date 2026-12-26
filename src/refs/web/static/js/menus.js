// What is in every menu: the menu bar, the right-click menus, and the Cite and
// Export buttons. js/menu.js draws and steers them.
//
// Every action has one home in the bar and shows its key there, and an item
// that has a key runs what the key runs. Right-click anything that has actions
// of its own: a paper (or the selection), a project, a
// sidebar heading, a column heading, a file, or a project or tag in the
// details. In a text field, on selected text, or where nothing has a menu, the
// browser's own menu appears.

import { openAbout } from "./about.js";
import { act, identify, rereadPdfs, setRead } from "./actions.js";
import { $, copyBibtex, copyText, get, post, saveRis, saveText, say, sayBad } from "./api.js";
import { attachAppendix, detachAppendix, pullMarks, renameAppendix } from "./appendices.js";
import { APP } from "./brand.js";
import { batchAct, clearMarks, markRow, markSelected, paintMarks } from "./batch.js";
import { CITE_STYLES, citeStyle, copyCitations, keptBib, preferredCitekey, retractedNote } from "./cite.js";
import { openCollectionPlace } from "./collections.js";
import {
  applyLayout, layout, resetColumns, saveLayout, setSort, showColumn,
} from "./columns.js";
import { detailDone, detailTab, focusNote, showTab } from "./detail.js";
import { READ_ORDER, openAppendixPicker } from "./detail_extras.js";
import { chooseImportFolder } from "./folder_import.js";
import { MARKS } from "./icons.js";
import { openIdentify } from "./identifying.js";
import { openImport } from "./importer.js";
import { mainItems, search, select } from "./list.js";
import { SEP, closeMenu, dragFrom, menuOpen, menuOwner, openMenu, toggleMenu } from "./menu.js";
import { panelShows, revealDetails, togglePanel } from "./panels.js";
import { collect, openAddTo } from "./pickers.js";
import { pref, setPref } from "./prefs.js";
import { openChooser, openPicker as openLook, openProject } from "./projects.js";
import { deleteProject, removePapers, renameProject, trashCopy } from "./questions.js";
import { changeWork, showEditor } from "./record.js";
import { deleteSaved, editSaved, leaveSaved, openSaved, savedChanged, savedNow, savedSearch, searchHere, updateSaved } from "./searches.js";
import { COLUMN_NAMES, openSettings } from "./settings.js";
import { openFilters, openShortcuts } from "./shortcuts.js";
import {
  SORTS, SORT_CHOICES, drawSidebar, foldParts, foldSection, groupOrder, hideCollections, loadSidebar, markSidebar,
  pinCollections, saveSide, sectionTitle, sectionTops, stepIn, tucked,
} from "./sidebar.js";
import { state } from "./state.js";
import { openTag, untag, yourTags } from "./tags.js";
import { lastUndo, undo } from "./undo.js";
import { modCtx } from "./views.js";
import { short } from "./words.js";
import { handleWorkspaceAction } from "./workspace.js";

const papers = (n) => `${n.toLocaleString()} ${n === 1 ? "paper" : "papers"}`;
// Press a key for you: the menu item and its key can then never differ.
const pressKey = (key, extra = {}) => document.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, ...extra }));
const press = (key, extra) => () => pressKey(key, extra);
const capital = (text) => text[0].toUpperCase() + text.slice(1);

function goTo(view) {
  leaveSaved();
  Object.assign(state, { context: null, tag: null, collection: null, collectionFilter: "all", view });
  markSidebar(); search();
}
export function showCollection(name) {
  leaveSaved();
  Object.assign(state, { collection: name, collectionFilter: "all", context: null, tag: null, view: "all" });
  markSidebar(); search();
}

// --- papers ---------------------------------------------------------------------------------

// One entry per citation style, the one `c` copies ticked. `all`: a word before each name.
const styleItems = (which, { all = "", key = true } = {}) => Object.entries(CITE_STYLES).map(([style, name]) => ({
  label: all + name, on: style === citeStyle, radio: true, key: key && style === citeStyle ? "c" : null,
  run: () => copyCitations(which, style) }));

const citeCommand = (keys) => ({ label: keys.length === 1 ? "\\cite{…}" : "\\cite{…} with every key", off: !keys.length && "they have no key yet",
  run: () => copyText(`\\cite{${keys.join(", ")}}`, `Copied \\cite{…} with ${keys.length === 1 ? keys[0] : `${keys.length} keys`}.`) });

// A paper's menu: right-click, "." and the bar's Paper. When rows are selected and
// this one is not among them, it is still about this paper alone (the selection stays).
export function paperMenu(row) {
  const i = Number(row.dataset.i), item = state.items[i];
  if (!item) return null;
  if (state.marked.has(item.id)) return selectionMenu();
  const ready = state.selected === i ? detailDone : select(i, false);
  const w = item.work_id, has = item.locations.length > 0;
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
    has && !item.work_id && { label: "Say what it is…", run: () => openIdentify(path) },
    SEP,
    w && { label: item.queued ? "Take off the queue" : "Put on the queue", key: "q", run: () => act("queue") },
    w && { label: "Mark as", sub: READ_ORDER.map((status) => ({ label: capital(status), radio: true,
      on: (item.read_status ?? "unread") === status, run: () => setRead(item, status) })) },
    SEP,
    w && { label: "Copy citation", key: "c", run: () => act("cite") },
    w && { label: "Copy BibTeX", key: "b", run: () => copyBibtex([w], retractedNote([w])) },
    key && { label: "Copy key", key: "y", run: () => act("citekey") },
    w && { label: "Copy as", sub: () => [...styleItems({ work_ids: [w] }), SEP, key && citeCommand([key]),
      { label: "Save RIS file…", run: () => saveRis({ work_ids: [w] }) }] },
    SEP,
    w && { label: "Add to a project…", key: "#", run: () => openAddTo([w]) },
    w && { label: "Add a tag…", key: "T", run: () => openTag([w]) },
    here && { label: `Take out of ${state.collection}`, run: () => collect([w], state.collection, false) },
    SEP,
    w && { label: "Write a note", key: "n", run: inDetails(focusNote) },
    w && { label: "Edit the record…", run: inDetails(showEditor) },
    w && ["needs-review", "extracted", "imported"].includes(item.status)
      && { label: "Accept the record as it is", run: async () => { await ready; changeWork("confirm", {}, "accepted as it is", `accepting the record of ${item.citekey}`); } },
    has && (w || item.status) && { label: "Read the PDF again…", run: async () => {
      await ready;
      const edits = state.currentWork?.id === w ? state.currentWork.user?.overrides : null;
      rereadPdfs(w
        ? { workIds: [w], hasOverrides: Boolean(edits && Object.keys(edits).length), label: item.citekey ?? path.split("/").pop(), keepId: item.id }
        : { paths: [path], label: path.split("/").pop(), keepId: item.id });
    } },
    (w || has) && { label: "Appendix", sub: [
      item.has_appendix && { label: "Open it", key: "A", run: () => act("appendix") },
      w && { label: "Add one…", run: inDetails(() => {
        showTab(1); $("appendix-form").hidden = false; $("appendix-link").focus(); }) },
      has && { label: "This is the appendix of…", run: () => openAppendixPicker(w ? { workId: w } : { path }, attachAppendix) },
    ] },
    SEP,
    { label: state.marked.size ? "Add to the selection" : "Select", key: "x", run: () => { markRow(i, true); paintMarks(); } },
    SEP,
    w && { label: `Remove from ${APP}…`, danger: true, run: () => removePapers([w]) },
  ] };
}

export const selectedKeys = () => [...state.marked.values()].filter((i) => i.citekey).map((i) => preferredCitekey(i).key);
export const selectedWorks = () => [...state.marked.values()].map((i) => i.work_id).filter(Boolean);
export const copyKeys = (keys) => copyText(keys.join(", "), `Copied ${keys.length === 1 ? keys[0] : `${keys.length} keys`}.`);

// The selection's menu.
export function selectionMenu() {
  const items = [...state.marked.values()], ids = selectedWorks(), keys = selectedKeys();
  const noPdf = !items.some((i) => i.locations?.length) && "none of them has a PDF yet";
  const none = !ids.length && "none of them has a record yet";
  const statuses = new Set(items.map((i) => i.read_status ?? "unread"));
  const project = state.collectionInfo?.[state.collection], yours = yourTags(items);
  const bib = !project?.bib_live && project?.bib_file;       // one kept up to date has them already
  return { title: `${papers(items.length)} selected`, items: [
    { label: "Put on the queue", off: none, run: () => batchAct("queue") },
    { label: "Mark as", off: none, sub: READ_ORDER.map((status) => ({ label: capital(status), radio: true,
      on: statuses.size === 1 && statuses.has(status), run: () => markSelected(status) })) },
    SEP,
    { label: "Copy citations", key: "c", off: none, run: () => copyCitations({ work_ids: ids }) },
    { label: "Copy BibTeX", key: "b", off: none, run: () => copyBibtex(ids, retractedNote(ids)) },
    { label: "Copy keys", key: "y", off: !keys.length && "none of them has a key yet", run: () => copyKeys(keys) },
    { label: "Copy as", off: none, sub: () => [...styleItems({ work_ids: ids }), SEP, citeCommand(keys),
      { label: "Save RIS file…", run: () => saveRis({ work_ids: ids }) }] },
    SEP,
    { label: "Add to a project…", key: "#", off: none, run: () => batchAct("collect") },
    state.collection && { label: `Take out of ${state.collection}`, run: () => batchAct("uncollect") },
    { label: "Add a tag…", key: "T", off: none, run: () => batchAct("tag") },
    { label: "Take off a tag", off: none || (!yours.length && "none of them has a tag of yours"),
      sub: yours.map((tag) => ({ label: tag, run: () => untag(ids, tag) })) },
    bib && { label: `Add to ${bib.split("/").pop()}`, off: none, run: () => batchAct("append-bib") },
    SEP,
    { label: "Read the PDFs again…", off: noPdf, run: () => batchAct("reread") },
    SEP,
    { label: "Clear the selection", key: "esc", run: clearMarks },
  ] };
}

// --- projects ------------------------------------------------------------------------------

const collectionBibtex = async (name) => {
  const response = await fetch(`/api/collections/bibtex?name=${encodeURIComponent(name)}`);
  const data = await response.json().catch(() => ({}));
  if (!response.ok || data.detail) throw new Error(data.detail ?? "Could not export BibTeX.");
  return data.bibtex ?? "";
};
const copyCollectionBibtex = (name, n) => copyText(collectionBibtex(name), `Copied BibTeX for ${papers(n)} in ${name}.`);
async function keepBib({ name, bib_file }, on) {
  const answer = await post("/api/collections/live-bib", { name, on });
  if (answer.detail) { sayBad(answer.detail); return; }
  if (on) say(keptBib(answer.bib, bib_file), 9000);
  else say(`${bib_file} is no longer updated. Its entries stay.`, 7000);
  loadSidebar();
}
const fileSafe = (name) => name.replace(/[^\w.-]+/g, "-");

function collectionMenu(el) {
  const name = el.dataset.collection, c = state.collectionInfo?.[name];
  if (!c) return null;
  const top = !name.includes("/"), parts = Object.keys(state.collectionInfo).some((n) => n.startsWith(`${name}/`));
  // Moving: among the pins when opened on a pin, else among the projects.
  const group = el.dataset.drag ?? (top ? "project" : null);
  const shown = group ? groupOrder(group).filter((n) => group === "pinned" || state.showHidden
    || !tucked(state.collectionInfo[n] ?? {})) : [];
  const at = shown.indexOf(name);
  const byFolder = c.implicit && "its papers are in it because of their folder: rename or move the folder instead";
  return { title: `${name}, ${papers(c.works)}`, items: [
    { label: "Icon and color…", run: () => openLook(document.querySelector(`#side .nav[data-collection="${CSS.escape(name)}"]`) ?? $("list"), name) },
    { label: "Edit details…", run: () => openProject({ name, edit: true }) },
    { label: "Rename…", off: byFolder, run: () => renameProject(c) },
    { label: "New part…", run: () => openProject({ name: name + "/" }) },
    SEP,
    { label: "Add a paper…", run: () => { showCollection(name); handleWorkspaceAction("add", state, modCtx); } },
    { label: "Import a list…", run: () => openImport(name) },
    SEP,
    { label: "Copy as", sub: () => [
      ...(c.works ? styleItems({ name }, { all: "Reference list, ", key: false }) : []), SEP,
      c.works && { label: "BibTeX", run: () => copyCollectionBibtex(name, c.works) },
      { label: `#${name}`, run: () => copyText(`#${name}`, `Copied #${name}.`) },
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
    parts && { label: state.side.closed[name] ? "Unfold" : "Fold", run: () => foldParts(name) },
    SEP,
    { label: "Delete…", danger: true, off: byFolder, run: () => deleteProject(c) },
  ] };
}

// A saved search in the sidebar.
function savedMenu(el) {
  const id = el.dataset.saved, saved = savedSearch(id);
  if (!saved) return null;
  const order = groupOrder("saved"), at = order.indexOf(id), last = order.length - 1;
  return { title: saved.name, items: [
    { label: "Edit…", run: () => editSaved(saved) },
    { label: "Copy the search", run: () => copyText(saved.query, `Copied ${saved.query}`) },
    last > 0 && { label: "Move", sub: [
      { label: "Up", off: at === 0, run: () => stepIn("saved", id, "up") },
      { label: "Down", off: at === last, run: () => stepIn("saved", id, "down") },
      { label: "To the top", off: at === 0, run: () => stepIn("saved", id, "top") },
    ] },
    SEP,
    { label: "Delete", danger: true, run: () => deleteSaved(saved) },
  ] };
}

const SORT_NAMES = { custom: "My order", az: "A to Z", newest: "Newest first",
  recent: "Recently added to", size: "Most papers" };

// A sidebar heading (and, for Projects, its "N hidden" and "new" lines).
function sectionMenu(el) {
  const key = el.dataset.section ?? "project";
  const projects = key === "project";
  const away = projects ? sectionTops().filter(tucked).length : 0;
  const pinned = key === "pinned" ? Object.values(state.collectionInfo).filter((c) => c.pinned).map((c) => c.name) : [];
  return { title: sectionTitle(key), items: [
    projects && { label: "New project…", run: () => openProject() },
    SEP,
    ...(SORT_CHOICES[key] ?? []).map((mode) => ({ label: SORT_NAMES[mode] ?? capital(SORTS[mode]), radio: true,
      on: state.side.sort[key] === mode, run: () => { state.side.sort[key] = mode; saveSide(); } })),
    SEP,
    projects && { label: "Hide empty ones", on: Boolean(state.side.empty.project), run: () => {
      state.side.empty.project = !state.side.empty.project; saveSide(); } },
    key === "review" && { label: "Hide empty lists", on: Boolean(state.side.quiet), run: () => { state.side.quiet = !state.side.quiet; saveSide(); } },
    away && { label: `Show the ${away} hidden`, on: state.showHidden,
      run: () => { state.showHidden = !state.showHidden; drawSidebar(); } },
    projects && { label: "Choose which show…", run: () => openChooser() },
    pinned.length && { label: "Unpin all", run: () => pinCollections(pinned, false) },
    SEP,
    { label: state.side.folded[key] ? "Unfold" : "Fold", run: () => foldSection(key) },
    { label: "Sidebar and list…", run: () => openSettings("show") },
  ] };
}

// --- the list's columns ---------------------------------------------------------------------

// The menu stays open, to tick several.
const columnItems = () => [
  ...layout.order.map((id) => {
    const on = !layout.hidden.includes(id);
    return { label: COLUMN_NAMES[id], on, stay: true, off: id === "title" && "always there",
      run: () => showColumn(id, !on) };
  }), SEP, { label: "Reset columns", stay: true, run: resetColumns }];

function columnMenu(el) {
  const id = el.dataset.col, sorted = layout.sort?.col === id ? layout.sort.dir : null;
  return { title: COLUMN_NAMES[id], items: [
    { label: "Sort up", on: sorted === "asc", radio: true, run: () => setSort({ col: id, dir: "asc" }) },
    { label: "Sort down", on: sorted === "desc", radio: true, run: () => setSort({ col: id, dir: "desc" }) },
    { label: "Default order", on: !layout.sort, radio: true, run: () => setSort(null) },
    SEP,
    { label: "Hide this column", off: id === "title" && "always there", run: () => showColumn(id, false) },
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
    { label: "Copy the file name", run: () => copyText(name, `Copied ${name}.`) },
    SEP,
    extra && { label: "Rename the appendix…", run: () => renameAppendix(extra) },
    extra && { label: "Not an appendix of this paper", run: () => detachAppendix(path) },
    !extra && several && item?.work_id && { label: "This is the appendix", run: () => attachAppendix(item.work_id, { path }) },
    el.querySelector("[data-pull]") && { label: "Bring in its marks", run: () => pullMarks(path) },
    SEP,
    { label: "Move to Trash…", danger: true, off: only && `the only copy: ${APP} never trashes the last one`, run: () => trashCopy(path) },
  ] };
}

// A project the paper is in.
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
      leaveSaved();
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
  ["#detail [data-coll-show]", chipMenu],
  ["#detail [data-tag], #side .nav[data-tag]", tagMenu],
  ["#list .hc[data-col]", columnMenu],
  ["#list .row[data-i]", paperMenu],
  ["#side .nav[data-collection]", collectionMenu],
  ["#side .nav[data-saved]", savedMenu],
  ["#side [data-section], #side [data-show-hidden], #side [data-newcoll]", sectionMenu],
];

// The highlighted paper's menu from the keyboard, under its row.
export function openPaperMenu() {
  const row = $("list").querySelector(".row.sel"), menu = row && paperMenu(row);
  if (!menu) return;
  const box = row.getBoundingClientRect();
  openMenu({ x: box.left + 40, y: box.bottom, ...menu, anchor: row, keyboard: true });
}

// --- the buttons that open a menu ----------------------------------------------------------

const POPUPS = {
  // The reading status above a paper's title.
  reading: () => {
    const item = state.items[state.selected];
    return { label: "Reading status", items: item ? [
      ...READ_ORDER.map((status) => ({ label: capital(status), icon: MARKS[status], radio: true,
        on: (item.read_status ?? "unread") === status, run: () => setRead(item, status) })),
      SEP,
      { label: item.queued ? "Take off the queue" : "Put on the queue", key: "q", icon: MARKS.queued, run: () => act("queue") },
    ] : [] };
  },
  // A saved search that you changed.
  save: () => {
    const saved = savedChanged();
    return { label: "Save", items: [
      saved && { label: `Update ${short(saved.name, 40)}`, run: () => updateSaved(saved) },
      { label: "Save as a new one…", run: () => editSaved() },
    ] };
  },
  // Every paper of the project, or what the search found.
  cite: () => {
    const all = state.query ? mainItems() : state.collectionAll ?? state.items;
    const which = state.collection && !state.query ? { name: state.collection } : { work_ids: all.map((i) => i.work_id).filter(Boolean) };
    return { title: `Copy all ${all.length.toLocaleString()} as`, items: [...styleItems(which, { key: false }), SEP,
      citeCommand(all.filter((i) => i.citekey).map((i) => preferredCitekey(i).key))] };
  },
  export: () => {
    const name = state.collection, c = state.collectionInfo?.[name] ?? {}, n = (state.collectionAll ?? state.items).length;
    const none = !n && "it has no papers yet";
    return { label: "Export", items: [
      { label: "Copy BibTeX", off: none, run: () => copyCollectionBibtex(name, n) },
      { label: "Save .bib file…", off: none, run: async () => {
        const text = await collectionBibtex(name);
        if (!text) { sayBad("Nothing to export."); return; }
        saveText(text, `${fileSafe(name)}.bib`, "application/x-bibtex", n);
      } },
      { label: "Save RIS file…", off: none, run: () => saveRis({ name }) },
      SEP,
      c.bib_file && !c.bib_live && { label: `Add to ${c.bib_file.split("/").pop()}`, off: none, run: () => handleWorkspaceAction("append-bib", state, modCtx) },
      c.bib_file && { label: `Keep ${c.bib_file.split("/").pop()} up to date`, on: c.bib_live, run: () => keepBib(c, !c.bib_live) },
      c.bib_problem && { label: "Why it is not up to date…", run: () => openProject({ name, edit: true }) },
      c.folder && { label: "Show folder in Finder", run: () => openCollectionPlace(name, "folder") },
      c.bib_file && { label: "Show .bib in Finder", run: () => openCollectionPlace(name, "bib") },
    ] };
  },
};
// The menu of a [data-popup] button; a second press closes it.
export const openPopup = (name, button) =>
  toggleMenu(button, POPUPS[name](), { alignRight: name !== "reading", keyboard: button.matches(":focus-visible") });

// --- the menu bar -----------------------------------------------------------------------------

const about = (n) => (typeof n === "number" ? n.toLocaleString() : n);
// A list of the sidebar (Go, Triage), with its count.
const listItem = (view, label, count, extra = {}) => ({ label, key: about(count), run: () => goTo(view), radio: true,
  on: state.view === view && !state.collection && !state.context && !state.tag && !savedNow(), ...extra });
const queueItem = (view, label, count) => listItem(view, label, count ?? 0, { off: !count && "nothing there" });

const BAR = {
  File: () => [
    { label: "Add a paper…", key: "a", run: press("a") },
    { label: "Import a list…", run: () => openImport(state.collection ?? "") },
    { label: "Import a folder…", run: chooseImportFolder },
    { label: "Bookmarklet…", run: () => window.open("/bookmarklet", "_blank") },
    SEP,
    { label: "Check the folders now", key: "R", run: press("R") },
    { label: "Folder activity", key: "w", run: press("w") },
    SEP,
    { label: "Settings…", key: ",", run: press(",") },
  ],
  Edit: () => [
    { label: lastUndo() ? `Undo ${short(lastUndo().what, 40)}` : "Undo", key: "u", off: !lastUndo() && "nothing to undo", run: () => undo() },
    SEP,
    { label: "Find", key: "/", run: press("/") },
    { label: "Save this search…", off: savedNow() ? "it is in the sidebar already" : !searchHere() && "nothing is typed in the search field",
      run: () => editSaved() },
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
      { label: "Columns", sub: columnItems },
      SEP,
      { label: "Appearance", sub: appearanceItems },
      { label: "Sidebar and list…", run: () => openSettings("show") },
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
      listItem("skimmed", "Skimmed", p.skimmed ?? 0), listItem("reading", "Reading", p.reading), listItem("read", "Read", p.read),
      listItem("wanted", "No PDF yet", p.wanted), queueItem("aside", "Not papers", p.aside),
      state.sidebar?.searches?.length && { label: "Searches", sub: () => state.sidebar.searches.map((s) => ({ label: short(s.name, 40),
        key: about(state.savedCounts[s.id] ?? ""), radio: true, on: savedNow()?.id === s.id, run: () => openSaved(s.id) })) },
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
      queueItem("copies", "Copies", p.copies), queueItem("renames", "Renames", p.renames),
      queueItem("notices", "Retracted", p.notices), queueItem("updates", "Published since", p.updates),
      SEP,
      // "waiting": macOS is asking whether refs may open Downloads.
      p.downloads === "waiting" ? listItem("downloads", "Downloads", "…") : queueItem("downloads", "Downloads", p.downloads),
      queueItem("inbox", "From coauthors", p.inbox),
    ];
  },
  Help: () => [
    { label: "Keyboard shortcuts", key: "?", run: openShortcuts },
    { label: "Search filters", run: openFilters },
    { label: "Bookmarklet…", run: () => window.open("/bookmarklet", "_blank") },
    SEP,
    { label: `About ${APP}`, run: openAbout },
  ],
};

const THEMES = { "paper-orange": "Paper orange", "paper-blue": "Paper blue", bondi: "Bondi", harbor: "Harbor" };
const MODES = { auto: "Match the Mac", light: "Light", dark: "Dark" };
// Each shows at once, and the menu stays, to try them.
const lookItems = (key, names, extra = () => ({})) => Object.entries(names).map(([value, label]) => ({ label, radio: true,
  on: pref(key) === value, stay: true, run: () => { setPref(key, value); }, ...extra(value) }));
const appearanceItems = () => [
  ...lookItems("mode", MODES),
  SEP,
  ...lookItems("theme", THEMES, (theme) => ({ icon: `<span class="mdot" data-theme="${theme}"></span>` })),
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

  // Text you had selected keeps the browser's menu, to copy it. Asked at the press:
  // Safari selects the word under the pointer by itself before the menu event.
  let selected = false;
  document.addEventListener("pointerdown", (event) => {
    const selection = getSelection();
    selected = Boolean(selection && !selection.isCollapsed && event.target instanceof Node && selection.containsNode(event.target, true));
  }, true);
  document.addEventListener("contextmenu", (event) => {
    const target = event.target;
    if (menuOpen() && target.closest?.(".menusurface")) { event.preventDefault(); return; }
    closeMenu(false);
    if (!(target instanceof Element) || $("onboard") || document.querySelector("dialog:modal")) return;
    if (target.closest("input, textarea, select, [contenteditable]")) return;       // the browser's: paste, spelling
    if (selected) return;
    for (const [selector, build] of MENUS) {
      const el = target.closest(selector);
      if (!el) continue;
      const menu = build(el);
      const anchor = el.closest(".nav, .row, .hc, .loc, .label, .tag") ?? el;
      if (menu && openMenu({ x: event.clientX, y: event.clientY, ...menu, anchor })) {
        event.preventDefault();
        getSelection()?.removeAllRanges();
      }
      return;
    }
  });
}
