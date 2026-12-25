// The list's columns: what each shows, their order, widths and sort, and the pane dividers.

import { $, esc } from "./api.js";
import { authorsShort, renderList, sortItems } from "./list.js";
import { GLYPH, NOTICE_TAG, noticeText, state } from "./state.js";
import { aiName } from "./watch.js";

// --- columns ---------------------------------------------------------------------
// Each column knows its header label, default width (in characters; null = takes
// the remaining space), how to sort, and what to show.
export const last = "￿";      // sorts after every real string: empty values go to the end
// Sort orders for the two glyph columns, as text so every key compares alike.
// Reading: the queue (in queue order), then started, read, unread.
const READ_RANK = { reading: "1", skimmed: "2", read: "3", unread: "4" };
// Status: from the most trustworthy record to the least, then no PDF, not a paper.
const STATUS_RANK = { confirmed: 0, verified: 1, imported: 2, extracted: 3, "needs-review": 4,
  "no-file": 5, confidential: 6, classified: 7 };
export const COLUMNS = {
  rd:      { label: "◐",       width: 1,  fixed: true, align: "center",
             sort: (i) => (i.queued ? (i.queue_priority === "next" ? "00" : "01") + i.queued : READ_RANK[i.read_status] ?? "9"),
             cell: (i) => {
               const status = i.read_status;
               const how = i.read_source === "detected" ? " (from your markup)" : "";
               if (i.queued) {
                 const star = i.queue_priority === "next";
                 const tip = `${star ? "up next · " : ""}queued${status !== "unread" ? `, ${status}` : ""}${i.queue_note ? `: ${i.queue_note}` : ""}`;
                 return `<span class="rd q" title="${esc(tip)}">${star ? "★" : "▸"}</span>`;
               }
               if (status === "reading") return `<span class="rd" title="reading${how}">◐</span>`;
               if (status === "skimmed") return `<span class="rd" title="skimmed">◔</span>`;
               if (status === "read") return `<span class="rd done" title="read${how}">●</span>`;
               return `<span class="rd"></span>`; } },
  st:      { label: "■",       width: 1,  fixed: true, align: "center",
             sort: (i) => STATUS_RANK[i.status] ?? 8,
             // A record in good order (verified, confirmed) gets no mark: the column
             // shows only what wants a look. The tooltip still names the status.
             cell: (i) => { const st = i.status ?? "classified";
               const quiet = st === "verified" || st === "confirmed";
               return `<span class="st ${st}" title="${st}">${quiet ? "" : GLYPH[st] ?? "·"}</span>`; } },
  nt:      { label: "✎",       width: 2,  fixed: true, align: "center",
             sort: (i) => (i.has_note ? "0" : i.marks ? "1" : "2"),
             cell: (i) => {
               const bits = [];
               if (i.has_note) bits.push("has reading note");
               if (i.marks) bits.push(`${i.marks} marks on ${i.marked_pages}p`);
               if (!bits.length) return `<span class="nt"></span>`;
               const glyph = i.has_note ? "✎" : "·";
               return `<span class="nt${i.has_note ? " has" : ""}" title="${esc(bits.join(" · "))}">${glyph}</span>`; } },
  authors: { label: "authors", width: 20, cls: "au", sort: (i) => (i.authors?.[0] ?? last).toLowerCase(),
             text: (i) => authorsShort(i.authors) },
  year:    { label: "year",    width: 5,  cls: "yr", align: "right", sort: (i) => i.year ?? 0, text: (i) => i.year ?? "" },
  title:   { label: "title",   width: null, cls: "ti", sort: (i) => (i.title ?? last).toLowerCase(),
             cell: (i) => {
               const text = i.title ?? i.locations[0]?.path.split("/").pop() ?? "";
               const showQueueHint = (state.view === "queue" || state.collectionFilter === "queued") && (i.queue_note || i.queue_for);
               const hint = showQueueHint
                 ? `<span class="qhint">— ${esc([i.queue_note, i.queue_for && `#${i.queue_for}`].filter(Boolean).join(" · "))}</span>`
                 : i.why ? `<span class="qhint">✦ ${esc(i.why)}</span>` : "";
               const extra = i.has_appendix ? `<span class="apx" title="has an appendix (A opens it)">+appendix</span>` : "";
               const worst = i.notices?.[0];
               const flag = worst ? `<span class="ntc ${worst.kind}" title="${esc(noticeText(worst))} (from Crossref)">${NOTICE_TAG[worst.kind]}</span>` : "";
               return `<span class="ti left">${flag}${esc(text)}${extra}${hint}</span>`; } },
  abbr:    { label: "journal", width: 9,  cls: "ab", sort: (i) => (i.abbr ?? i.venue_label ?? last).toLowerCase(),
             text: (i) => i.abbr ?? i.venue_label ?? "" },
  venue:   { label: "publication", name: "publication", width: 22, cls: "ve",
             sort: (i) => (i.venue_label ?? last).toLowerCase(), text: (i) => i.venue_label ?? "" },
  read_at: { label: "read",    name: "last read", width: 10, cls: "da",
             sort: (i) => i.read_at ?? "", text: (i) => i.read_at ?? "" },
  added:   { label: "added",    width: 10, cls: "da", sort: (i) => i.added_at ?? -Infinity,
             text: (i) => i.added ?? "" },
  modified: { label: "modified", width: 10, cls: "da", sort: (i) => i.modified_at ?? -Infinity,
             text: (i) => i.modified ?? "" },
  in_refs: { label: "in refs", name: "added to refs", width: 10, cls: "da", sort: (i) => i.in_refs_at ?? -Infinity,
             text: (i) => i.in_refs ?? "" },
};
// How a search result was found: = your words, ≈ meaning, ✦ the AI's pick.
// Only listed while you search with words (visibleColumns); sorting by it is
// the search's own ranking.
COLUMNS.mt = { label: "≈", name: "how it matched", width: 1, fixed: true, align: "center",
  sort: (i) => state.raw?.indexOf(i) ?? 0,
  cell: (i) => {
    const [glyph, tip] = i.why ? ["✦", `${aiName()}: ${i.why}`]
      : i.match === "meaning" ? ["≈", "found by meaning: none of your words is in it"]
      : i.match === "both" ? ["=", "matched your words, and by meaning"]
      : i.match === "words" ? ["=", "matched your words"] : ["", ""];
    return `<span class="mt${i.why ? " ai" : ""}" title="${esc(tip)}">${glyph}</span>`; } };
