// Collection workspace header: reading progress, per-collection filter pills, and direct actions.

import { copyText, get, post, proxyUrl, say, sayBad } from "./api.js";
import { NOT_ANSWERING } from "./ask.js";
import { addedToBib, copyCitations } from "./cite.js";
import { ICONS } from "./icons.js";
import { citeAllHtml, mainItems } from "./list.js";
import { projectTitle } from "./projects.js";
import { clearSearch, searchFor } from "./searchbar.js";
import { editSaved } from "./searches.js";
import { count } from "./words.js";

// What a project's list can show. The first four always; the others when there is something in them.
const FILTERS = [["all", "All"], ["queued", "Queued"], ["unread", "Unread"], ["read", "Read"],
  ["skimmed", "Skimmed"], ["reading", "Reading"], ["wanted", "No PDF"]];

export function filterCollectionItems(items, filter) {
  if (!filter || filter === "all") return items;
  if (filter === "queued") return items.filter((i) => Boolean(i.queued));
  if (filter === "wanted") return items.filter((i) => !i.locations?.length);
  return items.filter((i) => i.read_status === filter);
}

// Single-pass counts for a project's filter pills and reading progress.
export function countCollectionItems(items) {
  const counts = { all: items.length, queued: 0, unread: 0, read: 0, skimmed: 0, reading: 0, wanted: 0 };
  for (const item of items) {
    if (item.queued) counts.queued++;
    if (!item.locations?.length) counts.wanted++;
    const status = item.read_status;
    if (status === "unread" || status === "read" || status === "skimmed" || status === "reading") counts[status]++;
  }
  return counts;
}

// The bar over a project's list: its title, how much is read, what to show, and
// Export and Cite for all of it.
export function renderCollectionBar(state) {
  const name = state.collection, active = state.collectionFilter || "all";
  const all = state.collectionAll ?? state.raw ?? [];
  const counts = countCollectionItems(all);
  const filters = FILTERS.filter(([key], n) => n < 4 || key === active || (key === "wanted" && counts.wanted)).map(([key, label]) =>
    `<button data-cfilter="${key}" aria-pressed="${key === active}" title="${counts[key] ?? 0}">${label}</button>`).join("");
  const missing = active === "wanted" && state.proxy && counts.wanted;
  return `<div class="listbar" id="listbar">${projectTitle(name, { read: counts.read, total: all.length })}<span class="space"></span>
    <div class="seg" role="group" aria-label="Show">${filters}</div>
    ${missing ? `<button class="btn" data-ws="proxy5" title="Opens their pages through your library proxy">Open ${Math.min(5, missing)} at the library</button>` : ""}
    <button class="btn" data-popup="export" aria-haspopup="menu">Export ${ICONS.down}</button>${citeAllHtml}</div>`;
}

export async function handleWorkspaceAction(action, state, hooks) {
  const name = state.collection;
  if (action === "clear-search") { clearSearch(); return; }
  if (action === "save-search") { editSaved(); return; }
  if (action === "better") { searchFor(state.better.query); return; }
  if (action === "cite-all") {
    copyCitations(name && !state.query ? { name } : { work_ids: mainItems().map((i) => i.work_id).filter(Boolean) });
    return;
  }
  if (!name) return;
  if (action === "add") {
    hooks.setAdding();
  } else if (action === "import") {
    hooks.openImport(name);
  } else if (action === "bibtex") {
    copyText(
      get(`/api/collections/bibtex?name=${encodeURIComponent(name)}`).then((d) => d.bibtex ?? ""),
      `Copied BibTeX for ${name}.`
    );
  } else if (action === "append-bib") {
    say(`Adding ${name} to its .bib …`, 0);
    let res;
    try { res = await post("/api/collections/append-bib", { name, work_ids: [] }); }
    catch { sayBad(NOT_ANSWERING); return; }
    if (res.detail) { sayBad(res.detail); return; }
    say(addedToBib(res), 9000);
  } else if (action === "folder") {
    const res = await post("/api/collections/open", { name, what: "folder" });
    if (res.detail) sayBad(res.detail);
  } else if (action === "proxy5") {
    const stubs = (state.collectionAll ?? state.raw ?? []).filter((i) => !i.locations?.length);
    let opened = 0;
    for (const item of stubs.slice(0, 5)) {
      const workData = await get(`/api/work/${item.work_id}`);
      const page = workData.work?.user?.source_url || (workData.work?.meta?.doi ? `https://doi.org/${workData.work.meta.doi}` : "");
      if (page) {
        window.open(proxyUrl(state.proxy, page), "_blank", "noopener");
        opened++;
      }
    }
    say(opened ? `Opened ${count(opened, "paper")} through your library’s proxy.` : "None of these papers has a DOI or a link yet.", 7000);
  }
}
