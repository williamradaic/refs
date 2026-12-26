// The list of papers: loading it, drawing it, choosing a row.

import { act } from "./actions.js";
import { aiName, watchStatus } from "./activity.js";
import { $, esc, get, say, sayBad } from "./api.js";
import { markRow, paintMarks } from "./batch.js";
import { APP } from "./brand.js";
import { COLUMNS, applyLayout, hasParts, last, layout, searchWords, visibleColumns } from "./columns.js";
import { renderDetail } from "./detail.js";
import { partsHtml } from "./detail_extras.js";
import { emptyHtml, listAlerts } from "./empty.js";
import { ICONS } from "./icons.js";
import { pickedPaper } from "./panels.js";
import { pushHash } from "./router.js";
import { placeFilters, savedChanged, savedNow, searchHere } from "./searches.js";
import { markSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { TRIAGE_VIEWS } from "./triage.js";
import { REVIEW_VIEWS } from "./views.js";
import { sentence } from "./words.js";
import { filterCollectionItems, renderCollectionBar } from "./workspace.js";

// --- list ------------------------------------------------------------------------

export function authorsShort(names) {
  if (!names?.length) return "";
  return names.length > 3 ? `${names[0]} et al.` : names.join(", ");
}

// Every load of the list gets a number; an answer that arrives after a newer
// load started is dropped, and any in-flight search fetch is cancelled, so a
// slow search never wastes work or overwrites the view you switched to.
export let listToken = 0;
let searchAbort = null;
const COLLATOR = new Intl.Collator();

// `ask`: "off" while typing (local search only, instant); "auto" on Enter, which
// lets the server ask the AI when the query reads like a description and the
// local results look unsure, or when it starts with "?".
export async function search(keepId = null, ask = "off") {
  const token = ++listToken;
  searchAbort?.abort();
  searchAbort = null;
  state.unidentified = null;
  if (!TRIAGE_VIEWS.has(state.view)) state.triage = null;      // leaving triage: next time it opens at the top
  if (!state.query) state.savedId = null;
  if (state.query !== state.lastQuery) {                       // a new search: ranked again, ≈ shown or not
    state.lastQuery = state.query; state.sortedSearch = false;
    markSidebar();                                             // a saved search, or no longer one
  }
  if (REVIEW_VIEWS[state.view] && !state.context && !state.tag && !state.collection) {
    pushHash(state, null);
    return REVIEW_VIEWS[state.view](token);
  }
  // The sidebar selection becomes ordinary filters, beside the typed query.
  const url = `/api/search?q=${encodeURIComponent(state.query)}&within=${encodeURIComponent(placeFilters().join(" "))}&view=${state.view}` +
    `&ask=${ask}&inside=1`;
  const controller = new AbortController();
  searchAbort = controller;
  // Asking the AI takes a few seconds: say so if the answer is slow to come.
  let showedBusy = false;
  const waiting = ask !== "off" && setTimeout(() => { showedBusy = true; say(`Asking ${aiName()} …`, 0); }, 400);
  let data;
  try {
    data = await get(url, controller.signal);
  } catch (error) {
    clearTimeout(waiting);
    if (error?.name === "AbortError") { if (showedBusy) say(""); return; }
    if (token === listToken) sayBad(`${APP} is not answering.`);
    else if (showedBusy) say("");
    return;
  }
  clearTimeout(waiting);
  if (token !== listToken) { if (showedBusy) say(""); return; }
  if (state.collection) {
    state.collectionAll = data.items;
    state.raw = filterCollectionItems(data.items, state.collectionFilter);
  } else {
    state.collectionAll = null;
    state.raw = data.items;                 // the server's order, kept for "no sort"
  }
  // The main list ends with the PDFs not identified yet, so none is out of sight.
  const main = state.view === "all" && !state.collection && !state.context && !state.tag;
  state.unidentified = main ? data.unidentified ?? null : null;
  state.asked = Boolean(data.asked);      // the AI chose this order: keep it unsorted
  state.insideTotal = data.inside ?? 0;   // papers with the words only inside their PDF
  state.searchError = data.error ?? "";
  state.better = data.better ?? null;     // a slip of the keyboard, and what was probably meant
  if (data.error) sayBad(data.error);
  else if (data.message) say(sentence(data.message), 9000);
  else if (ask !== "off") say("");
  sortItems();
  for (const item of state.items) if (state.marked.has(item.id)) state.marked.set(item.id, item);
  const kept = keepId ? state.items.findIndex((i) => i.id === keepId) : -1;
  state.selected = Math.max(0, kept);
  pushHash(state, state.items[state.selected]?.work_id ?? null, Boolean(keepId));
  renderList();
  renderDetail();
}

// Where a paper sits in the reading list being shown: {order, label, heading}.
// In a project: the part it is in (219a/public-economics, ordered and labelled
// by the project's details), else "other", last.
const pad = (n) => (n != null ? String(n).padStart(2, "0") + " " : "");
const TRAILING_NUM = /\b0*(\d+)$/;
function groupOf(item) {
  const part = (item.collections ?? []).find((n) => n.startsWith(state.collection + "/"));
  if (!part) return { order: 999, label: "", heading: "other" };
  const info = state.collectionInfo?.[part] ?? {};
  const label = info.label ?? part.slice(state.collection.length + 1).replace(/-/g, " ");
  // "Week 3" says its number already.
  const match = info.order != null ? TRAILING_NUM.exec(label) : null;
  const numbered = Boolean(match && Number(match[1]) === Number(info.order));
  return { order: info.order ?? 500, label, heading: (numbered ? "" : pad(info.order)) + label };
}

// The sort in use: the column you chose, or newest first; none where the order says something
// already (a search's ranking, a reading list, the queue).
const NEWEST = { col: "added", dir: "desc" };
export function shownSort() {
  if (state.asked || (searchWords() && !state.sortedSearch)) return null;
  if (layout.sort) return layout.sort;
  if (state.query || state.view === "queue") return null;
  return state.collection && (state.collectionFilter === "queued" || hasParts()) ? null : NEWEST;
}

export function sortItems() {
  const raw = state.raw ?? [];
  const chosen = shownSort();
  if (chosen) {
    const key = COLUMNS[chosen.col].sort, direction = chosen.dir === "desc" ? -1 : 1;
    const decorated = raw.map((item) => ({ item, k: key(item), who: (item.authors?.[0] ?? last).toLowerCase() }));
    decorated.sort((a, b) => (a.k < b.k ? -direction : a.k > b.k ? direction
      : COLLATOR.compare(a.who, b.who) || (a.item.year ?? 9999) - (b.item.year ?? 9999)));
    state.items = decorated.map((d) => d.item);
    // Those found only inside their PDF keep their place, after the others.
    state.items = [...state.items.filter((i) => !insideOnly(i)), ...state.items.filter(insideOnly)];
  } else if (state.collection && state.collectionFilter === "queued" && !state.query) {
    state.items = [...raw].sort((a, b) =>
      Number(a.queue_priority !== "next") - Number(b.queue_priority !== "next")
      || (a.queued ?? "").localeCompare(b.queued ?? ""));
  } else if (state.collection && !state.query) {
    // A collection: like a reading list, part by part (groupOf), each part's
    // papers in the server's order.
    const decorated = raw.map((item, idx) => ({ item, g: groupOf(item), idx }));
    decorated.sort((a, b) => a.g.order - b.g.order || COLLATOR.compare(a.g.label, b.g.label) || a.idx - b.idx);
    state.items = decorated.map((d) => d.item);
  } else {
    state.items = [...raw];
  }
  if (state.unidentified) state.items = [...state.items, ...state.unidentified.items];
}

// Found only by the words inside its PDF (fulltext.py): listed after the others, with the sentence.
export const insideOnly = (item) => item.match === "text";
// What "all" means for a search: those found by title, summary or subject, if there are any.
export function mainItems() {
  const main = listed().filter((i) => !insideOnly(i));
  return main.length ? main : listed();
}
// The list without its last part, the PDFs not identified yet.
const listed = () => state.items.slice(0, state.items.length - (state.unidentified?.items.length ?? 0));
function insideHead() {
  const shown = listed().filter(insideOnly).length, reading = watchStatus?.texts;
  return `<div class="topic">Inside the PDFs · ${papers(state.insideTotal)}${
    state.insideTotal > shown ? `, the best ${shown} listed` : ""}${reading ? ` · ${(reading.total - reading.done).toLocaleString()} PDFs still to read` : ""}</div>`;
}

// The heading of that last part of the list: how many, why, and what to do.
function unidentifiedHead(u) {
  const count = state.query ? `${u.matching.toLocaleString()} of ${u.total.toLocaleString()}` : u.total.toLocaleString();
  const them = u.total === 1 ? "it" : "them";
  const cost = u.local ? "free" : u.dollars < 0.01 ? "under $0.01" : `about $${u.dollars.toFixed(2)}`;
  const busy = watchStatus?.progress && ["reading", "filing"].includes(watchStatus.progress.stage);
  let text, button = "";
  if (busy) text = `${APP} is working on this now.`;
  else if (u.key) {
    text = `${APP} knows ${u.total === 1 ? "this PDF" : "these PDFs"} only by file name.`;
    button = `<button class="btn" data-unid="all">Identify with ${esc(aiName())} (${cost})</button>`;
  } else if (u.untried) {
    text = `${APP} knows ${u.total === 1 ? "this PDF" : "these PDFs"} only by file name.`;
    button = `<button class="btn" data-unid="all">Look up by printed number (free)</button>`;
  } else {
    text = `${u.total === 1 ? "It prints" : "They print"} no DOI, arXiv or NBER number ${APP} could match. ${
      u.local ? `Once you choose one, a model on this Mac can read ${them}.` : `With an API key, ${esc(aiName())} can read ${them} (${cost}).`}`;
    button = `<button class="btn" data-unid="key">${u.local ? "Choose a model…" : "Add a key…"}</button>`;
  }
  if (!u.watching && button && !button.includes(`"key"`)) button = `Run <code>refs process --all</code> to identify ${them}.`;
  const hidden = u.matching - u.items.length;
  return `<div class="topic">Not identified yet · ${count}</div>
    <div class="unid"><span>${text}${hidden > 0 ? ` The first ${u.items.length} are listed.` : ""}${button.startsWith("Run") ? ` ${button}</span>` : `</span>${button}`}</div>`;
}

function renderHead() {
  const sorted = shownSort(), ids = visibleColumns(), middle = ids.indexOf("title");
  return `<div class="head">` + ids.map((id, n) => {
    const column = COLUMNS[id];
    const arrow = sorted?.col === id ? `<i>${ICONS[sorted.dir]}</i>` : "";
    const label = id === "in" && hasParts() ? "Part" : column.label;
    // The handle is on the side away from the window's edge; none on the column that takes the
    // rest, nor on the one-mark columns.
    const grip = column.width === null || column.fixed ? "" : `<b class="grip${n < middle ? " end" : ""}" data-col="${id}"></b>`;
    return `<span class="hc ${column.align ?? "left"}${sorted?.col === id ? " sorted" : ""}" draggable="true" data-col="${id}"
      title="${esc(`Sort by ${column.name ?? label.toLowerCase()}. Drag to move`)}">${esc(label)}${arrow}${grip}</span>`;
  }).join("") + `</div>`;
}

// The bar over a list: what it is, a note beside it, and what to do with it (HTML).
export const barHtml = (title, note = "", buttons = "") => `<div class="listbar" id="listbar">${title}${
  note ? `<span class="dim">${note}</span>` : ""}<span class="space"></span>${buttons}</div>`;

const papers = (n) => `${n.toLocaleString()} ${n === 1 ? "paper" : "papers"}`;
export const citeAllHtml = `<span class="btn-split"><button class="btn" data-ws="cite-all">Cite all</button><button class="btn"
  data-popup="cite" aria-label="Choose a citation style" aria-haspopup="menu">${ICONS.down}</button></span>`;

// The words a mistyped search probably meant, to show.
export const meant = () => state.better.words.join(" ");

// Keeps the search in the sidebar. One you opened from there and changed can also be saved in its place.
function saveHtml() {
  if (savedNow() || !searchHere()) return "";
  return savedChanged() ? `<button class="btn" data-popup="save" aria-haspopup="menu">Save ${ICONS.down}</button>`
    : `<button class="btn" data-ws="save-search">Save…</button>`;
}

// Rows ticked, a search, or a project each have a bar; the plain list has none.
function topBar() {
  if (state.marked.size) {
    return barHtml(`<strong>${state.marked.size} selected</strong>`, "", `<button class="btn" data-batch="collect">Add to… <kbd>#</kbd></button><button class="btn" data-batch="tag">Tag… <kbd>T</kbd></button>
      <button class="btn" data-batch="queue">Queue</button><button class="btn" data-batch="read">Mark read</button>
      <button class="btn" data-batch="clear">Clear <kbd>esc</kbd></button>`);
  }
  if (state.query) {
    const by = (kinds) => listed().filter((i) => kinds.includes(i.match)).length;
    const words = by(["words", "both"]), meaning = by(["meaning"]);
    const how = state.asked ? `ranked by ${esc(aiName())}`
      : words && meaning ? `${words} with the words, ${meaning} on the subject` : meaning ? "on the subject, without the words" : "";
    const inside = by(["text"]), main = listed().length - inside;
    const also = inside && (main ? `${state.insideTotal.toLocaleString()} more inside the PDFs` : "with the words inside the PDF");
    const better = state.better && main ? `<button class="btn" data-ws="better">Did you mean ${esc(meant())}?</button>` : "";
    return barHtml(`<strong>${papers(main || state.insideTotal)}</strong>`,
      [state.collection && `in ${esc(state.collection)}`, how, also].filter(Boolean).join(", "),
      better + saveHtml() + (state.items.length ? citeAllHtml : "") + `<button class="btn" data-ws="clear-search">Clear <kbd>esc</kbd></button>`);
  }
  return state.collection ? renderCollectionBar(state) : "";
}
// Redraw only the bar (rows ticked or unticked).
export function drawBar() {
  if ($("listtop")) $("listtop").innerHTML = topBar() + renderHead();
  drawCount();
}

function drawCount() {
  const unid = state.unidentified, n = state.items.length - (unid?.items.length ?? 0);
  $("count").textContent = state.marked.size ? `${state.marked.size} selected · . for the full menu`
    : `${papers(n)}${unid?.matching ? ` · ${unid.matching.toLocaleString()} not identified` : ""}`;
}

// Under a paper found inside its PDF: the page and the sentence, from the title's column on.
const saidHtml = (said, column) => `<span class="said" style="grid-column: ${column} / -1"><b>${
  said.appendix ? `${esc(said.appendix)}, ` : ""}p. ${said.page}</b>${partsHtml(said.parts)}</span>`;

// A long list is drawn a part at a time, as you scroll: `drawRest` draws rows up to a number.
const PART = 400;
let drawn = 0, drawRest = null;

export function renderList() {
  const items = state.items, unid = state.unidentified, firstUnid = unid ? items.length - unid.items.length : -1;
  applyLayout();
  drawCount();
  const chunks = [`<div id="listtop" class="listtop">${topBar()}${renderHead()}</div>`, listAlerts()];
  // Drawn again where you are, not from the top: what was drawn stays drawn.
  const before = $("list").scrollTop > 0 ? drawn : 0;
  drawn = 0;
  drawRest = null;
  if (!items.length) {
    $("list").innerHTML = chunks.join("") + emptyHtml();
    return;
  }
  // Headings: the queue's "up next", or the parts of a reading list.
  const inQueue = (state.view === "queue" || state.collectionFilter === "queued") && !state.query && !layout.sort;
  const hasUpNext = inQueue && items.some((i) => i.queue_priority === "next");
  const parts = hasParts();
  const grouped = !inQueue && !state.query && !layout.sort && parts;
  const cellCtx = { parts };
  const cols = visibleColumns().map((id) => COLUMNS[id]), titleAt = visibleColumns().indexOf("title") + 1;
  let lastTopic;
  const rows = (upTo) => {
    const chunks = [];
    for (let i = drawn; i < upTo; i++) {
      const item = items[i];
      if (i === firstUnid) chunks.push(unidentifiedHead(unid));
      if (i !== firstUnid && !(unid && i > firstUnid) && insideOnly(item) && !(i && insideOnly(items[i - 1]))) chunks.push(insideHead());
      const heading = i >= firstUnid && unid ? lastTopic
        : hasUpNext ? (item.queue_priority === "next" ? "Up next" : "Later") : grouped ? groupOf(item).heading : lastTopic;
      if (heading !== lastTopic) {
        lastTopic = heading;
        chunks.push(`<div class="topic">${esc(heading)}</div>`);
      }
      let row = `<div class="row${i === state.selected ? " sel" : ""}${state.marked.has(item.id) ? " mk" : ""}" data-i="${i}">`;
      for (const column of cols) {
        row += column.cell ? column.cell(item, cellCtx)
          : `<span class="${column.cls} ${column.align ?? "left"}">${esc(column.text(item))}</span>`;
      }
      if (item.passage) row += saidHtml(item.passage, titleAt);
      chunks.push(row + `</div>`);
    }
    drawn = upTo;
    return chunks.join("");
  };
  const first = Math.min(items.length, Math.max(PART, before, state.selected + PART / 2));
  $("list").innerHTML = chunks.join("") + rows(first);
  drawRest = (upTo) => {
    if (items === state.items && upTo > drawn) $("list").insertAdjacentHTML("beforeend", rows(Math.min(items.length, upTo)));
  };
}
$("list").addEventListener("scroll", () => {
  const box = $("list");
  if (drawRest && drawn < state.items.length && box.scrollTop + 3 * box.clientHeight > box.scrollHeight) drawRest(drawn + PART);
}, { passive: true });

export function select(i, scroll = true) {
  if (!state.items.length || !Number.isInteger(i)) return;
  const next = Math.max(0, Math.min(state.items.length - 1, i));
  state.selected = next;
  if (next >= drawn) drawRest?.(next + PART / 2);
  const listEl = $("list");
  const prevRow = listEl.querySelector(".row.sel");
  const nextRow = listEl.querySelector(`.row[data-i="${next}"]`);
  if (prevRow && prevRow !== nextRow) prevRow.classList.remove("sel");
  if (nextRow) {
    nextRow.classList.add("sel");
    if (scroll) nextRow.scrollIntoView({ block: "nearest" });
  }
  pushHash(state, state.items[state.selected]?.work_id ?? null, true);
  return renderDetail();
}

// Plain click: select one row (and drop any batch selection, as in Finder).
// ⌘-click: add or remove a row; ⇧-click: add the range from the selected row.
$("list").addEventListener("click", (event) => {
  const row = event.target.closest(".row");
  if (!row || row.dataset.i === undefined || !state.items.length) return;
  const i = Number(row.dataset.i);
  if (!Number.isInteger(i) || i < 0 || i >= state.items.length) return;
  if (event.metaKey || event.ctrlKey) {
    if (!state.marked.size) markRow(state.selected, true);   // the row you were on counts too
    markRow(i);
  } else if (event.shiftKey) {
    const [from, to] = [state.selected, i].sort((a, b) => a - b);
    for (let n = from; n <= to; n++) markRow(n, true);
  } else if (state.marked.size) {
    state.marked.clear();
  }
  select(i, false);
  if (event.metaKey || event.ctrlKey || event.shiftKey || !state.marked.size) paintMarks();
  if (!event.metaKey && !event.ctrlKey && !event.shiftKey) pickedPaper();
});
// ⇧-click would otherwise select the text between the two rows.
$("list").addEventListener("mousedown", (event) => {
  if (event.shiftKey && event.target.closest(".row")) event.preventDefault();
});
$("list").addEventListener("dblclick", (event) => {
  const row = event.target.closest(".row");
  if (row && row.dataset.i !== undefined) act("open");
});
