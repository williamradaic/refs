// The list's columns: what each shows, their order, widths and sort, and the pane dividers.

import { $, esc } from "./api.js";
import { APP } from "./brand.js";
import { MARKS } from "./icons.js";
import { authorsShort, renderList, sortItems } from "./list.js";
import { inCell } from "./projects.js";
import { GLYPH, NOTICE_TAG, noticeText, state } from "./state.js";
import { wordsKept } from "./words.js";

// --- columns ---------------------------------------------------------------------
// Each column knows its header label, default width (in pixels; null = takes the
// remaining space), how to sort, and what to show.
export const last = "￿";      // sorts after every real string: empty values go to the end
// Sort orders for the two glyph columns, as text so every key compares alike.
// Reading: the queue (in queue order), then started, read, unread.
const READ_RANK = { reading: "1", skimmed: "2", read: "3", unread: "4" };
// Status: from the most trustworthy record to the least, then no PDF, not a paper.
const STATUS_RANK = { confirmed: 0, verified: 1, imported: 2, extracted: 3, "needs-review": 4,
  "no-file": 5, confidential: 6, classified: 7 };
export const COLUMNS = {
  rd:      { label: "", name: "reading", width: 32, fixed: true, align: "center",
             sort: (i) => (i.queued ? (i.queue_priority === "next" ? "00" : "01") + i.queued : READ_RANK[i.read_status] ?? "9"),
             cell: (i) => {
               const status = i.read_status, how = i.read_source === "detected" ? ", from your marks in the PDF" : "";
               if (i.queued) {
                 const tip = [i.queue_priority === "next" ? "Up next" : "Queued", status !== "unread" && status, i.queue_note].filter(Boolean).join(", ");
                 return `<span class="rd${i.queue_priority === "next" ? " next" : ""}" title="${esc(tip)}">${MARKS.queued}</span>`;
               }
               return status && status !== "unread"
                 ? `<span class="rd" title="${esc(status[0].toUpperCase() + status.slice(1) + how)}">${MARKS[status] ?? ""}</span>` : `<span class="rd"></span>`; } },
  st:      { label: "", name: "record status", width: 32,  fixed: true, align: "center",
             sort: (i) => STATUS_RANK[i.status] ?? 8,
             // A record in good order (verified, confirmed) gets no mark: the column
             // shows only what wants a look. The tooltip still names the status.
             cell: (i) => { const st = i.status ?? "classified";
               const quiet = st === "verified" || st === "confirmed";
               return `<span class="st ${st}" title="${st}">${quiet ? "" : GLYPH[st] ?? "·"}</span>`; } },
  nt:      { label: "", name: "notes and highlights", width: 32,  fixed: true, align: "center",
             sort: (i) => (i.has_note ? "0" : i.marks ? "1" : "2"),
             cell: (i) => {
               const bits = [i.has_note && "Has a note", i.marks && `${i.marks} marks on ${i.marked_pages} pages`].filter(Boolean);
               return `<span class="nt" title="${esc(bits.join(", "))}">${i.has_note ? "✎" : i.marks ? "·" : ""}</span>`; } },
  authors: { label: "Authors", width: 172, cls: "au", sort: (i) => (i.authors?.[0] ?? last).toLowerCase(),
             text: (i) => authorsShort(i.authors) },
  year:    { label: "Year",    width: 48,  cls: "yr", align: "right", sort: (i) => i.year ?? 0, text: (i) => i.year ?? "" },
  title:   { label: "Title",   width: null, cls: "ti", sort: (i) => (i.title ?? last).toLowerCase(),
             cell: (i) => {
               const text = i.title ?? i.locations[0]?.path.split("/").pop() ?? "";
               const queue = (state.view === "queue" || state.collectionFilter === "queued") && (i.queue_note || i.queue_for);
               const hint = queue ? [i.queue_note, i.queue_for && `#${i.queue_for}`].filter(Boolean).join(", ") : i.why ?? "";
               return `<span class="ti${i.title ? "" : " file"}" title="${esc(text)}">${flags(i)}${markWords(text)}${
                 hint ? `<span class="hint">${esc(hint)}</span>` : ""}</span>`; } },
  abbr:    { label: "Journal", width: 80,  cls: "ab", sort: (i) => (i.abbr ?? i.venue_label ?? last).toLowerCase(),
             text: (i) => i.abbr ?? i.venue_label ?? "" },
  // Where it belongs: the first project by name, the others by icon. In a project
  // with parts, the part.
  in:      { label: "In", name: "projects", width: 164, cls: "in",
             sort: (i) => (partOf(i) ?? i.collections?.[0] ?? last).toLowerCase(),
             cell: (i, ctx) => `<span class="in">${(ctx?.parts ?? hasParts()) ? esc(partOf(i) ?? "") : inCell(others(i))}</span>` },
  venue:   { label: "Publication", width: 168, cls: "ve",
             sort: (i) => (i.venue_label ?? last).toLowerCase(), text: (i) => i.venue_label ?? "" },
  read_at: { label: "Read",    name: "last read", width: 72, cls: "da", align: "right",
             sort: (i) => i.read_at ?? "", text: (i) => dayShort(i.read_at) },
  added:   { label: "Added",    width: 72, cls: "da", align: "right", sort: (i) => i.added_at ?? -Infinity,
             text: (i) => dayShort(i.added) },
  modified: { label: "Modified", width: 88, cls: "da", align: "right", sort: (i) => i.modified_at ?? -Infinity,
             text: (i) => dayShort(i.modified) },
  in_refs: { label: `In ${APP}`, name: `added to ${APP}`, width: 96, cls: "da", align: "right", sort: (i) => i.in_refs_at ?? -Infinity,
             text: (i) => dayShort(i.in_refs) },
};

