// Saved searches: the sidebar's Searches section. A saved search is a name and the text
// of a search (searches.py); opening one types it for you, over all papers.

import { $, esc, get, post } from "./api.js";
import { NOT_ANSWERING } from "./ask.js";
import { button, cancelButton, openForm } from "./forms.js";
import { search } from "./list.js";
import { say, sayBad } from "./messages.js";
import { drawSidebar, loadSidebar, markSidebar } from "./sidebar.js";
import { state } from "./state.js";
import { undoable } from "./undo.js";
import { withFilters } from "./words.js";

const all = () => state.sidebar?.searches ?? [];
export const savedSearch = (id) => all().find((s) => s.id === id);
const nothingElse = () => !state.collection && !state.context && !state.tag && state.view === "all";

// The saved search you are looking at, unchanged.
export const savedNow = () => (nothingElse() && state.query ? all().find((s) => s.query === state.query.split(/\s+/).join(" ")) : null) ?? null;
// The one you opened and have changed since.
export const savedChanged = () => (state.query && !savedNow() && savedSearch(state.savedId)) || null;

// --- what is on the screen, as the text of a search ---------------------------------------

// Lists of the sidebar, and buttons over a project, that a filter can say.
const AS_FILTER = { all: "", unread: "read:unread", skimmed: "read:skimmed", reading: "read:reading", read: "read:read",
  queue: "queued:yes", queued: "queued:yes" };

// The project, folder or tag that is open, as filters.
export function placeFilters() {
  const parts = [];
  if (state.collection) parts.push(`#${state.collection}`);
  if (state.context) parts.push(state.context === "library" ? "area:library" : `in:${state.context}`);
  if (state.tag) parts.push(`tag:${state.tag.replace(/\s+/g, "-")}`);
  return parts;
}

// What was typed with what is open, or null where there is nothing to save.
export function searchHere() {
  const view = AS_FILTER[state.view], shown = AS_FILTER[state.collection ? state.collectionFilter : "all"];
  if (!state.query || state.searchError || view == null || shown == null) return null;
  return withFilters(state.query, [...placeFilters(), view, shown].filter(Boolean));
}

// --- opening and leaving ----------------------------------------------------------------

export function openSaved(id) {
  const saved = savedSearch(id);
  if (!saved) return;
  Object.assign(state, { collection: null, collectionFilter: "all", context: null, tag: null, view: "all",
    query: saved.query, savedId: id });
  $("q").value = saved.query;
  markSidebar();
  search();
}

// Before going to another part of the library: what you typed stays, and narrows it, but
// a saved search was a place of its own, so its words do not come along.
export function leaveSaved() {
  const wasSaved = Boolean(savedNow());
  state.savedId = null;
  if (!wasSaved) return;
  state.query = $("q").value = "";
}

// How many papers each finds. Asked for apart, so that the sidebar never waits for it.
let asked = 0;
export async function countSaved() {
  if (!all().length) return;
  const token = ++asked;
  const counts = await get("/api/searches/counts").catch(() => null);
  if (!counts || token !== asked) return;
  state.savedCounts = counts;
  for (const el of $("side").querySelectorAll(".nav[data-saved]")) el.querySelector(".n").textContent = countOf(el.dataset.saved);
}
const countOf = (id) => state.savedCounts?.[id]?.toLocaleString() ?? "";

export const savedNav = () => all().map((s) => `<div class="nav" tabindex="-1" data-saved="${esc(s.id)}" data-drag="saved" draggable="true"
  title="${esc(s.query)}. Drag to move, right-click for more"><span>${esc(s.name)}</span><span class="n">${countOf(s.id)}</span></div>`).join("");

// --- saving, changing, deleting ------------------------------------------------------------

const send = (saved) => post("/api/searches/save", saved);

// A new one from what is on the screen, or with `saved` a window to change that one.
export function editSaved(saved = null) {
  const text = saved?.query ?? searchHere();
  if (!text) return null;
  const it = openForm({
    title: saved ? `Edit ${saved.name}` : "Save this search", width: 420, className: "ask",
    body: `<label class="stack"><span>Name</span>
        <input type="text" name="name" class="field text" value="${esc(saved?.name ?? "")}" maxlength="80" autofocus autocomplete="off" spellcheck="false"></label>
      <label class="stack"><span>Search</span>
        <input type="text" name="query" class="field" value="${esc(text)}" autocomplete="off" spellcheck="false">
        <span class="dim">New papers that match show up in it by themselves.</span></label>`,
    foot: cancelButton + button("Save", { main: true, key: "⏎" }),
    onSubmit: async (form) => {
      const [name, query] = ["name", "query"].map((field) => form.find(`[name=${field}]`).value.trim());
      const open = saved ? savedNow()?.id === saved.id : true;
      form.busy(true);
      const answer = await send({ id: saved?.id ?? null, name, query }).catch(() => ({ detail: NOT_ANSWERING }));
      form.busy(false);
      if (answer.detail) { form.fail(answer.detail); return; }
      form.close(answer);
      say(saved ? `Saved ${answer.name}.` : `Saved ${answer.name} in the sidebar.`);
      await loadSidebar();
      if (open) openSaved(answer.id);
    },
  });
  it.find("[name=name]").select();
  return it.closed;
}

// The changed search takes the place of the saved one it came from.
export async function updateSaved(saved) {
  const query = searchHere();
  if (!query) return;
  const answer = await send({ ...saved, query });
  if (answer.detail) { sayBad(answer.detail); return; }
  await loadSidebar();
  openSaved(saved.id);
  say(`Updated ${saved.name}.`, 8000, { actions: undoable(`updating ${saved.name}`, async () => {
    const back = await send(saved);
    if (back.detail) { sayBad(back.detail); return; }
    await loadSidebar();
    say(`${saved.name} is as it was.`);
  }) });
}

export async function deleteSaved(saved) {
  const order = all().map((s) => s.id), open = savedNow()?.id === saved.id;
  const answer = await post("/api/searches/delete", { id: saved.id });
  if (answer.detail) { sayBad(answer.detail); return; }
  if (open) { leaveSaved(); search(); }
  await loadSidebar();
  say(`Deleted ${saved.name}. Its papers stay.`, 8000, { actions: undoable(`deleting ${saved.name}`, async () => {
    const back = await send(saved);
    if (back.detail) { sayBad(back.detail); return; }
    await post("/api/searches/arrange", { ids: order });
    await loadSidebar();
    say(`${saved.name} is back.`);
  }) });
}

// The saved searches in this order: at once on the page, then on the server.
export async function arrangeSaved(ids) {
  state.sidebar.searches = ids.map(savedSearch).filter(Boolean);
  drawSidebar();
  const answer = await post("/api/searches/arrange", { ids });
  if (answer.detail) { sayBad(answer.detail); loadSidebar(); }
}
