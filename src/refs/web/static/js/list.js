// The list of papers: loading it, drawing it, choosing a row.

import { act } from "./actions.js";
import { $, esc, get, say } from "./api.js";
import { markRow, paintMarks } from "./batch.js";
import { COLUMNS, applyLayout, last, layout, searchWords, visibleColumns } from "./columns.js";
import { renderDetail } from "./detail.js";
import { emptyHtml, listAlerts } from "./empty.js";
import { pushHash } from "./router.js";
import { state } from "./state.js";
import { TRIAGE_VIEWS } from "./triage.js";
import { REVIEW_VIEWS } from "./views.js";
import { aiName } from "./activity.js";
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
  const ws = listAlerts() + renderCollectionBar(state);
  if (!items.length) {
    $("list").innerHTML = ws + renderHead() + emptyHtml();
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
});
// ⇧-click would otherwise select the text between the two rows.
$("list").addEventListener("mousedown", (event) => {
  if (event.shiftKey && event.target.closest(".row")) event.preventDefault();
});
$("list").addEventListener("dblclick", (event) => { if (event.target.closest(".row")) act("open"); });
