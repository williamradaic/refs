// Projects and courses in the details panel.

import { esc, post, sayBad } from "./api.js";
import { ICONS } from "./icons.js";
import { projectChip } from "./projects.js";
import { state } from "./state.js";

state.collectionList = null;               // /api/collections, dropped after any change

// A paper's courses and projects: yours (× takes the paper out), and the ones its folder
// stands for, which change only when the file moves. + (key #) opens the window to add it.
export function collectionsHtml(item) {
  const own = new Set(item.own_collections ?? []);
  return `<div class="chips">${(item.collections ?? []).map((n) => `<span class="chip"${own.has(n) ? ""
    : ` title="Its PDF is in ${esc(n)}'s folder. Moving the file changes this"`}>${projectChip(n)}${own.has(n)
    ? `<button class="x" data-coll-out="${esc(n)}" aria-label="Take it out of ${esc(n)}" title="Take it out of ${esc(n)}">×</button>` : ""}</span>`).join("")
  }<button class="tagchip add" data-coll-add="1" aria-label="Add to a project or course" title="Add to a project or course (#)">${ICONS.plus}</button></div>`;
}

// Show its folder or its .bib in the Finder (what: "folder" or "bib").
export async function openCollectionPlace(name, what) {
  const answer = await post("/api/collections/open", { name, what });
  if (answer.detail) sayBad(answer.detail);
}
