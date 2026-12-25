// The list of papers: loading it, drawing it, choosing a row.

import { blockedHtml } from "./access.js";
import { act } from "./actions.js";
import { $, esc, get, say } from "./api.js";
import { markRow, paintMarks } from "./batch.js";
import { COLUMNS, applyLayout, hasParts, last, layout, searchWords, visibleColumns } from "./columns.js";
import { renderDetail } from "./detail.js";
import { ICONS } from "./icons.js";
import { pickedPaper } from "./panels.js";
import { pushHash } from "./router.js";
import { state } from "./state.js";
import { TRIAGE_VIEWS } from "./triage.js";
import { REVIEW_VIEWS } from "./views.js";
import { aiName, watchStatus } from "./watch.js";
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
  if (state.query !== state.lastQuery) {                       // a new search: ranked again, ≈ shown or not
    state.lastQuery = state.query; state.sortedSearch = false;
  }
  if (REVIEW_VIEWS[state.view] && !state.context && !state.tag && !state.collection) {
    pushHash(state, null);
    return REVIEW_VIEWS[state.view](token);
  }
  // The sidebar selection becomes ordinary filters in front of the typed query.
  const parts = [];
  if (state.collection) parts.push(`#${state.collection}`);
  if (state.context) parts.push(state.context === "dump" ? "area:dump" : `in:${state.context}`);
  if (state.tag) parts.push(`tag:${state.tag.replace(/\s+/g, "-")}`);
  if (state.query) parts.push(state.query);
  // The typed query goes first, so a leading "?" (always ask the AI) stays leading.
  if (state.query) parts.unshift(parts.pop());
  const url = `/api/search?q=${encodeURIComponent(parts.join(" "))}&view=${state.view}` +
    `&scope=${state.scope}&ask=${ask}`;
  const controller = new AbortController();
  searchAbort = controller;
  // Asking the AI takes a few seconds: say so if the answer is slow to come.
  const waiting = ask !== "off" && setTimeout(() => say(`asking ${aiName()} …`, 0), 400);
  let data;
  try {
    data = await get(url, controller.signal);
  } catch (error) {
    clearTimeout(waiting);
    if (error?.name === "AbortError") return;
    throw error;
  }
  clearTimeout(waiting);
  if (token !== listToken) return;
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
  if (data.error) say(data.error);
  else if (data.message) say(`✦ ${data.message}`, 9000);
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
// In a collection: the part it is in (219a/public-economics, ordered and
// labelled by the collection's details), else the readings/<topic> folder its
// PDF sits in, else "other", last. In a folder: the topic.
const pad = (n) => (n != null ? String(n).padStart(2, "0") + " " : "");
function groupOf(item) {
  if (state.collection) {
    const part = (item.collections ?? []).find((n) => n.startsWith(state.collection + "/"));
    if (part) {
      const info = state.collectionInfo?.[part] ?? {};
      const label = info.label ?? part.slice(state.collection.length + 1).replace(/-/g, " ");
      return { order: info.order ?? 500, label, heading: pad(info.order) + label };
    }
    const top = state.collection.split("/")[0];
    const loc = item.locations.find((l) => l.topic && (l.slug ?? "").toLowerCase() === top);
    if (loc) return { order: loc.topic_order ?? 500, label: loc.topic, heading: pad(loc.topic_order) + loc.topic };
    return { order: 999, label: "", heading: "other" };
  }
  const loc = item.locations.find((l) => l.context === state.context) ?? item.locations[0];
  const label = loc?.topic ?? loc?.section ?? "unfiled";
  return { order: loc?.topic_order ?? 999, label, heading: pad(loc?.topic_order) + label };
}

// A collection with parts, or whose folder has topics, is listed part by part.
const isReadingList = () => hasParts() || (state.collectionAll ?? state.raw ?? []).some((i) => groupOf(i).label);