// A day in a column: the month and day this year, the year and month before.
const thisYear = String(new Date().getFullYear());
export const dayShort = (iso) => (!iso ? "" : iso.startsWith(thisYear) ? iso.slice(5, 10) : iso.slice(0, 7));

// The part of the shown collection a paper is in ("mortgages" of household-debt/mortgages).
export function partOf(item) {
  const name = state.collection && (item.collections ?? []).find((n) => n.startsWith(state.collection + "/"));
  return name ? state.collectionInfo?.[name]?.label ?? name.slice(state.collection.length + 1) : null;
}
let partsCollection = null, partsInfo = null, partsResult = false;
export function hasParts() {
  if (!state.collection) return false;
  if (partsCollection === state.collection && partsInfo === state.collectionInfo) return partsResult;
  partsCollection = state.collection;
  partsInfo = state.collectionInfo;
  const prefix = state.collection + "/";
  partsResult = Object.keys(partsInfo ?? {}).some((n) => n.startsWith(prefix));
  return partsResult;
}
// Its collections, without the one being shown (the heading says that one), and without a
// collection when one of its parts is there too.
const others = (item) => (item.collections ?? []).filter((n) => n !== state.collection
  && !item.collections.some((m) => m.startsWith(n + "/")));

// What the title says before itself: a retraction, a record to check, no PDF. The status
// column, when shown, has the last two.
function flags(item) {
  const worst = item.notices?.[0], words = [];
  if (worst) words.push([worst.kind === "corrected" ? "" : "bad", NOTICE_TAG[worst.kind], `${noticeText(worst)}, from Crossref`]);
  if (layout.hidden.includes("st")) {
    if (item.status === "needs-review") words.push(["bad", "Check", "The PDF and the best registry match disagree"]);
    if (!item.locations?.length && state.view !== "wanted") words.push(["", "No PDF", `${APP} has the record, but no PDF`]);
  }
  if (item.has_appendix) words.push(["", "+ App.", "Has an appendix: A opens it"]);
  return words.map(([kind, word, tip]) => `<span class="flag ${kind}" title="${esc(tip)}">${esc(word)}</span>`).join("");
}