// Words typed in the search bar (not just filters such as #220a or year:2019):
// then the list is ranked by match, not sorted.
export const searchWords = () => state.query.split(/\s+/).some((w) => w && !w.includes(":") && !w.startsWith("#") && w !== "?");
COLUMNS.st.name = "status"; COLUMNS.abbr.name = "journal (abbreviated when known)";
COLUMNS.rd.name = "queue / reading"; COLUMNS.nt.name = "notes & highlights";
export const DEFAULT_LAYOUT = { order: ["rd", "st", "nt", "authors", "year", "title", "abbr", "venue", "read_at", "added", "in_refs", "modified"],
  hidden: ["venue", "read_at", "in_refs", "modified"], widths: {}, sort: null, side: null, detail: null, v: 2 };
// Columns hidden by default since layout version 2. A layout saved before it
// takes them on once; any the user shows again afterwards stay shown.
const HIDDEN_SINCE_V2 = ["venue", "in_refs", "modified"];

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
      const hidden = saved.hidden ?? [];
      if ((saved.v ?? 1) < 2) hidden.push(...HIDDEN_SINCE_V2.filter((id) => !hidden.includes(id)));
      return { ...DEFAULT_LAYOUT, ...saved, order, hidden, v: 2 };
    }
  } catch {}
  return structuredClone(DEFAULT_LAYOUT);
}
export function saveLayout() {
  try { localStorage.setItem("refs-layout", JSON.stringify(layout)); } catch {}
}
export function applyLayout() {
  const root = document.documentElement.style;
  root.setProperty("--cols", visibleColumns().map((id) => COLUMNS[id].width === null
    ? "minmax(30ch, 1fr)"
    // A fixed column ignores any width saved for it earlier.
    : `${COLUMNS[id].fixed ? COLUMNS[id].width : layout.widths[id] ?? COLUMNS[id].width}ch`).join(" "));
  if (layout.side) root.setProperty("--side-w", `${layout.side}px`);
  if (layout.detail) root.setProperty("--detail-w", `${layout.detail}px`);
}
export const visibleColumns = () => [...(searchWords() ? ["mt"] : []),
  ...layout.order.filter((id) => id !== "mt" && !layout.hidden.includes(id))];
export let layout = loadLayout();

// --- header: click to sort, drag to reorder, drag the edge to resize ---------------

let resizing = null;      // { id, startX, startWidth } while a column edge is dragged
let draggedColumn = null;
export const charWidth = (() => {              // width of one character, to convert pixels to ch
  const probe = document.createElement("span");
  probe.textContent = "0000000000";
  probe.style.cssText = "position:absolute;visibility:hidden;font:inherit";
  document.body.appendChild(probe);
  const width = probe.getBoundingClientRect().width / 10;
  probe.remove();
  return width || 8;
})();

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
  resizing = { id, startX: event.clientX, startWidth: layout.widths[id] ?? COLUMNS[id].width };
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

// --- columns menu: show or hide each column -----------------------------------------

export function renderColumnMenu() {
  $("colmenu").innerHTML = layout.order.map((id) => {
    const shown = !layout.hidden.includes(id);
    const name = COLUMNS[id].name ?? COLUMNS[id].label;
    return `<div data-col="${id}" class="${shown ? "" : "off"}">[${shown ? "x" : " "}] ${esc(name)}</div>`;
  }).join("");
}
$("colbutton").addEventListener("click", (event) => {
  event.stopPropagation();
  renderColumnMenu();
  $("colmenu").hidden = !$("colmenu").hidden;
});
$("colmenu").addEventListener("click", (event) => {
  event.stopPropagation();                       // keep the menu open while toggling
  const id = event.target.closest("[data-col]")?.dataset.col;
  if (!id) return;
  showColumn(id, layout.hidden.includes(id));
  renderColumnMenu();
});
export function showColumn(id, on) {
  // Never hide the last visible column.
  if (!on && visibleColumns().length === 1) return;
  layout.hidden = on ? layout.hidden.filter((x) => x !== id) : [...new Set([...layout.hidden, id])];
  if (layout.sort && layout.hidden.includes(layout.sort.col)) { layout.sort = null; sortItems(); }
  saveLayout(); applyLayout(); renderList();
}
document.addEventListener("click", () => { $("colmenu").hidden = true; $("watchpanel").hidden = true; });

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
    const delta = (event.clientX - resizing.startX) / charWidth;
    layout.widths[resizing.id] = Math.max(1, Math.round(resizing.startWidth + delta));
    applyLayout();
  } else if (splitting) {
    const box = document.querySelector("main").getBoundingClientRect();
    const width = splitting === "side" ? event.clientX - box.left : box.right - event.clientX;
    layout[splitting] = Math.round(Math.max(120, Math.min(box.width * 0.6, width)));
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
