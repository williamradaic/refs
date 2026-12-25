// The list of papers: loading it, drawing it, choosing a row.

import { blockedHtml } from "./access.js";
import { act } from "./actions.js";
import { $, esc, get, say } from "./api.js";
import { markRow, paintMarks } from "./batch.js";
import { COLUMNS, applyLayout, last, layout, searchWords, visibleColumns } from "./columns.js";
import { renderDetail } from "./detail.js";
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
    state.lastQuery = state.query; state.sortedSearch = false; applyLayout();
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

export function sortItems() {
  const raw = state.raw ?? [];
  const chosen = state.asked || (searchWords() && !state.sortedSearch) ? null : layout.sort;
  if (chosen) {
    const key = COLUMNS[chosen.col].sort, direction = chosen.dir === "desc" ? -1 : 1;
    const decorated = raw.map((item, idx) => ({ item, k: key(item), idx }));
    decorated.sort((a, b) => (a.k < b.k ? -1 : a.k > b.k ? 1 : a.idx - b.idx) * direction);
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
  } else if (!state.context && !state.query && state.view !== "queue") {
    // No column chosen, no course, nothing typed: list like a bibliography.
    const decorated = raw.map((item) => ({
      item, k: `${(item.authors?.[0] ?? last).toLowerCase()} ${item.year ?? 9999}`,
    }));
    decorated.sort((a, b) => COLLATOR.compare(a.k, b.k));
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
    button = `<button class="act" data-unid="all">identify ${them} with ${esc(aiName())} (${cost})</button>`;
  } else if (u.untried) {
    text = `refs knows ${u.total === 1 ? "this PDF" : "these PDFs"} only by file name.`;
    button = `<button class="act" data-unid="all">look ${them} up by printed DOI, arXiv or NBER number (free)</button>`;
  } else {
    text = `${u.total === 1 ? "It prints" : "They print"} no DOI, arXiv or NBER number refs could match. With an API key, ${esc(aiName())} can read ${them} (${cost}).`;
    button = `<button class="act" data-unid="key">add a key</button>`;
  }
  if (!u.watching && button && !button.includes(`"key"`)) button = `Run <code>refs process --all</code> to identify ${them}.`;
  const hidden = u.matching - u.items.length;
  return `<div class="topic"><span>not identified yet · ${count}</span></div>
    <div class="unid">${text} ${button}${hidden > 0 ? ` <span class="where">The first ${u.items.length} are listed.</span>` : ""}</div>`;
}

// Nothing to list at all: say why, for the main list of a library with no papers.
function emptyText() {
  if (state.view !== "all" || state.collection || state.context || state.tag || state.query) return "nothing here.";
  return `no PDFs in your folders yet. Add a paper with <kbd>a</kbd>, save PDFs into ${esc(state.dump)},
    or choose other folders under settings (<kbd>,</kbd>).`;
}

function renderHead() {
  return `<div class="head">` + visibleColumns().map((id) => {
    const column = COLUMNS[id];
    const arrow = layout.sort?.col === id ? (layout.sort.dir === "desc" ? "▼" : "▲") : "";
    // No resize handle on the column that takes the rest, nor on one-glyph columns.
    const grip = column.width === null || column.fixed ? "" : `<b class="grip" data-col="${id}"></b>`;
    // The label sits on the same edge as the column's contents; the sort arrow
    // goes on the inner side, so the label itself stays flush with the data.
    const label = `<span class="hl">${esc(column.label)}</span>`;
    const mark = arrow ? `<i>${arrow}</i>` : "";
    // A one-glyph column has no room for both: the arrow replaces the glyph.
    const content = column.fixed ? (arrow ? mark : label)
      : column.align === "right" ? mark + label : label + mark;
    const what = column.fixed ? `sort by ${column.name}; ` : "";
    return `<span class="hc ${column.align ?? "left"}${column.fixed ? " glyph" : ""}" draggable="true" data-col="${id}"
      title="${what}click to sort, drag to move">${content}${grip}</span>`;
  }).join("") + `</div>`;
}

export function renderList() {
  const items = state.items;
  const ranked = searchWords() && !(layout.sort && state.sortedSearch);
  const unid = state.unidentified, firstUnid = unid ? items.length - unid.items.length : -1;
  $("count").textContent = `${unid ? firstUnid : items.length} ${state.scope === "all" ? "items" : "works"}${
    unid?.matching ? ` · ${unid.matching.toLocaleString()} not identified` : ""}${
    state.asked ? ` · ✦ ranked by ${aiName()}` : ranked ? " · ranked by match" : ""}`;
  const main = state.view === "all" && !state.collection && !state.context && !state.tag;
  const ws = renderCollectionBar(state)
    + (main && !state.query ? blockedHtml(watchStatus?.blocked, watchStatus?.program) : "");
  if (!items.length) {
    const drop = state.collection && !state.query && state.collectionFilter === "all"
      ? ` <button class="act" data-coll-delete="${esc(state.collection)}">delete #${esc(state.collection)}</button>` : "";
    $("list").innerHTML = ws + renderHead() + `<div class="empty">${
      main && !state.query && watchStatus?.blocked?.length ? "" : emptyText()}${drop}</div>`;
    return;
  }
  const inQueue = (state.view === "queue" || state.collectionFilter === "queued") && !state.query && !layout.sort;
  const hasUpNext = inQueue && items.some((i) => i.queue_priority === "next");
  const grouped = !inQueue && (state.context || state.collection) && !state.query && !layout.sort;
  const cols = visibleColumns().map((id) => COLUMNS[id]);
  const chunks = [ws, renderHead()];
  let lastTopic;
  for (let i = 0; i < items.length; i++) {
    const item = items[i];
    if (i === firstUnid) chunks.push(unidentifiedHead(unid));
    if (hasUpNext) {
      const grp = item.queue_priority === "next" ? "★ up next" : "queue";
      if (grp !== lastTopic) {
        lastTopic = grp;
        chunks.push(`<div class="topic">${esc(grp)}</div>`);
      }
    } else if (grouped) {
      const group = groupOf(item);
      if (group.heading !== lastTopic) {
        lastTopic = group.heading;
        chunks.push(`<div class="topic">${esc(group.heading)}</div>`);
      }
    }
    const cls = i === state.selected
      ? (state.marked.has(item.id) ? "row sel mk" : "row sel")
      : (state.marked.has(item.id) ? "row mk" : "row");
    let row = `<div class="${cls}" data-i="${i}">`;
    for (let c = 0; c < cols.length; c++) {
      const column = cols[c];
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