// The words of the search, marked where they are in a title: whole words that hold the stem of
// a typed one ("attention" marks "Inattentive").
let stems = null, stemsOf = null;
function markWords(text) {
  if (stemsOf !== state.query) {
    stemsOf = state.query;
    const typed = searchWords() ? wordsKept(state.query).toLowerCase().split(/[\s"?]+/).filter((w) => w.length > 2 && !/[:#]/.test(w)) : [];
    stems = typed.length ? new RegExp(`[\\p{L}\\p{N}]*(?:${typed.map((w) =>
      (w.length > 6 ? w.replace(/(ations?|ions?|ives?|ings?|ness|ment|ed|es|s|e)$/, "") : w).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})[\\p{L}\\p{N}]*`, "giu") : null;
  }
  if (!stems) return esc(text);
  let html = "", at = 0;
  for (const hit of text.matchAll(stems)) {
    html += esc(text.slice(at, hit.index)) + `<mark>${esc(hit[0])}</mark>`;
    at = hit.index + hit[0].length;
  }
  return html + esc(text.slice(at));
}
// Words typed in the search bar (not just filters such as #220a or year:2019):
// then the list is ranked by match, not sorted.
export const searchWords = () => wordsKept(state.query).split(/\s+/).some((w) => w && !w.includes(":") && !w.startsWith("#") && w !== "?");
COLUMNS.abbr.name = "journal";
export const DEFAULT_LAYOUT = { order: ["rd", "st", "nt", "authors", "year", "title", "abbr", "venue", "in", "read_at", "added", "in_refs", "modified"],
  hidden: ["st", "nt", "venue", "read_at", "in_refs", "modified"], widths: {}, sort: null, side: null, detail: null, v: 3 };

// Column order, widths, sort and pane sizes are remembered in this browser.
function loadLayout() {
  try {
    const saved = JSON.parse(localStorage.getItem("refs-layout"));
    if (saved?.order) {
      // Keep the saved order, drop columns that no longer exist, and put any
      // column added to the app since the layout was saved where it goes by
      // default: right after the column it follows there (or first).
      const order = saved.order.filter((id) => id in COLUMNS);
      DEFAULT_LAYOUT.order.forEach((id, at) => {
        if (order.includes(id)) return;
        const before = DEFAULT_LAYOUT.order.slice(0, at).reverse().find((x) => order.includes(x));
        order.splice(before ? order.indexOf(before) + 1 : 0, 0, id);
      });
      // Before version 3 widths were in characters, and the marks had columns of their own:
      // such a layout keeps its order and what it hides, and takes the rest from here.
      if ((saved.v ?? 1) < 3) {
        const hidden = [...new Set([...(saved.hidden ?? []), ...DEFAULT_LAYOUT.hidden])];
        return { ...structuredClone(DEFAULT_LAYOUT), order, hidden, sort: COLUMNS[saved.sort?.col] ? saved.sort : null };
      }
      return { ...DEFAULT_LAYOUT, ...saved, order, hidden: saved.hidden ?? [] };
    }
  } catch {}
  return structuredClone(DEFAULT_LAYOUT);
}
export function saveLayout() {
  try { localStorage.setItem("refs-layout", JSON.stringify(layout)); } catch {}
}
export function applyLayout() {
  const root = document.documentElement.style;
  const ids = visibleColumns(), tight = titleRoom(ids, listWidth) < TITLE_ROOM;
  root.setProperty("--cols", ids.map((id) => COLUMNS[id].width === null ? "minmax(160px, 1fr)"
    : `${tight && id === "authors" ? Math.min(widthOf(id), 124) : widthOf(id)}px`).join(" "));
  if (layout.side) root.setProperty("--side-w", `${layout.side}px`);
  if (layout.detail) root.setProperty("--detail-w", `${layout.detail}px`);
}
const widthOf = (id) => (COLUMNS[id].fixed ? COLUMNS[id].width : layout.widths[id] ?? COLUMNS[id].width);
// In a narrow list, what the title needs less goes first: these leave, in this order (the one
// you sort by last), until the title has room. They come back with the space.
const LEAVE_FIRST = ["in_refs", "modified", "added", "read_at", "venue", "abbr"];
const TITLE_ROOM = 180;
let listWidth = $("list").clientWidth || Infinity;
const titleRoom = (ids, width) => width - ids.reduce((sum, id) => sum + (widthOf(id) ?? 0), 0);
function fitColumns(ids, width, sorted = null) {
  const leave = LEAVE_FIRST.filter((id) => id !== sorted).concat(LEAVE_FIRST.includes(sorted) ? [sorted] : []);
  for (const id of leave) {
    if (titleRoom(ids, width) >= TITLE_ROOM) break;
    ids = ids.filter((x) => x !== id);
  }
  return ids;
}
export const visibleColumns = () => fitColumns(layout.order.filter((id) => !layout.hidden.includes(id)), listWidth, layout.sort?.col);
export let layout = loadLayout();
new ResizeObserver(() => {
  const before = visibleColumns().join();
  listWidth = $("list").clientWidth;
  if ($("listtop") && visibleColumns().join() !== before) renderList();
}).observe($("list"));

// --- header: click to sort, drag to reorder, drag the edge to resize ---------------

let resizing = null;      // { id, startX, startWidth } while a column edge is dragged
let draggedColumn = null;
$("list").addEventListener("click", (event) => {
  const head = event.target.closest(".hc");
  if (!head || event.target.closest(".grip")) return;
  // Cycle: ascending, descending, back to the default order.
  const id = head.dataset.col, current = layout.sort;
  setSort(current?.col !== id ? { col: id, dir: "asc" }
    : current.dir === "asc" ? { col: id, dir: "desc" } : null);
});

// Sort the list by a column ({col, dir}), or null for the default order.
export function setSort(sort) {
  if (searchWords()) state.sortedSearch = Boolean(sort);   // a column chosen during a search wins over the ranking
  layout.sort = sort;
  saveLayout();
  const keep = state.items[state.selected]?.id;
  sortItems();
  state.selected = Math.max(0, state.items.findIndex((i) => i.id === keep));
  renderList();
}

$("list").addEventListener("pointerdown", (event) => {
  const grip = event.target.closest(".grip");
  if (!grip) return;
  event.preventDefault();
  const id = grip.dataset.col;
  const order = visibleColumns();
  resizing = { id, startX: event.clientX, startWidth: layout.widths[id] ?? COLUMNS[id].width,
               way: order.indexOf(id) > order.indexOf("title") ? -1 : 1 };
  document.body.classList.add("dragging");
});
$("list").addEventListener("dragstart", (event) => {
  const head = event.target.closest(".hc");
  if (!head || resizing) { event.preventDefault(); return; }
  draggedColumn = head.dataset.col;
  event.dataTransfer.effectAllowed = "move";
});
$("list").addEventListener("dragover", (event) => {
  if (draggedColumn && event.target.closest(".hc")) event.preventDefault();
});
$("list").addEventListener("drop", (event) => {
  const target = event.target.closest(".hc");
  if (!draggedColumn || !target || target.dataset.col === draggedColumn) return;
  event.preventDefault();
  const order = layout.order.filter((id) => id !== draggedColumn);
  order.splice(order.indexOf(target.dataset.col), 0, draggedColumn);
  layout.order = order;
  draggedColumn = null;
  saveLayout(); applyLayout(); renderList();
});

// --- show or hide a column (the menus) ------------------------------------------------

export function showColumn(id, on) {
  if (!on && visibleColumns().length === 1) return;      // never the last one
  layout.hidden = on ? layout.hidden.filter((x) => x !== id) : [...new Set([...layout.hidden, id])];
  if (layout.sort && layout.hidden.includes(layout.sort.col)) { layout.sort = null; sortItems(); }
  saveLayout(); applyLayout(); renderList();
}
// Which columns show, their order and widths as they came. The sort and the panels' widths stay.
export function resetColumns() {
  const { order, hidden } = structuredClone(DEFAULT_LAYOUT);
  Object.assign(layout, { order, hidden, widths: {} });
  if (layout.sort && hidden.includes(layout.sort.col)) { layout.sort = null; sortItems(); }
  saveLayout(); applyLayout(); renderList();
}

// --- pane dividers -----------------------------------------------------------------

let splitting = null;     // "side" or "detail" while a divider is dragged
for (const divider of document.querySelectorAll(".split")) {
  divider.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    resizing = null;
    splitting = divider.dataset.pane;
    document.body.classList.add("dragging");
  });
}
window.addEventListener("pointermove", (event) => {
  if (resizing) {
    // A column after the title grows to the left: its grip is on that side.
    const delta = (event.clientX - resizing.startX) * resizing.way;
    layout.widths[resizing.id] = Math.max(40, Math.round(resizing.startWidth + delta));
    applyLayout();
  } else if (splitting) {
    const box = document.querySelector("main").getBoundingClientRect();
    const width = splitting === "side" ? event.clientX - box.left : box.right - event.clientX;
    const [least, most] = splitting === "side" ? [150, 400] : [300, box.width * 0.6];
    layout[splitting] = Math.round(Math.max(least, Math.min(most, width - 8)));
    applyLayout();
  }
});
window.addEventListener("pointerup", () => {
  if (resizing || splitting) saveLayout();
  // Clear on the next tick, so the click that ends a resize does not also sort.
  setTimeout(() => { resizing = null; }, 0);
  splitting = null;
  document.body.classList.remove("dragging");
});