// The sort in use: the column you chose, or newest first; none where the order says something
// already (a search's ranking, a reading list, the queue).
const NEWEST = { col: "added", dir: "desc" };
export function shownSort() {
  if (state.asked || (searchWords() && !state.sortedSearch)) return null;
  if (layout.sort) return layout.sort;
  if (state.context || state.query || state.view === "queue") return null;
  return state.collection && (state.collectionFilter === "queued" || isReadingList()) ? null : NEWEST;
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

// The heading of that last part of the list: how many, why, and what to do.
function unidentifiedHead(u) {
  const count = state.query ? `${u.matching.toLocaleString()} of ${u.total.toLocaleString()}` : u.total.toLocaleString();
  const them = u.total === 1 ? "it" : "them";
  const cost = u.dollars < 0.01 ? "under $0.01" : `about $${u.dollars.toFixed(2)}`;
  const busy = watchStatus?.progress && ["reading", "filing"].includes(watchStatus.progress.stage);
  let text, button = "";
  if (busy) text = "refs is working on this now.";
  else if (u.key) {
    text = `refs knows ${u.total === 1 ? "this PDF" : "these PDFs"} only by file name.`;
    button = `<button class="btn" data-unid="all">Identify with ${esc(aiName())} (${cost})</button>`;
  } else if (u.untried) {
    text = `refs knows ${u.total === 1 ? "this PDF" : "these PDFs"} only by file name.`;
    button = `<button class="btn" data-unid="all">Look up by printed number (free)</button>`;
  } else {
    text = `${u.total === 1 ? "It prints" : "They print"} no DOI, arXiv or NBER number refs could match. With an API key, ${esc(aiName())} can read ${them} (${cost}).`;
    button = `<button class="btn" data-unid="key">Add a key…</button>`;
  }
  if (!u.watching && button && !button.includes(`"key"`)) button = `Run <code>refs process --all</code> to identify ${them}.`;
  const hidden = u.matching - u.items.length;
  return `<div class="topic">Not identified yet · ${count}</div>
    <div class="unid"><span>${text}${hidden > 0 ? ` The first ${u.items.length} are listed.` : ""}</span>${button}</div>`;
}

// Nothing to list at all: say why, for the main list of a library with no papers.
function emptyText() {
  if (state.view !== "all" || state.collection || state.context || state.tag || state.query) return "nothing here.";
  return `no PDFs in your folders yet. Add a paper with <kbd>a</kbd>, save PDFs into ${esc(state.dump)},
    or choose other folders under settings (<kbd>,</kbd>).`;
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

// Rows ticked, a search, or a project each have a bar; the plain list has none.
function topBar() {
  if (state.marked.size) {
    return barHtml(`<strong>${state.marked.size} selected</strong>`, "", `<button class="btn" data-batch="move">Move to… <kbd>F</kbd></button>
      <button class="btn" data-batch="copy">Copy to… <kbd>C</kbd></button><button class="btn" data-batch="collect">Add to… <kbd>#</kbd></button>
      <button class="btn" data-batch="queue">Queue</button><button class="btn" data-batch="read">Mark read</button>
      <button class="btn" data-batch="clear">Clear <kbd>esc</kbd></button><div class="picker" id="batchpicker"></div>`);
  }
  if (state.query) {
    const by = (kinds) => state.items.filter((i) => kinds.includes(i.match)).length;
    const words = by(["words", "both"]), meaning = by(["meaning"]);
    const how = state.asked ? `ranked by ${esc(aiName())}`
      : words && meaning ? `${words} with the words, ${meaning} on the subject` : meaning ? "on the subject, without the words" : "";
    return barHtml(`<strong>${papers(state.items.length)}</strong>`,
      [state.collection && `in ${esc(state.collection)}`, how].filter(Boolean).join(", "),
      (state.items.length ? citeAllHtml : "") + `<button class="btn" data-ws="clear-search">Clear <kbd>esc</kbd></button>`);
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

export function renderList() {
  const items = state.items, unid = state.unidentified, firstUnid = unid ? items.length - unid.items.length : -1;
  applyLayout();
  drawCount();
  const main = state.view === "all" && !state.collection && !state.context && !state.tag;
  const chunks = [`<div id="listtop" class="listtop">${topBar()}${renderHead()}</div>`];
  if (main && !state.query) chunks.push(blockedHtml(watchStatus?.blocked, watchStatus?.program));
  if (!items.length) {
    const drop = state.collection && !state.query && state.collectionFilter === "all"
      ? `<p><button class="btn" data-coll-delete="${esc(state.collection)}">Delete ${esc(state.collection)}</button></p>` : "";
    if (!(main && !state.query && watchStatus?.blocked?.length)) chunks.push(`<div class="empty">${emptyText()}${drop}</div>`);
    $("list").innerHTML = chunks.join("");
    return;
  }
  // Headings: the queue's "up next", or the parts of a reading list.
  const inQueue = (state.view === "queue" || state.collectionFilter === "queued") && !state.query && !layout.sort;
  const hasUpNext = inQueue && items.some((i) => i.queue_priority === "next");
  const grouped = !inQueue && !state.query && !layout.sort && (state.context || (state.collection && isReadingList()));
  const cols = visibleColumns().map((id) => COLUMNS[id]);
  let lastTopic;
  for (let i = 0; i < items.length; i++) {
    const item = items[i];
    if (i === firstUnid) chunks.push(unidentifiedHead(unid));
    const heading = i >= firstUnid && unid ? lastTopic
      : hasUpNext ? (item.queue_priority === "next" ? "Up next" : "Later") : grouped ? groupOf(item).heading : lastTopic;
    if (heading !== lastTopic) {
      lastTopic = heading;
      chunks.push(`<div class="topic">${esc(heading)}</div>`);
    }
    let row = `<div class="row${i === state.selected ? " sel" : ""}${state.marked.has(item.id) ? " mk" : ""}" data-i="${i}">`;
    for (const column of cols) {
      row += column.cell ? column.cell(item)
        : `<span class="${column.cls} ${column.align ?? "left"}">${esc(column.text(item))}</span>`;
    }
    chunks.push(row + `</div>`);
  }
  $("list").innerHTML = chunks.join("");
}

export function select(i, scroll = true) {
  if (!state.items.length) return;
  const next = Math.max(0, Math.min(state.items.length - 1, i));
  state.selected = next;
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
  if (!row || !state.items.length) return;
  const i = Number(row.dataset.i);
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
$("list").addEventListener("dblclick", (event) => { if (event.target.closest(".row")) act("open"); });
