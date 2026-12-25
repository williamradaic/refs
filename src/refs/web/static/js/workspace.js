// Collection workspace header: reading progress, per-collection filter pills, and direct actions.

import { copyText, get, post, proxyUrl, say } from "./api.js";
import { copyCitations } from "./cite.js";
import { ICONS } from "./icons.js";
import { citeAllHtml } from "./list.js";
import { projectTitle } from "./projects.js";

// What a project's list can show. The first four always; the others when there is something in them.
const FILTERS = [["all", "All"], ["queued", "Queued"], ["unread", "Unread"], ["read", "Read"],
  ["reading", "Reading"], ["skimmed", "Skimmed"], ["wanted", "No PDF"]];

export function filterCollectionItems(items, filter) {
  if (!filter || filter === "all") return items;
  if (filter === "queued") return items.filter((i) => Boolean(i.queued));
  if (filter === "wanted") return items.filter((i) => !i.locations?.length);
  return items.filter((i) => i.read_status === filter);
}

// The bar over a project's or course's list: its title, how much is read, what to show, and
// Export and Cite for all of it.
export function renderCollectionBar(state) {
  const name = state.collection, active = state.collectionFilter || "all";
  const all = state.collectionAll ?? state.raw ?? [];
  const count = (filter) => filterCollectionItems(all, filter).length;
  const filters = FILTERS.filter(([key], n) => n < 4 || key === active || (key === "wanted" && count(key))).map(([key, label]) =>
    `<button data-cfilter="${key}" aria-pressed="${key === active}" title="${count(key)}">${label}</button>`).join("");
  const missing = active === "wanted" && state.proxy && count("wanted");
  return `<div class="listbar" id="listbar">${projectTitle(name, { read: count("read"), total: all.length })}<span class="space"></span>
    <div class="seg" role="group" aria-label="Show">${filters}</div>
    ${missing ? `<button class="btn" data-ws="proxy5" title="Opens their pages through your library proxy">Open ${Math.min(5, missing)} at the library</button>` : ""}
    <button class="btn" data-popup="export" aria-haspopup="menu">Export ${ICONS.down}</button>${citeAllHtml}</div>`;
}

export async function handleWorkspaceAction(action, state, hooks) {
  const name = state.collection;
  if (action === "clear-search") { hooks.setAdding(false); document.getElementById("q").value = state.query = ""; hooks.search(); return; }
  if (action === "cite-all") {
    copyCitations(name && !state.query ? { name } : { work_ids: state.items.map((i) => i.work_id).filter(Boolean) });
    return;
  }
  if (!name) return;
  if (action === "add") {
    hooks.setAdding(true);
    const input = document.getElementById("q");
    input.value = `#${name} `;
    input.setSelectionRange(0, 0);
    say(`paste a link, DOI, arXiv or NBER id before #${name}`);
  } else if (action === "import") {
    hooks.openImport(name);
  } else if (action === "bibtex") {
    copyText(
      get(`/api/collections/bibtex?name=${encodeURIComponent(name)}`).then((d) => d.bibtex ?? ""),
      `copied BibTeX for #${name}`
    );
  } else if (action === "append-bib") {
    say(`appending #${name} to its .bib …`, 0);
    const res = await post("/api/collections/append-bib", { name, work_ids: [] });
    if (res.detail) { say(res.detail, 9000); return; }
    const n = res.added?.length ?? 0;
    const p = res.present?.length ?? 0;
    say(n ? `appended ${n} new ${n === 1 ? "entry" : "entries"} to ${res.bib_file}${p ? ` (${p} already there)` : ""}`
          : `all ${p} papers are already in ${res.bib_file}`, 9000);
  } else if (action === "folder") {
    const res = await post("/api/collections/open", { name, what: "folder" });
    if (res.detail) say(res.detail, 8000);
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
    say(opened ? `opened ${opened} papers through your library proxy` : "none of these stubs have a DOI or URL yet", 7000);
  }
}
